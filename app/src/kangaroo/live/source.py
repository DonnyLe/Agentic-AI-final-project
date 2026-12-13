"""Where a meeting's transcript comes from. A Zoom adapter would implement the same protocol."""

import asyncio
from collections.abc import AsyncIterator, Sequence
from typing import Protocol

from kangaroo.models.case import Segment


class TranscriptSource(Protocol):
    def segments(self) -> AsyncIterator[Segment]: ...


class ReplaySource:
    """Replays a recorded meeting on a timer: deterministic, with no outside service."""

    def __init__(self, segments: Sequence[Segment], delay_seconds: float = 2.0) -> None:
        self._segments = list(segments)
        self.delay_seconds = delay_seconds

    async def segments(self) -> AsyncIterator[Segment]:
        for segment in self._segments:
            if self.delay_seconds > 0:
                await asyncio.sleep(self.delay_seconds)

            yield segment
