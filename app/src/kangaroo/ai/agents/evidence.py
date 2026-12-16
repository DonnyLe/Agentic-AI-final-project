"""Evidence agent: calls the evidence tools for the supervisor's tasks, then reports findings.

Architecture
------------
    [graph.py] supervisor --(gather_evidence)--> make_evidence() --> evidence()
                                                         (wrapped by state.guarded)
        |
        +--> build_evidence_tools(case)   [ai/tools/evidence.py]
        +--> evidence_messages() --> prompts.render_case()
        +--> loop, at most MAX_TOOL_STEPS (stops when the reply has no tool calls):
        |       bound.ainvoke() --(tool_calls)--> [LLM, Role.EVIDENCE + tools, with_retries]
        |       _run_round()
        |         +--> _call_key()          dedupe against calls already made
        |         +--> _run_tool() x N      new calls run together --> tool.ainvoke()
        |         +--> _repeat_message()    note instead of rerunning a repeated call
        |         +--> _result_message() --> _injection_in()   (tool output flagged it?)
        |       any flagged result --> guards.add_flag(FLAG_POSSIBLE_INJECTION)
        +--> findings_messages() --> structured_call() --(EvidenceReport)--> [LLM]
        +--> emit(FINDINGS)
        v
    {"findings", "rounds" + 1, "evidence_request": None, "flags"} --> graph: supervisor
"""

import asyncio
import json
from typing import Any

from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage, ToolCall, ToolMessage
from langchain_core.tools import BaseTool

from kangaroo.ai.agents import guards
from kangaroo.ai.agents.prompts import UNTRUSTED, render_case
from kangaroo.ai.agents.state import Node, RunState, Update, emit, guarded
from kangaroo.ai.llm import ModelProvider, structured_call, with_retries
from kangaroo.ai.tools.evidence import build_evidence_tools
from kangaroo.config import Role
from kangaroo.integrations.google_calendar import CalendarClient
from kangaroo.models.agent_io import EvidenceReport, SupervisorDecision
from kangaroo.models.case import Case
from kangaroo.models.trace import TraceKind
from kangaroo.policy import Policy

MAX_TOOL_STEPS = 6
LOG_LIMIT = 1500


def evidence_messages(case: Case, decision: SupervisorDecision) -> list[BaseMessage]:
    tasks = ", ".join(task.value for task in decision.evidence_tasks)

    return [
        SystemMessage(
            "You are Kangaroo's evidence agent. Use the tools to collect facts for the tasks "
            "you're given. Refine a search if the first result falls short. Report what you "
            "found and what you couldn't confirm. " + UNTRUSTED
        ),
        HumanMessage(
            f"{render_case(case)}\n\nTasks: {tasks}\nWhy: {decision.reason}\n\n"
            "Call the tools you need, then stop calling tools."
        ),
    ]


def findings_messages(
    gathered: list[BaseMessage], decision: SupervisorDecision
) -> list[BaseMessage]:
    tasks = ", ".join(task.value for task in decision.evidence_tasks)

    return [
        *gathered,
        HumanMessage(
            f"Summarize the evidence as one finding per task ({tasks}). "
            "Use status confirmed / possible / not_found / unresolved. List the sources, and "
            "put the exact lines from the tool results that the decision depends on in "
            "excerpts; only the findings go to the adjudicator, not the raw tool results."
        ),
    ]


def make_evidence(
    models: ModelProvider, policy: Policy, calendar: CalendarClient | None = None
) -> Node:
    @guarded("evidence", policy)
    async def evidence(state: RunState) -> Update:
        assert state.supervisor is not None
        model = models.for_role(Role.EVIDENCE)
        tools = {tool.name: tool for tool in build_evidence_tools(state.case, calendar)}
        bound = with_retries(model.bind_tools(list(tools.values())))
        messages: list[BaseMessage] = evidence_messages(state.case, state.supervisor)
        flags = state.flags
        seen: dict[str, str] = {}

        for _ in range(MAX_TOOL_STEPS):
            reply = await bound.ainvoke(messages)
            messages.append(reply)

            if not reply.tool_calls:
                break

            results, injected = await _run_round(reply.tool_calls, tools, seen)
            messages.extend(results)

            if injected:
                flags = guards.add_flag(flags, guards.FLAG_POSSIBLE_INJECTION)

        report = await structured_call(
            model, EvidenceReport, findings_messages(messages, state.supervisor)
        )

        emit(
            "evidence",
            TraceKind.FINDINGS,
            f"{len(report.findings)} finding(s)",
            findings=[f.model_dump(mode="json") for f in report.findings],
        )

        return {
            "findings": [*state.findings, *report.findings],
            "rounds": state.rounds + 1,
            "evidence_request": None,
            "flags": flags,
        }

    return evidence


async def _run_round(
    calls: list[ToolCall], tools: dict[str, BaseTool], seen: dict[str, str]
) -> tuple[list[ToolMessage], bool]:
    """Run one reply's new calls together; a repeated call gets a note instead of a rerun."""
    keys = [_call_key(call) for call in calls]
    fresh: dict[str, ToolCall] = {}

    for call, key in zip(calls, keys, strict=True):
        if key not in seen and key not in fresh:
            fresh[key] = call
            emit("evidence", TraceKind.TOOL_CALL, call["name"], args=call["args"])

    outputs = await asyncio.gather(
        *(_run_tool(tools, call["name"], call["args"]) for call in fresh.values())
    )
    results = dict(zip(fresh, outputs, strict=True))
    messages: list[ToolMessage] = []
    injected = False

    for call, key in zip(calls, keys, strict=True):
        if key in seen:
            messages.append(_repeat_message(call))
            continue

        seen[key] = results[key]
        message, flagged = _result_message(call, results[key])
        messages.append(message)
        injected = injected or bool(flagged)

    return messages, injected


def _repeat_message(call: ToolCall) -> ToolMessage:
    emit("evidence", TraceKind.TOOL_CALL, f"{call['name']} (repeat)", args=call["args"])
    note = "You already made this exact call; the result is unchanged. Move on."

    return ToolMessage(content=note, tool_call_id=call["id"])


def _result_message(call: ToolCall, output: str) -> tuple[ToolMessage, list[str]]:
    injected = _injection_in(output)
    emit(
        "evidence",
        TraceKind.TOOL_RESULT,
        f"{call['name']} returned {len(output)} chars",
        tool=call["name"],
        output=output[:LOG_LIMIT],
        possible_injection=injected,
    )

    return ToolMessage(content=output, tool_call_id=call["id"]), injected


def _call_key(call: ToolCall) -> str:
    return f"{call['name']}:{json.dumps(call['args'], sort_keys=True)}"


async def _run_tool(tools: dict[str, BaseTool], name: str, args: dict[str, Any]) -> str:
    if name not in tools:
        return json.dumps({"error": f"Unknown tool {name}"})

    try:
        return str(await tools[name].ainvoke(args))
    except Exception as error:  # noqa: BLE001 - tool errors go back to the model as text
        return json.dumps({"error": f"{type(error).__name__}: {error}"})


def _injection_in(output: str) -> list[str]:
    try:
        flagged = json.loads(output).get("possible_injection", [])
    except (json.JSONDecodeError, AttributeError):
        return []

    return [str(item) for item in flagged] if isinstance(flagged, list) else []
