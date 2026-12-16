"""Where a meeting's transcript comes from. A Zoom adapter would implement the same protocol.

Architecture
------------
    [live/meetings.py: MeetingService]
       start_replay() --> ReplaySource(stored segments)
       start_live()   --> QueueSource()
       push()         --> QueueSource.add() --> speaker_id() --> asyncio.Queue
       end()          --> QueueSource.close() --> asyncio.Queue  (None = end marker)
       _run()         --> TranscriptSource.segments()   (async for, until the source ends)
                             |
                             +--> ReplaySource: sleep delay_seconds, yield the next segment
                             +--> QueueSource: await queue.get() until None

    speaker_id() is also used by live/board.py roster_of().
"""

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


def speaker_id(speaker: str) -> str:
    slug = "-".join("".join(c if c.isalnum() else " " for c in speaker.lower()).split())

    return slug or "speaker"


class QueueSource:
    """Lines pushed in as people speak (from a browser microphone, or later a Zoom bot).

    The meeting ends when `close` is called, after the lines already pushed are heard.
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[Segment | None] = asyncio.Queue()
        self._count = 0
        self.closed = False

    def add(self, speaker: str, text: str) -> Segment:
        self._count += 1
        segment = Segment(
            segment_id=f"s{self._count}",
            speaker_id=speaker_id(speaker),
            speaker=speaker,
            text=text,
        )
        self._queue.put_nowait(segment)

        return segment

    def close(self) -> None:
        self.closed = True
        self._queue.put_nowait(None)

    async def segments(self) -> AsyncIterator[Segment]:
        while (segment := await self._queue.get()) is not None:
            yield segment
