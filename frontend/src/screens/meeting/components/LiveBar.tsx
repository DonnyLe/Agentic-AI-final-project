import { useCallback, useEffect, useState } from "react";

import { api } from "@/api/client.ts";
import type { Participant } from "@/api/types.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { useLatest } from "@/hooks/useLatest.ts";
import { usePushToTalk } from "@/hooks/usePushToTalk.ts";
import { BUTTON } from "@/screens/meeting/buttons.ts";
import { AddPersonForm } from "@/screens/meeting/components/AddPersonForm.tsx";
import { PersonButton } from "@/screens/meeting/components/PersonButton.tsx";
import { liveStatus } from "@/screens/meeting/liveStatus.ts";
import { useTalkKeys } from "@/screens/meeting/useTalkKeys.ts";

interface LiveBarProps {
  meetingId: string;
  ended: boolean;
  paused: boolean;
  people: Participant[];
  onPeople: (people: Participant[]) => void;
  /** Someone is talking, or their last words are still coming in. */
  onBusy: (busy: boolean) => void;
  autoAsk: boolean;
  onAutoAsk: (on: boolean) => void;
  /** During an approval call: who is holding their name button to answer. */
  answering: string | null;
  onAnswer: (person: string | null) => void;
}

/** The talk strip of a live meeting: one push-to-talk button per person at the laptop. */
export function LiveBar({
  meetingId,
  ended,
  paused,
  people,
  onPeople,
  onBusy,
  autoAsk,
  onAutoAsk,
  answering,
  onAnswer,
}: LiveBarProps) {
  const [error, setError] = useState("");
  const report = (reason: Error) => setError(reason.message);

  const ptt = usePushToTalk((speaker, text) => {
    api.meetings.sendSegment(meetingId, speaker, text).catch(report);
  });

  const { press, release } = ptt;
  const locked = ended || paused;
  const onCall = useLatest(paused && !ended);

  // During an approval call the buttons don't transcribe (the call has the mic); holding one
  // says who is answering.
  const hold = useCallback(
    (person: string) => (onCall.current ? onAnswer(person) : press(person)),
    [onCall, onAnswer, press],
  );

  const letGo = useCallback(
    () => (onCall.current ? onAnswer(null) : release()),
    [onCall, onAnswer, release],
  );

  useEffect(() => onBusy(ptt.busy), [ptt.busy, onBusy]);

  // The server builds the meeting's roster from these roles.
  useEffect(() => {
    if (!ended) {
      api.meetings.setParticipants(meetingId, people).catch(report);
    }
  }, [meetingId, people, ended]);

  // An approval call or the end of the meeting takes the floor from whoever is talking.
  useEffect(() => {
    if (locked) {
      release();
    }
  }, [locked, release]);

  useTalkKeys(people, ended, hold, letGo);

  return (
    <div className="border-b border-line bg-white px-6 py-3">
      <div className="flex flex-wrap items-center gap-2">
        {people.map((person, index) => {
          const holding = paused ? answering === person.name : ptt.talking === person.name;

          return (
            <PersonButton
              key={person.name}
              person={person}
              number={index + 1}
              holding={holding}
              answering={paused}
              disabled={ended || (!paused && (!ptt.supported || (ptt.busy && !holding)))}
              removable={!ptt.busy}
              onHold={() => hold(person.name)}
              onLetGo={letGo}
              onRemove={() => onPeople(people.filter((other) => other.name !== person.name))}
            />
          );
        })}
        <AddPersonForm people={people} onPeople={onPeople} />
        <label className="ml-auto flex items-center gap-1.5 text-xs text-ink-2">
          <input
            type="checkbox"
            checked={autoAsk}
            onChange={(event) => onAutoAsk(event.target.checked)}
          />
          Ask out loud at pauses
        </label>
        <button
          type="button"
          onClick={() => {
            release();
            api.meetings.end(meetingId).catch(report);
          }}
          disabled={ended}
          className={`${BUTTON} border-line bg-white text-ink-2 hover:border-bad/40 hover:text-bad`}
        >
          End meeting
        </button>
      </div>
      <p className="mt-1.5 truncate text-xs text-ink-3">{liveStatus(paused, answering, ptt)}</p>
      {!ptt.supported && (
        <ErrorBanner
          message="This browser has no speech recognition. Use Chrome, Edge or Safari."
          className="mt-2"
        />
      )}
      {(ptt.error || error) && <ErrorBanner message={ptt.error || error} className="mt-2" />}
    </div>
  );
}
