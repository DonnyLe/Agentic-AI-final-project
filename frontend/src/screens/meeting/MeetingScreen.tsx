import { useEffect, useState } from "react";

import { api } from "@/api/client.ts";
import { useApi, useMeetingStream } from "@/api/hooks.ts";
import type { CaseSummary, Participant, Rule } from "@/api/types.ts";
import type { AgentActivity } from "@/agentActivity.ts";
import { TopBar } from "@/components/TopBar.tsx";
import { KangarooFeed } from "@/screens/meeting/components/KangarooFeed.tsx";
import { LiveBar } from "@/screens/meeting/components/LiveBar.tsx";
import { LiveTranscript } from "@/screens/meeting/components/LiveTranscript.tsx";
import { Setup } from "@/screens/meeting/components/Setup.tsx";
import { itemsOf, scanOf, segmentsOf, speechEnded } from "@/screens/meeting/items.ts";
import { readAutoAsk, readPeople, writeAutoAsk, writePeople } from "@/screens/meeting/people.ts";
import { type Meeting, RoomContext } from "@/screens/meeting/room.ts";
import { useAnswerer } from "@/screens/meeting/useAnswerer.ts";
import { useAutoAsk } from "@/screens/meeting/useAutoAsk.ts";
import { useMeetingActivity } from "@/screens/meeting/useMeetingActivity.ts";

interface MeetingScreenProps {
  meeting: Meeting | null;
  onMeeting: (meeting: Meeting | null) => void;
  cases: CaseSummary[];
  rules: Rule[];
  onDecided: () => void;
  onActivity: (activity: AgentActivity) => void;
}

export function MeetingScreen({
  meeting,
  onMeeting,
  cases,
  rules,
  onDecided,
  onActivity,
}: MeetingScreenProps) {
  const [inCall, setInCall] = useState(false);
  const [people, setPeople] = useState(readPeople);
  const [autoAsk, setAutoAsk] = useState(readAutoAsk);
  const { answering, onAnswer, lastAnswerer } = useAnswerer(inCall);
  const stream = useMeetingStream(meeting?.id ?? null);
  const items = itemsOf(stream.events);
  const segments = segmentsOf(stream.events);
  const [incoming, setIncoming] = useState(false);
  const freshId = incoming ? (segments.at(-1)?.segment_id ?? null) : null;

  useEffect(() => {
    if (segments.length === 0) {
      return;
    }

    setIncoming(true);
    const timer = window.setTimeout(() => setIncoming(false), 2800);

    return () => window.clearTimeout(timer);
  }, [segments.length]);
  const auto = useAutoAsk(items, meeting?.live === true && autoAsk, inCall);
  useMeetingActivity(items, scanOf(stream.events), onActivity);

  const board = useApi(
    `board:${meeting?.id}`,
    meeting?.blank ? () => api.meetings.board(meeting.id) : null,
  );

  const decided = () => {
    board.reload();
    onDecided();
  };

  const savePeople = (next: Participant[]) => {
    setPeople(next);
    writePeople(next);
  };

  const leave = () => {
    if (meeting?.live && !stream.ended) {
      // A live meeting waits for its last line; leaving ends it so the server stops too.
      api.meetings.end(meeting.id).catch(() => undefined);
    }

    onMeeting(null);
  };

  return (
    <RoomContext.Provider
      value={{
        meetingId: meeting?.id ?? "",
        people: people.map((person) => person.name),
        autoTarget: auto.autoTarget,
        autoDone: auto.autoDone,
        answerer: () => lastAnswerer.current,
        setInCall,
      }}
    >
      <TopBar crumbs={["Meeting room"]}>
        {meeting && (
          <button
            type="button"
            onClick={leave}
            className="rounded-lg border border-line bg-white px-3 py-1.5 text-sm text-ink-2 hover:border-ink-3"
          >
            {stream.ended ? "New meeting" : "Leave"}
          </button>
        )}
      </TopBar>
      {meeting === null ? (
        <div className="min-h-0 flex-1 overflow-y-auto">
          <Setup cases={cases} onStart={onMeeting} />
        </div>
      ) : (
        <>
          {meeting.live && (
            <LiveBar
              meetingId={meeting.id}
              ended={stream.ended}
              paused={inCall}
              people={people}
              onPeople={savePeople}
              onBusy={auto.onBusy}
              autoAsk={autoAsk}
              answering={answering}
              onAnswer={onAnswer}
              onAutoAsk={(on) => {
                setAutoAsk(on);
                writeAutoAsk(on);
              }}
            />
          )}
          <div className="grid min-h-0 flex-1 grid-cols-2 divide-x divide-line">
            <section className="flex min-h-0 flex-col p-6">
              <h2 className="mb-3 flex items-center gap-2 text-xs font-medium text-ink-3">
                Transcript
                {speechEnded(stream.events) ? " (ended)" : ""}
                {incoming && !speechEnded(stream.events) && (
                  <span className="rounded-full bg-forest/10 px-2 py-0.5 text-[10.5px] font-medium text-forest">
                    New line
                  </span>
                )}
              </h2>
              <LiveTranscript segments={segments} freshId={freshId} />
            </section>
            <KangarooFeed
              events={stream.events}
              items={items}
              tickets={meeting.blank ? (board.data ?? []) : null}
              rules={rules}
              ended={stream.ended}
              onDecided={decided}
            />
          </div>
        </>
      )}
    </RoomContext.Provider>
  );
}
