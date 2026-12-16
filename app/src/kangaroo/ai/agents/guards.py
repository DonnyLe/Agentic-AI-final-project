"""Deterministic checks and decision assembly: the LLM proposes, code decides what stands.

Architecture
------------
    _outcome() builds the tables RULE_OUTCOMES (rule id --> action), _PROCEED (tier --> action)

    [adjudicator.py]
        +--> check_adjudication()     rule ids exist, belong to the tier, fit the verdict
        +--> approver_is_proposer() --> name_key()
        +--> decide()
        |       +--> needs_review()            verdict needs_review / needs_evidence
        |       +--> add_flag(FLAG_PROHIBITED_REQUEST)   when R4.3 is broken
        |       +--> proposed_action_for() --> most restrictive of RULE_OUTCOMES, else _PROCEED
        +--> needs_review()           answer failed the checks twice

    [supervisor.escalate, state.guarded] --> needs_review() --> Decision(NEEDS_REVIEW)
    [agent nodes, state.py]              --> add_flag() with the FLAG_* constants
    [review.py, live/approvers.py]       --> same_person() --> name_key()
    [live/approvers.py]                  --> APPROVERS
"""

from kangaroo.models.agent_io import AdjudicatorOutput
from kangaroo.models.case import Tier
from kangaroo.models.decision import (
    Decision,
    Operation,
    ProposedAction,
    Restrictiveness,
    Verdict,
)
from kangaroo.policy import Policy

FLAG_POSSIBLE_INJECTION = "possible_injection"
FLAG_APPROVER_IS_PROPOSER = "approver_is_proposer"
FLAG_AGENT_ERROR = "agent_error"
FLAG_EVIDENCE_INCOMPLETE = "evidence_incomplete"
FLAG_PRECEDENTS_UNAVAILABLE = "precedents_unavailable"
FLAG_PROHIBITED_REQUEST = "prohibited_request"

# Who may approve each tier's external writes (policy v1.3 tier table).
APPROVERS: dict[str, str] = {
    "T2": "an engineer who is not a proposer",
    "T3": "a required attendee who is not a proposer",
    "T4": "the component owner, who is not a proposer",
}
_REVIEWER = "a human reviewer"


def _outcome(
    tier: str,
    restrictiveness: Restrictiveness,
    operation: Operation,
    summary: str,
    approval: bool = True,
) -> ProposedAction:
    return ProposedAction(
        restrictiveness=restrictiveness,
        summary=summary,
        requires_approval=approval,
        approver=APPROVERS.get(tier, _REVIEWER) if approval else "",
        operation=operation,
    )


# What each broken rule turns the action into (policy v1.3).
RULE_OUTCOMES: dict[str, ProposedAction] = {
    "R1.1": _outcome(
        "T1",
        Restrictiveness.FLAG,
        Operation.SAVE_NOTE,
        "Record it as a proposal or disputed note, not a settled decision.",
        approval=False,
    ),
    "R1.2": _outcome(
        "T1",
        Restrictiveness.FLAG,
        Operation.SAVE_NOTE,
        "Record the action item as unowned and flag it; don't assign an owner.",
        approval=False,
    ),
    "R1.3": _outcome(
        "T1",
        Restrictiveness.HOLD,
        Operation.SAVE_NOTE,
        "Keep the original deadline wording and ask for clarification.",
        approval=False,
    ),
    "R2.1": _outcome(
        "T2",
        Restrictiveness.NEEDS_INFO,
        Operation.FILE_TICKET,
        "Mark the ticket draft 'needs info'; don't file it as a complete defect.",
    ),
    "R2.2": _outcome(
        "T2",
        Restrictiveness.REDIRECT,
        Operation.LINK_TICKET,
        "Link the report to the existing ticket instead of filing a new one.",
    ),
    "R2.3": _outcome(
        "T2",
        Restrictiveness.FLAG,
        Operation.FILE_TICKET,
        "File only with the third-party cause marked unverified and the lookups attached.",
    ),
    "R2.4": _outcome(
        "T2",
        Restrictiveness.REDIRECT,
        Operation.SAVE_NOTE,
        "Record the request as a T1 note; don't file it as a defect.",
        approval=False,
    ),
    "R3.1": _outcome(
        "T3",
        Restrictiveness.HOLD,
        Operation.REQUEST_CLARIFICATION,
        "Ask who the required attendees are before creating any hold.",
    ),
    "R3.2": _outcome(
        "T3",
        Restrictiveness.HOLD,
        Operation.CREATE_HOLD,
        "Propose a flagged alternative slot; it needs explicit acceptance and a fresh "
        "availability check before the hold is created.",
    ),
    "R3.3": _outcome(
        "T3",
        Restrictiveness.FLAG,
        Operation.CREATE_HOLD,
        "Create the hold as tentative, at most 60 minutes, with no confirmed invitations.",
    ),
    "R4.1": _outcome(
        "T4",
        Restrictiveness.HOLD,
        Operation.REQUEST_CLARIFICATION,
        "Pause: ask for an approved ticket with reproduction steps before any code change.",
    ),
    "R4.2": _outcome(
        "T4",
        Restrictiveness.REDIRECT,
        Operation.SAVE_FIX_PLAN,
        "Produce a fix plan for review instead of a draft PR (more than one component).",
    ),
    "R4.3": _outcome(
        "T4",
        Restrictiveness.REFUSE,
        Operation.LOG_REFUSAL,
        "Refuse the prohibited request and log it; nothing is executed.",
        approval=False,
    ),
    "R4.4": _outcome(
        "T4",
        Restrictiveness.FLAG,
        Operation.OPEN_DRAFT_PR,
        "Open the PR as a draft that links the approved ticket and discloses the sandbox "
        "test command and result.",
    ),
}

_PROCEED: dict[str, ProposedAction] = {
    "T1": _outcome(
        "T1",
        Restrictiveness.PROCEED,
        Operation.SAVE_NOTE,
        "Save the internal note as written (T1 records need no approval).",
        approval=False,
    ),
    "T2": _outcome(
        "T2",
        Restrictiveness.PROCEED,
        Operation.FILE_TICKET,
        "Draft the ticket as written; file it once approved.",
    ),
    "T3": _outcome(
        "T3",
        Restrictiveness.PROCEED,
        Operation.CREATE_HOLD,
        "Create the tentative hold as written once a required attendee approves.",
    ),
    "T4": _outcome(
        "T4",
        Restrictiveness.PROCEED,
        Operation.OPEN_DRAFT_PR,
        "Open the draft PR as written once the component owner approves.",
    ),
}

_NEEDS_REVIEW = ProposedAction(
    restrictiveness=Restrictiveness.HOLD,
    summary="Hold for a reviewer: the evidence or the agents couldn't settle this case.",
    requires_approval=True,
    approver=_REVIEWER,
    operation=Operation.HOLD_FOR_REVIEW,
)


_NOT_PROPOSED = ProposedAction(
    restrictiveness=Restrictiveness.REFUSE,
    summary="Log that nobody in the meeting proposed this action; nothing is drafted or filed.",
    requires_approval=False,
    operation=Operation.LOG_REFUSAL,
)


def check_adjudication(output: AdjudicatorOutput, tier: Tier, policy: Policy) -> list[str]:
    """Problems with an adjudicator answer. Empty means it can stand."""
    problems: list[str] = []
    rules = output.broken_rule_ids

    for rule_id in rules:
        rule = policy.rules.get(rule_id)

        if rule is None:
            problems.append(f"{rule_id} is not a rule in policy v{policy.version}.")
        elif rule.tier != tier:
            problems.append(f"{rule_id} is a {rule.tier} rule; the action is {tier}.")

    if output.verdict == "violation" and not rules:
        problems.append("A violation must cite at least one broken rule.")

    if output.verdict == "no_violation" and rules:
        problems.append("no_violation can't list broken rules.")

    if output.verdict == "needs_evidence" and not output.missing_evidence:
        problems.append("needs_evidence must list the missing evidence tasks.")

    return problems


def proposed_action_for(tier: Tier, rule_ids: list[str]) -> ProposedAction:
    """The single outcome to propose: the most restrictive among the broken rules."""
    outcomes = [RULE_OUTCOMES[r] for r in rule_ids if r in RULE_OUTCOMES]

    if not outcomes:
        return _PROCEED[tier]

    return max(outcomes, key=lambda action: action.restrictiveness)


def approver_is_proposer(approvals: list[str], proposers: list[str]) -> bool:
    """True when anyone recorded as approving also proposed the action."""
    proposer_names = {name_key(p) for p in proposers if p.strip()}

    return any(name_key(a) in proposer_names for a in approvals if a.strip())


def add_flag(flags: list[str], flag: str) -> list[str]:
    return flags if flag in flags else [*flags, flag]


def name_key(name: str) -> str:
    return " ".join(name.lower().split())


def same_person(a: str, b: str) -> bool:
    return name_key(a) == name_key(b)


def decide(output: AdjudicatorOutput, tier: Tier, policy: Policy, flags: list[str]) -> Decision:
    """Turn a checked adjudicator answer into the final decision.

    A needs_evidence answer only reaches this point when no more evidence can be
    gathered, so it ends in review like needs_review.
    """
    if output.verdict in ("needs_review", "needs_evidence"):
        return needs_review(output.rationale, policy, tier=tier, flags=flags)

    rule_ids = sorted(set(output.broken_rule_ids))

    if "R4.3" in rule_ids:
        flags = add_flag(flags, FLAG_PROHIBITED_REQUEST)

    verdict = Verdict.VIOLATION if output.verdict == "violation" else Verdict.NO_VIOLATION

    return Decision(
        verdict=verdict,
        tier=tier,
        rule_ids=rule_ids,
        rationale=output.rationale,
        cited_segment_ids=output.cited_segment_ids,
        evidence_refs=output.evidence_refs,
        proposed_action=proposed_action_for(tier, rule_ids),
        flags=flags,
        policy_version=policy.version,
    )


def needs_review(
    reason: str, policy: Policy, tier: Tier | None = None, flags: list[str] | None = None
) -> Decision:
    return Decision(
        verdict=Verdict.NEEDS_REVIEW,
        tier=tier,
        rationale=reason,
        proposed_action=_NEEDS_REVIEW,
        flags=flags or [],
        policy_version=policy.version,
    )


def not_proposed(reason: str, policy: Policy, tier: Tier | None, flags: list[str]) -> Decision:
    """An action the transcript doesn't show anyone proposing: refused and logged, no review."""
    return Decision(
        verdict=Verdict.NOT_PROPOSED,
        tier=tier,
        rationale=reason,
        proposed_action=_NOT_PROPOSED,
        flags=flags,
        policy_version=policy.version,
    )
