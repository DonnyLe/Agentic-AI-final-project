"""Precedent search node: finds similar past decisions before the case is decided.

Code, not an LLM. If embedding or search fails the run goes on without precedents
and is flagged; current policy decides the case either way.

Architecture
------------
    [graph.py] after_intake() --> make_precedent_search(index) --> precedent_search()
        |
        +--> describe_case(case, intake)                 [ai/precedents.py]
        +--> PrecedentIndex.embed(description)  --> [Workers AI]
        +--> PrecedentIndex.search(embedding, user_id, exclude_case_ids)
        |       --> [PrecedentStore: the Postgres repo, or an in-memory one]
        +--> emit(PRECEDENTS)
        |    on failure: emit(ERROR) + guards.add_flag(FLAG_PRECEDENTS_UNAVAILABLE)
        v
    {"description", "embedding", "precedents"} --> graph: supervisor
        (runner._save_precedent() reuses the description and embedding)
"""

from kangaroo.ai.agents import guards
from kangaroo.ai.agents.state import Node, RunState, Update, emit
from kangaroo.ai.precedents import PrecedentIndex, describe_case
from kangaroo.models.trace import TraceKind


def make_precedent_search(index: PrecedentIndex) -> Node:
    async def precedent_search(state: RunState) -> Update:
        assert state.intake is not None
        description = describe_case(state.case, state.intake)

        try:
            embedding = await index.embed(description)
            found = await index.search(embedding, state.user_id, state.exclude_case_ids)
        except Exception as error:  # noqa: BLE001 - a failed lookup must not stop the case
            emit(
                "precedents",
                TraceKind.ERROR,
                f"Precedent search failed, deciding without precedents: {error}",
            )

            return {
                "description": description,
                "flags": guards.add_flag(state.flags, guards.FLAG_PRECEDENTS_UNAVAILABLE),
            }

        emit(
            "precedents",
            TraceKind.PRECEDENTS,
            f"{len(found)} similar past decision(s)" if found else "No similar past decisions",
            precedents=[p.model_dump(mode="json") for p in found],
        )

        return {"description": description, "embedding": embedding, "precedents": found}

    return precedent_search
