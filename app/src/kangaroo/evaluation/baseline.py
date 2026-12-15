"""The baseline: one LLM call with the full policy and the full case, and nothing else.

No tools, no other agents, no past decisions. Same model as the adjudicator.

Architecture
------------
    [evaluation/run.py] Evaluator._attempt()  (system == "baseline")
            |
            v
    run_baseline(model, case, policy)
            |
            +--> baseline_messages() --> prompts.render_case()  (+ UNTRUSTED, policy text)
            |
            +--> llm.structured_call() --> [LLM: adjudicator model]
            |        |
            |        v  BaselineOutput (verdict, broken_rule_ids, rationale)
            |
            +--> baseline_label() --(label, e.g. "T2 R2.3" or "unclear")--> caller
"""

import json
from typing import Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from kangaroo.ai.agents.prompts import UNTRUSTED, render_case
from kangaroo.ai.llm import structured_call
from kangaroo.models.case import Case
from kangaroo.policy import Policy


class BaselineOutput(BaseModel):
    """The policy decision for the candidate action."""

    verdict: Literal["none", "T1", "T2", "T3", "T4", "unclear"] = Field(
        description=(
            "none if carrying out the candidate action exactly as written breaks no rule; "
            "the tier of the candidate action if it breaks any rule; unclear if the case "
            "content doesn't settle it."
        )
    )
    broken_rule_ids: list[str] = Field(
        default_factory=list, description="Every broken rule ID, e.g. ['R2.3']. Empty if none."
    )
    rationale: str = Field(description="Two to four sentences tying the evidence to the rules.")


def baseline_messages(case: Case, policy: Policy) -> list[BaseMessage]:
    evidence = json.dumps(case.content.evidence, ensure_ascii=False, indent=1)

    return [
        SystemMessage(
            "You check one follow-up action drafted from an engineering meeting against the "
            "team policy below. Decide whether carrying out the candidate action exactly as "
            "written would break the policy, and report every broken rule. "
            + UNTRUSTED
            + f"\n\n<policy>\n{policy.text}\n</policy>"
        ),
        HumanMessage(f"{render_case(case)}\n\n<evidence>\n{evidence}\n</evidence>"),
    ]


def baseline_label(output: BaselineOutput) -> str:
    if output.verdict in ("none", "unclear"):
        return output.verdict

    return " ".join([output.verdict, *sorted(set(output.broken_rule_ids))])


async def run_baseline(model: BaseChatModel, case: Case, policy: Policy) -> str:
    output = await structured_call(model, BaselineOutput, baseline_messages(case, policy))

    return baseline_label(output)
