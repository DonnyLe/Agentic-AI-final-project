"""Voice approval routes: start a spoken session, and receive the agent's decision."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from kangaroo.api.schemas import (
    VoiceDecision,
    VoiceDecisionResult,
    VoiceSession,
    VoiceSessionRequest,
)
from kangaroo.api.services import ServicesDep
from kangaroo.live.approvers import load_approvers, spoken_names
from kangaroo.review import ReviewError, same_person
from kangaroo.voice import (
    VoiceConfig,
    VoiceTokenError,
    VoiceUnavailableError,
    can_use_voice,
    signed_url,
    spoken_variables,
)

# Behind the access token: the approver's browser calls this.
router = APIRouter(prefix="/voice", tags=["voice"])

# Public: ElevenLabs calls this and can't send the access token. It has its own secret.
webhook = APIRouter(prefix="/voice", tags=["voice"])


def voice_config(request: Request) -> VoiceConfig:
    config = request.app.state.voice

    if config is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice approvals aren't set up.")

    return config


DONE = {"approve": "Approved.", "reject": "Rejected."}

VoiceDep = Annotated[VoiceConfig, Depends(voice_config)]


@router.post("/session")
async def start_session(
    body: VoiceSessionRequest, svc: ServicesDep, config: VoiceDep
) -> VoiceSession:
    evaluation = await svc.repo.get_evaluation(body.evaluation_id)

    if evaluation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No run {body.evaluation_id}.")

    if not can_use_voice(evaluation):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This run isn't waiting for a spoken approval."
        )

    candidates = body.approvers or [body.approver]
    approvers = await load_approvers(svc.repo, evaluation)
    allowed = approvers.among(candidates)

    if not allowed:
        named = [c for c in candidates if c.strip()]
        proposer = next(
            (c for c in named if any(same_person(c, p) for p in evaluation.proposers)), None
        )

        if len(named) == 1 and proposer:
            detail = f"{proposer} proposed this action and can't approve it."
        else:
            detail = f"No one here can approve this. It needs {approvers.rule}."

        raise HTTPException(status.HTTP_409_CONFLICT, detail)

    stored = await svc.repo.get_case(evaluation.case_id)
    candidate = stored.case.content.candidate_action if stored else ""
    token = config.tokens.mint(evaluation.id, allowed, config.token_seconds)

    try:
        url = await signed_url(config)
    except VoiceUnavailableError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from error

    return VoiceSession(
        signed_url=url,
        dynamic_variables=spoken_variables(evaluation, candidate, spoken_names(allowed), token),
    )


@webhook.post("/decision")
async def submit_decision(
    body: VoiceDecision,
    svc: ServicesDep,
    config: VoiceDep,
    x_voice_secret: Annotated[str | None, Header()] = None,
) -> VoiceDecisionResult:
    if not config.webhook_secret_matches(x_voice_secret):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or wrong voice secret.")

    try:
        evaluation_id, allowed = config.tokens.verify(body.session_token)
    except VoiceTokenError as error:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, str(error)) from error

    if len(allowed) == 1:
        approver = allowed[0]
    else:
        # Several could decide; the agent asked who is, and only they count.
        approver = next((a for a in allowed if same_person(a, body.approver)), "")

        if not approver:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Ask which of {spoken_names(allowed)} is deciding, and pass their name.",
            )

    try:
        if body.decision == "approve":
            await svc.reviews.approve(evaluation_id, approver, note="Approved by voice.")
        else:
            await svc.reviews.decline(evaluation_id, approver, body.reason)
    except ReviewError as error:
        raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error

    return VoiceDecisionResult(recorded=True, decision=body.decision, message=DONE[body.decision])
