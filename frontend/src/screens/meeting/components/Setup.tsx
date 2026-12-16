import { useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { CaseSummary } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";
import { Notice } from "@/components/Notice.tsx";
import { PillToggle } from "@/components/PillToggle.tsx";
import { GoogleCalendarCard } from "@/screens/meeting/components/GoogleCalendarCard.tsx";
import type { Meeting } from "@/screens/meeting/room.ts";

const SPEEDS = [
  { label: "Fast (0.5s per line)", seconds: 0.5 },
  { label: "Normal (2s per line)", seconds: 2 },
] as const;

const MODES = [true, false];

interface SetupProps {
  cases: CaseSummary[];
  onStart: (meeting: Meeting) => void;
}

/** Choose a live meeting or a replay, and start it. */
export function Setup({ cases, onStart }: SetupProps) {
  const [live, setLive] = useState(true);
  const [caseId, setCaseId] = useState("");
  const [seconds, setSeconds] = useState<number>(SPEEDS[0].seconds);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);

  const begin = async () => {
    setStarting(true);
    setError("");

    try {
      const started = live
        ? await api.meetings.startLive(caseId || null)
        : await api.meetings.startReplay(caseId, seconds);

      onStart({ id: started.meeting_id, live, blank: live && !caseId });
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't start the meeting.");
    } finally {
      setStarting(false);
    }
  };

  return (
    <div className="mx-auto w-full max-w-xl p-6">
      <h1 className="text-lg font-medium">{live ? "Start a live meeting" : "Replay a meeting"}</h1>
      <p className="mt-1 text-[13px] text-ink-2">
        {live
          ? "Everyone shares one laptop, adds themselves with their role, and holds their own button to talk. Kangaroo catches actions people propose, checks them against policy and asks someone else to approve."
          : "Kangaroo reads a recorded transcript line by line, then does the same: catch actions, check policy, ask for approval."}
      </p>
      <div className="mt-4 flex gap-1.5">
        <PillToggle
          options={MODES}
          value={live}
          onChange={setLive}
          label={(option) => (option ? "Live (microphone)" : "Replay a recording")}
        />
      </div>
      <div className="mt-4 space-y-3">
        <label className="block text-xs text-ink-3">
          {live ? "Team systems" : "Meeting to replay"}
          <select
            value={caseId}
            onChange={(event) => setCaseId(event.target.value)}
            className={`${INPUT} mt-1 w-full`}
          >
            <option value="">
              {live
                ? "Blank board: no tickets yet, the team is the people you add"
                : "Choose a meeting…"}
            </option>
            {cases.map((item) => (
              <option key={item.id} value={item.id}>
                {item.id} · {item.meeting_type} · {item.candidate_action.slice(0, 60)}
              </option>
            ))}
          </select>
        </label>
        {!live && (
          <select
            value={seconds}
            onChange={(event) => setSeconds(Number(event.target.value))}
            className={`${INPUT} w-full`}
          >
            {SPEEDS.map((speed) => (
              <option key={speed.seconds} value={speed.seconds}>
                {speed.label}
              </option>
            ))}
          </select>
        )}
        {live && <GoogleCalendarCard />}
        <button
          type="button"
          onClick={() => void begin()}
          disabled={(!live && !caseId) || starting}
          className="w-full rounded-lg bg-ink py-2.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          Start meeting
        </button>
        {error && <Notice tone="error">{error}</Notice>}
      </div>
    </div>
  );
}
