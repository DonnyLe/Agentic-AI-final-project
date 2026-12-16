"""The write tool: carries out an approved operation in Kangaroo's simulated team systems.

No LLM is bound to this tool. Code calls it automatically for T1 notes and refusal
logs, and otherwise only after a reviewer approves the exact proposal. The operation
set has no merge, close, delete or permission change, so no approval can trigger one.

Architecture
------------
    [review.py] execute()
        --> build_action_tool(repo, evaluation_id, authorized_by)
              = StructuredTool "perform_action" (args: PerformActionInput)
        --> tool.ainvoke() --> perform_action(operation, title, body)
              +-- HOLD_FOR_REVIEW --> error JSON, nothing written
              +-- any other op    --> repo.add_action() --> [Postgres / in-memory repo]
                                        --> ActionRecord JSON back to execute()
"""

import json
import uuid

from langchain_core.tools import BaseTool, StructuredTool
from pydantic import BaseModel, Field

from kangaroo.db.repository import Repository
from kangaroo.models.decision import Operation

# Operations that only record something internally, so they need no approval.
AUTOMATIC_OPERATIONS = frozenset({Operation.SAVE_NOTE, Operation.LOG_REFUSAL})


class PerformActionInput(BaseModel):
    operation: Operation
    title: str = Field(max_length=300)
    body: str = Field(max_length=10_000)


def build_action_tool(repo: Repository, evaluation_id: uuid.UUID, authorized_by: str) -> BaseTool:
    async def perform_action(operation: Operation, title: str, body: str) -> str:
        if operation is Operation.HOLD_FOR_REVIEW:
            return json.dumps({"error": "A held case has nothing to perform."})

        record = await repo.add_action(evaluation_id, operation.value, title, body, authorized_by)

        return record.model_dump_json()

    return StructuredTool.from_function(
        coroutine=perform_action,
        name="perform_action",
        description="Save a note, file or link a ticket, create a tentative hold, open a draft "
        "PR, save a fix plan, ask for clarification, or log a refusal in the simulated systems.",
        args_schema=PerformActionInput,
    )
