"""The app's shared services, handed to route handlers through `ServicesDep`.

Architecture
------------
    [app.py] production_services() (or tests/fakes.py) --> Services(...)
        --> app.state.services  (set in lifespan startup)

    route handler(svc: ServicesDep) --> get_services(request) --> app.state.services
        [api/routes/cases, runs, policy, voice, meetings]

    Services: repo (Repository), runs (RunService), policy (Policy),
              reviews (ReviewService), meetings (MeetingService)
"""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Request

from kangaroo.ai.agents.runner import RunService
from kangaroo.db.repository import Repository
from kangaroo.live.meetings import MeetingService
from kangaroo.policy import Policy
from kangaroo.review import ReviewService


@dataclass
class Services:
    repo: Repository
    runs: RunService
    policy: Policy
    reviews: ReviewService
    meetings: MeetingService


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]
