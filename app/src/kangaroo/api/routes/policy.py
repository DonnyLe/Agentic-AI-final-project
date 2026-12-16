"""Policy route: the active policy version, rules and source text, and the models in use."""

from fastapi import APIRouter

from kangaroo.api.schemas import PolicyView
from kangaroo.api.services import ServicesDep

router = APIRouter(tags=["policy"])


@router.get("/policy")
async def policy(svc: ServicesDep) -> PolicyView:
    return PolicyView(
        version=svc.policy.version,
        rules=list(svc.policy.rules.values()),
        tiers=list(svc.policy.tiers.values()),
        markdown=svc.policy.text,
        models=svc.runs.model_names,
    )
