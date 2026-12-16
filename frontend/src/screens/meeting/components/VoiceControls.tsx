import { useContext, useEffect, useRef, useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { Approvers } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { rememberReviewer } from "@/components/review/reviewer.ts";
import { type RecordDecision, useVoiceApproval } from "@/hooks/useVoiceApproval.ts";
import { pickDecider } from "@/screens/meeting/approvers.ts";
import { RoomContext } from "@/screens/meeting/room.ts";

interface VoiceControlsProps {
  evaluationId: string;
  approvers: Approvers;
  onEnded: () => void;
  /** The name to start with: someone who may decide this, or empty. */
  initialName: string;
}

export function VoiceControls({
  evaluationId,
  approvers,
  onEnded,
  initialName,
}: VoiceControlsProps) {
  const [name, setName] = useState(initialName);
  const room = useContext(RoomContext);
  const { autoDone, meetingId, setInCall } = room;
  const auto = room.autoTarget === evaluationId;
  const callAudience = useRef<string[]>([]);

  const record: RecordDecision = async (decision, reason) => {
    const decider = pickDecider(approvers, callAudience.current, room.answerer());

    if (!decider) {
      return "Not recorded: nobody held their name button. Ask whoever is deciding to hold their name button and answer again.";
    }

    try {
      await api.meetings.decide(meetingId, evaluationId, {
        decision,
        reviewer: decider,
        note: reason.trim() || (decision === "approve" ? "Approved by voice." : ""),
      });

      return `Recorded: ${decider} ${decision === "approve" ? "approved" : "rejected"} it.`;
    } catch (reason) {
      return `Not recorded: ${reason instanceof ApiError ? reason.message : "the server didn't answer"}`;
    }
  };

  const voice = useVoiceApproval(
    evaluationId,
    () => {
      if (auto) {
        autoDone();
      }

      onEnded();
    },
    record,
  );

  const calling = voice.state !== "idle";
  const autoStarted = useRef(false);
  const { start } = voice;

  useEffect(() => {
    setInCall(calling);

    return () => setInCall(false);
  }, [calling, setInCall]);

  // Kangaroo's turn at a pause: put the prompt to everyone at the laptop who may decide it.
  useEffect(() => {
    if (!auto || autoStarted.current) {
      return;
    }

    autoStarted.current = true;
    callAudience.current = room.people;
    start(room.people).then(
      () => undefined,
      () => autoDone(),
    );
  }, [auto, start, room.people, autoDone]);

  // A refused or failed start never connects; hand the floor back.
  useEffect(() => {
    if (auto && autoStarted.current && voice.state === "idle" && voice.error) {
      autoDone();
    }
  }, [auto, voice.state, voice.error, autoDone]);

  const talk = () => {
    rememberReviewer(name.trim());
    callAudience.current = [name.trim()];
    void voice.start([name.trim()]);
  };

  return (
    <div className="mt-4 rounded-lg border border-line bg-white p-3">
      <p className="text-xs font-medium text-ink-2">Approve by voice</p>
      <div className="mt-2 flex gap-2">
        <input
          value={name}
          onChange={(event) => setName(event.target.value)}
          placeholder="Your name"
          disabled={calling}
          className={`${INPUT} flex-1`}
        />
        {voice.state === "live" ? (
          <button
            type="button"
            onClick={() => void voice.stop()}
            className="rounded-lg bg-bad px-3 py-1.5 text-sm font-medium text-white"
          >
            Hang up
          </button>
        ) : (
          <button
            type="button"
            onClick={talk}
            disabled={!name.trim() || calling}
            className="rounded-lg bg-ink px-3 py-1.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
          >
            {calling ? "Connecting…" : "Talk to Kangaroo"}
          </button>
        )}
      </div>
      {voice.state === "live" && (
        <p className="mt-2 text-xs text-ink-3">
          {voice.speaking
            ? "Kangaroo is speaking…"
            : "Listening. Hold your name button and say approve or reject."}
        </p>
      )}
      {voice.error && <ErrorBanner message={voice.error} className="mt-2" />}
    </div>
  );
}
