"""Voice approval route: start a spoken session for a run waiting for a reviewer.

Architecture
------------
    [frontend meeting page]
          |
          v
    POST /api/voice/session   start_session()
          |  VoiceDep: voice_config() --> app.state.voice   (503 if not set up)
          +--> repo.get_evaluation()                        404 if missing
          +--> voice.can_use_voice()                        409 if not awaiting approval
          +--> approvers.load_approvers() --> Approvers.among(body.approvers)
          |        none allowed --> _refusal() --> 409
          +--> repo.get_case()                              (candidate_action)
          +--> voice.signed_url() --> [ElevenLabs API]      502 on VoiceUnavailableError
          v
    VoiceSession(signed_url, voice.spoken_variables(..., spoken_names(allowed)))
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, status

from kangaroo.api.schemas import VoiceSession, VoiceSessionRequest
from kangaroo.api.services import ServicesDep
from kangaroo.live.approvers import Approvers, load_approvers, spoken_names
from kangaroo.voice import (
    VoiceConfig,
    VoiceUnavailableError,
    can_use_voice,
    signed_url,
    spoken_variables,
)

router = APIRouter(prefix="/voice", tags=["voice"])


def voice_config(request: Request) -> VoiceConfig:
    config = request.app.state.voice

    if config is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Voice approvals aren't set up.")

    return config


VoiceDep = Annotated[VoiceConfig, Depends(voice_config)]


def _refusal(approvers: Approvers, candidates: list[str]) -> str:
    named = [c for c in candidates if c.strip()]
    proposer = next((c for c in named if approvers.proposed(c)), None)

    if len(named) == 1 and proposer:
        return f"{proposer} proposed this action and can't approve it."

    return f"No one here can approve this. It needs {approvers.rule}."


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

    approvers = await load_approvers(svc.repo, evaluation)
    allowed = approvers.among(body.approvers)

    if not allowed:
        raise HTTPException(status.HTTP_409_CONFLICT, _refusal(approvers, body.approvers))

    stored = await svc.repo.get_case(evaluation.case_id)
    candidate = stored.case.content.candidate_action if stored else ""

    try:
        url = await signed_url(config)
    except VoiceUnavailableError as error:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(error)) from error

    return VoiceSession(
        signed_url=url,
        dynamic_variables=spoken_variables(evaluation, candidate, spoken_names(allowed)),
    )
