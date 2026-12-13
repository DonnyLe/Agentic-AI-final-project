import { createContext, useContext, useEffect, useState } from "react";

import {
  api,
  ApiError,
  type CaseSummary,
  type MeetingEvent,
  type Rule,
  type Segment,
  useApi,
  useMeetingStream,
} from "@/api.ts";
import {
  ProposedActionCard,
  readReviewer,
  rememberReviewer,
  ReviewForm,
} from "@/components/Review.tsx";
import { useMic } from "@/components/Mic.tsx";
import { Notice, TopBar } from "@/components/Shell.tsx";
import { useVoiceApproval } from "@/components/Voice.tsx";

const SPEEDS = [
  { label: "Fast (0.5s per line)", seconds: 0.5 },
  { label: "Normal (2s per line)", seconds: 2 },
] as const;

type Stage = "detected" | "checking" | "prompt" | "settled" | "failed";

interface Item {
  caseId: string;
  action: string;
  stage: Stage;
  evaluationId: string;
  label: string;
  summary: string;
  voiceOk: boolean;
  message: string;
}

const BLANK: Item = {
  caseId: "",
  action: "",
  stage: "detected",
  evaluationId: "",
  label: "",
  summary: "",
  voiceOk: false,
  message: "",
};

/** What Kangaroo has done so far, one entry per detected action, in order. */
export function itemsOf(events: MeetingEvent[]): Item[] {
  const items = new Map<string, Item>();

  for (const event of events) {
    if (
      event.kind === "segment" ||
      event.kind === "done" ||
      event.kind === "failed" ||
      event.kind === "notice"
    ) {
      continue;
    }

    const { case_id: caseId, action } = event.data;
    const previous = items.get(caseId) ?? { ...BLANK, caseId, action };

    switch (event.kind) {
      case "detected":
        items.set(caseId, previous);
        break;
      case "checking":
        items.set(caseId, {
          ...previous,
          stage: "checking",
          evaluationId: event.data.evaluation_id,
        });
        break;
      case "prompt":
        items.set(caseId, {
          ...previous,
          stage: "prompt",
          evaluationId: event.data.evaluation_id,
          label: event.data.label ?? "",
          summary: event.data.summary,
          voiceOk: event.data.voice_ok,
        });
        break;
      case "settled":
        items.set(caseId, { ...previous, stage: "settled", label: event.data.label ?? "" });
        break;
      case "run_failed":
        items.set(caseId, { ...previous, stage: "failed", message: event.data.message });
        break;
    }
  }

  return [...items.values()];
}

function noticesOf(events: MeetingEvent[]): string[] {
  return events.flatMap((event) => (event.kind === "notice" ? [event.data.message] : []));
}

function segmentsOf(events: MeetingEvent[]): Segment[] {
  return events.flatMap((event) => (event.kind === "segment" ? [event.data] : []));
}

const INPUT =
  "min-w-0 rounded-lg border border-line bg-white px-2.5 py-1.5 text-[13px] outline-none focus:border-ink-3";

/** Told when an approver is on a spoken call, so the meeting mic can pause meanwhile. */
const CallContext = createContext<(active: boolean) => void>(() => undefined);

function VoiceControls({ evaluationId, onEnded }: { evaluationId: string; onEnded: () => void }) {
  const [name, setName] = useState(readReviewer);
  const voice = useVoiceApproval(evaluationId, onEnded);
  const calling = voice.state !== "idle";
  const setInCall = useContext(CallContext);

  useEffect(() => {
    setInCall(calling);

    return () => setInCall(false);
  }, [calling, setInCall]);

  const talk = () => {
    rememberReviewer(name.trim());
    void voice.start(name.trim());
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
          {voice.speaking ? "Kangaroo is speaking…" : "Listening. Say approve or reject."}
        </p>
      )}
      {voice.error && (
        <div className="mt-2">
          <Notice tone="error">{voice.error}</Notice>
        </div>
      )}
    </div>
  );
}

function PromptCard({
  item,
  rules,
  onDecided,
}: {
  item: Item;
  rules: Rule[];
  onDecided: () => void;
}) {
  const run = useApi(`run:${item.evaluationId}`, () => api.run(item.evaluationId));
  const { reload } = run;

  const refresh = () => {
    reload();
    onDecided();
  };

  if (!run.data) {
    return run.error ? <Notice tone="error">{run.error.message}</Notice> : null;
  }

  const { evaluation, reviews } = run.data;

  if (evaluation.review_status !== "pending") {
    const review = reviews[0];

    return (
      <p className="mt-3 text-[13px] text-ink-2">
        {evaluation.review_status === "approved" ? "Approved" : "Rejected"}
        {review && ` by ${review.reviewer}`}
        {review?.note && `: ${review.note}`}
      </p>
    );
  }

  return (
    <div className="mt-3">
      <ProposedActionCard evaluation={evaluation} />
      {item.voiceOk && <VoiceControls evaluationId={item.evaluationId} onEnded={refresh} />}
      <div className="mt-4">
        <ReviewForm evaluation={evaluation} rules={rules} onSaved={refresh} />
      </div>
    </div>
  );
}

const STAGE_TEXT: Record<Stage, string> = {
  detected: "Heard an action",
  checking: "Checking policy…",
  prompt: "Needs approval",
  settled: "No approval needed",
  failed: "Check failed",
};

function ItemCard({
  item,
  rules,
  onDecided,
}: {
  item: Item;
  rules: Rule[];
  onDecided: () => void;
}) {
  return (
    <li className="rounded-xl border border-line bg-white px-4 py-3 shadow-card">
      <p className="text-xs font-medium text-ink-3">{STAGE_TEXT[item.stage]}</p>
      <p className="mt-1 text-[14px] leading-snug font-medium">{item.action}</p>
      {item.stage === "prompt" && <PromptCard item={item} rules={rules} onDecided={onDecided} />}
      {item.stage === "settled" && (
        <p className="mt-2 text-[13px] text-ink-2">Result: {item.label || "recorded"}.</p>
      )}
      {item.stage === "failed" && <p className="mt-2 text-[13px] text-bad">{item.message}</p>}
    </li>
  );
}

function Transcript({ segments }: { segments: Segment[] }) {
  return (
    <ol className="space-y-2.5">
      {segments.map((segment) => (
        <li key={segment.segment_id} className="text-[13.5px] leading-snug">
          <span className="font-medium">{segment.speaker}</span>
          <span className="text-ink-2"> {segment.text}</span>
        </li>
      ))}
    </ol>
  );
}

function Setup({
  cases,
  onStart,
}: {
  cases: CaseSummary[];
  onStart: (meetingId: string, live: boolean) => void;
}) {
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
        ? await api.startLiveMeeting(caseId)
        : await api.startMeeting(caseId, seconds);

      onStart(started.meeting_id, live);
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
          ? "Kangaroo listens through your microphone, catches actions people propose, checks them against policy and asks the right person to approve."
          : "Kangaroo reads a recorded transcript line by line, then does the same: catch actions, check policy, ask for approval."}
      </p>
      <div className="mt-4 flex gap-1.5">
        {[true, false].map((option) => (
          <button
            key={String(option)}
            type="button"
            onClick={() => setLive(option)}
            className={`rounded-full border px-3 py-1 text-xs ${
              option === live
                ? "border-ink bg-ink text-cream"
                : "border-line bg-white text-ink-2 hover:border-ink-3"
            }`}
          >
            {option ? "Live (microphone)" : "Replay a recording"}
          </button>
        ))}
      </div>
      <div className="mt-4 space-y-3">
        <label className="block text-xs text-ink-3">
          {live ? "Use the roster and tickets from" : "Meeting to replay"}
          <select
            value={caseId}
            onChange={(event) => setCaseId(event.target.value)}
            className={`${INPUT} mt-1 w-full`}
          >
            <option value="">Choose a meeting…</option>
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
        <button
          type="button"
          onClick={() => void begin()}
          disabled={!caseId || starting}
          className="w-full rounded-lg bg-ink py-2.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          Start meeting
        </button>
        {error && <Notice tone="error">{error}</Notice>}
      </div>
    </div>
  );
}

/** The microphone strip of a live meeting: who is talking, and the line being heard. */
function LiveBar({
  meetingId,
  ended,
  paused,
}: {
  meetingId: string;
  ended: boolean;
  paused: boolean;
}) {
  const [speaker, setSpeaker] = useState(readReviewer);
  const [error, setError] = useState("");
  const name = speaker.trim();

  const mic = useMic((text) => {
    api.sendSegment(meetingId, name, text).catch((reason: Error) => setError(reason.message));
  }, paused || ended);

  return (
    <div className="border-b border-line bg-white px-6 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <input
          value={speaker}
          onChange={(event) => setSpeaker(event.target.value)}
          onBlur={() => rememberReviewer(name)}
          placeholder="Who is speaking?"
          className={`${INPUT} w-48`}
        />
        {mic.listening ? (
          <button
            type="button"
            onClick={mic.stop}
            className="rounded-lg border border-line bg-white px-3 py-1.5 text-sm text-ink-2 hover:border-ink-3"
          >
            Mute
          </button>
        ) : (
          <button
            type="button"
            onClick={mic.start}
            disabled={!mic.supported || !name || ended}
            className="rounded-lg bg-ink px-3 py-1.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
          >
            Start listening
          </button>
        )}
        <button
          type="button"
          onClick={() => {
            mic.stop();
            api.endMeeting(meetingId).catch((reason: Error) => setError(reason.message));
          }}
          disabled={ended}
          className="rounded-lg border border-line bg-white px-3 py-1.5 text-sm text-ink-2 hover:border-bad/40 hover:text-bad disabled:opacity-40"
        >
          End meeting
        </button>
        <p className="min-w-0 flex-1 truncate text-xs text-ink-3">
          {paused && mic.listening
            ? "Paused during the approval call."
            : mic.listening
              ? mic.interim || "Listening…"
              : ""}
        </p>
      </div>
      <p className="mt-1.5 text-[11px] text-ink-3">
        Lines are credited to the name above. Change it when someone else starts talking.
      </p>
      {!mic.supported && (
        <div className="mt-2">
          <Notice tone="error">
            This browser has no speech recognition. Use Chrome, Edge or Safari.
          </Notice>
        </div>
      )}
      {(mic.error || error) && (
        <div className="mt-2">
          <Notice tone="error">{mic.error || error}</Notice>
        </div>
      )}
    </div>
  );
}

export function MeetingScreen({
  cases,
  rules,
  onDecided,
}: {
  cases: CaseSummary[];
  rules: Rule[];
  onDecided: () => void;
}) {
  const [meeting, setMeeting] = useState<{ id: string; live: boolean } | null>(null);
  const [inCall, setInCall] = useState(false);
  const meetingId = meeting?.id ?? null;
  const stream = useMeetingStream(meetingId);
  const failure = stream.events.find((event) => event.kind === "failed");
  const items = itemsOf(stream.events);

  const leave = () => {
    if (meeting?.live && !stream.ended) {
      // A live meeting waits for its last line; leaving ends it so the server stops too.
      api.endMeeting(meeting.id).catch(() => undefined);
    }

    setMeeting(null);
  };

  return (
    <CallContext.Provider value={setInCall}>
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
          <Setup cases={cases} onStart={(id, live) => setMeeting({ id, live })} />
        </div>
      ) : (
        <>
          {meeting.live && <LiveBar meetingId={meeting.id} ended={stream.ended} paused={inCall} />}
          <div className="grid min-h-0 flex-1 grid-cols-2 divide-x divide-line">
            <section className="min-h-0 overflow-y-auto p-6">
              <h2 className="mb-3 text-xs font-medium text-ink-3">
                Transcript{stream.ended ? " (ended)" : ""}
              </h2>
              <Transcript segments={segmentsOf(stream.events)} />
            </section>
            <section className="min-h-0 overflow-y-auto bg-cream/50 p-6">
              <h2 className="mb-3 text-xs font-medium text-ink-3">Kangaroo</h2>
              {failure?.kind === "failed" && <Notice tone="error">{failure.data.message}</Notice>}
              {noticesOf(stream.events).map((message) => (
                <div key={message} className="mb-3">
                  <Notice>{message}</Notice>
                </div>
              ))}
              {items.length === 0 && !failure && (
                <p className="text-[13px] text-ink-3">Listening for actions…</p>
              )}
              <ul className="space-y-3">
                {items.map((item) => (
                  <ItemCard key={item.caseId} item={item} rules={rules} onDecided={onDecided} />
                ))}
              </ul>
            </section>
          </div>
        </>
      )}
    </CallContext.Provider>
  );
}
