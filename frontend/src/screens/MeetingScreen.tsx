import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";

import {
  api,
  ApiError,
  type Approvers,
  type BoardTicket,
  type CaseSummary,
  type MeetingEvent,
  type Participant,
  type Role,
  ROLES,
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
import { usePushToTalk } from "@/components/Mic.tsx";
import { Notice, TopBar } from "@/components/Shell.tsx";
import { type RecordDecision, useVoiceApproval } from "@/components/Voice.tsx";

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

interface MeetingRoom {
  meetingId: string;
  /** Everyone at the laptop: who a spoken prompt may be put to. */
  people: string[];
  /** The run Kangaroo is asking about out loud on its own, if any. */
  autoTarget: string | null;
  /** The auto-asked call ended, or couldn't start. */
  autoDone: () => void;
  /** Who last held their name button during the current approval call, if anyone. */
  answerer: () => string | null;
}

const RoomContext = createContext<MeetingRoom>({
  meetingId: "",
  people: [],
  autoTarget: null,
  autoDone: () => undefined,
  answerer: () => null,
});

function samePerson(a: string, b: string): boolean {
  const key = (name: string) => name.toLowerCase().split(/\s+/).filter(Boolean).join(" ");

  return key(a) === key(b);
}

/** Of `people`, those `approvers` lets decide. */
function eligibleAmong(approvers: Approvers, people: string[]): string[] {
  return people.filter(
    (person) =>
      person.trim() &&
      !approvers.proposers.some((proposer) => samePerson(proposer, person)) &&
      (approvers.names === null || approvers.names.some((name) => samePerson(name, person))),
  );
}

/** Who may decide, in words, for the card. */
function whoMayDecide(approvers: Approvers): string {
  if (approvers.names === null) {
    const proposers = approvers.proposers.join(" and ");

    return proposers ? `Anyone except ${proposers} can decide.` : "Anyone can decide.";
  }

  if (approvers.names.length === 0) {
    return `No one here can decide this. It needs ${approvers.rule}.`;
  }

  return `Can decide: ${approvers.names.join(", ")} (${approvers.rule}).`;
}

function VoiceControls({
  evaluationId,
  approvers,
  onEnded,
}: {
  evaluationId: string;
  approvers: Approvers;
  onEnded: () => void;
}) {
  const [name, setName] = useState(readReviewer);
  const room = useContext(RoomContext);
  const { autoDone, meetingId } = room;
  const auto = room.autoTarget === evaluationId;
  // Who the current call was put to.
  const asked = useRef<string[]>([]);

  // The decider is whoever held their name button while answering; with only one person
  // who may decide, it's them.
  const record: RecordDecision = async (decision, reason) => {
    const pool = eligibleAmong(approvers, asked.current);
    const held = room.answerer();
    const decider = held ?? (pool.length === 1 ? pool[0] : undefined);

    if (!decider) {
      return "Not recorded: nobody held their name button. Ask whoever is deciding to hold their name button and answer again.";
    }

    try {
      await api.meetingDecision(meetingId, evaluationId, {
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
  const setInCall = useContext(CallContext);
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
    asked.current = room.people;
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
    asked.current = [name.trim()];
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
  const { meetingId } = useContext(RoomContext);

  const approvers = useApi(`approvers:${meetingId}:${item.evaluationId}`, () =>
    api.approvers(meetingId, item.evaluationId),
  );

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
      {approvers.data && (
        <p className="mt-3 text-[13px] font-medium text-ink-2">{whoMayDecide(approvers.data)}</p>
      )}
      {item.voiceOk && approvers.data && approvers.data.names?.length !== 0 && (
        <VoiceControls
          evaluationId={item.evaluationId}
          approvers={approvers.data}
          onEnded={refresh}
        />
      )}
      <div className="mt-4">
        <ReviewForm
          evaluation={evaluation}
          rules={rules}
          onSaved={refresh}
          submit={(review) => api.meetingDecision(meetingId, item.evaluationId, review)}
        />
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
  onStart: (meetingId: string, live: boolean, blank: boolean) => void;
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
        ? await api.startLiveMeeting(caseId || null)
        : await api.startMeeting(caseId, seconds);

      onStart(started.meeting_id, live, live && !caseId);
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

const PEOPLE_KEY = "kangaroo.people";

function isRole(value: string): value is Role {
  return ROLES.some((role) => role === value);
}

/** Saved one person per line, as name|role|owns. */
function readPeople(): Participant[] {
  const saved = (localStorage.getItem(PEOPLE_KEY) ?? "").split("\n").flatMap((line) => {
    const [name = "", role = "", owns = ""] = line.split("|");

    return name && isRole(role) ? [{ name, role, owns }] : [];
  });

  const me = readReviewer();

  return saved.length > 0 ? saved : me ? [{ name: me, role: "engineer", owns: "" }] : [];
}

function writePeople(people: Participant[]) {
  localStorage.setItem(
    PEOPLE_KEY,
    people.map((person) => `${person.name}|${person.role}|${person.owns}`).join("\n"),
  );
}

const AUTO_KEY = "kangaroo.autoAsk";

/** How long nobody holds a talk button before Kangaroo asks out loud. */
const PAUSE_MS = 3000;

function describe(person: Participant): string {
  return person.owns ? `${person.role}, owns ${person.owns}` : person.role;
}

const BUTTON = "rounded-lg border px-3 py-1.5 text-sm select-none touch-none disabled:opacity-40";

/** The talk strip of a live meeting: one push-to-talk button per person at the laptop. */
function LiveBar({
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
}: {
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
}) {
  const [adding, setAdding] = useState("");
  const [role, setRole] = useState<Role>("engineer");
  const [owns, setOwns] = useState("");
  const [error, setError] = useState("");

  const ptt = usePushToTalk((speaker, text) => {
    api.sendSegment(meetingId, speaker, text).catch((reason: Error) => setError(reason.message));
  });

  const { press, release } = ptt;
  const locked = ended || paused;
  const lockedRef = useRef(locked);
  lockedRef.current = locked;
  const callRef = useRef(paused && !ended);
  callRef.current = paused && !ended;

  // During an approval call the buttons don't transcribe (the call has the mic); holding one
  // says who is answering.
  const hold = useCallback(
    (person: string) => (callRef.current ? onAnswer(person) : press(person)),
    [onAnswer, press],
  );

  const letGo = useCallback(
    () => (callRef.current ? onAnswer(null) : release()),
    [onAnswer, release],
  );

  const save = onPeople;

  useEffect(() => onBusy(ptt.busy), [ptt.busy, onBusy]);

  const add = () => {
    const name = adding.trim().replaceAll("|", " ");

    if (name && !people.some((person) => person.name === name)) {
      save([...people, { name, role, owns: owns.trim().replaceAll("|", " ") }]);
    }

    setAdding("");
    setOwns("");
  };

  // The server builds the meeting's roster from these roles.
  useEffect(() => {
    if (!ended) {
      api.setParticipants(meetingId, people).catch((reason: Error) => setError(reason.message));
    }
  }, [meetingId, people, ended]);

  // An approval call or the end of the meeting takes the floor from whoever is talking.
  useEffect(() => {
    if (locked) {
      release();
    }
  }, [locked, release]);

  // Hold 1-9 to talk as the person with that number.
  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      const person = people[Number(event.key) - 1]?.name;
      const typing = event.target instanceof HTMLInputElement;

      if (person && !event.repeat && !typing && (!lockedRef.current || callRef.current)) {
        hold(person);
      }
    };

    const up = (event: KeyboardEvent) => {
      if (people[Number(event.key) - 1]) {
        letGo();
      }
    };

    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);

    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [people, hold, letGo]);

  const status = paused
    ? answering
      ? `${answering} is answering Kangaroo.`
      : "On the approval call: whoever answers, hold your name button while you talk."
    : ptt.talking
      ? `${ptt.talking}: ${ptt.interim || "…"}`
      : ptt.busy
        ? "Finishing the last line…"
        : "Hold your name (or its number key) while you talk.";

  return (
    <div className="border-b border-line bg-white px-6 py-3">
      <div className="flex flex-wrap items-center gap-2">
        {people.map(({ name: person, ...details }, index) => {
          const holding = paused ? answering === person : ptt.talking === person;

          return (
            <span
              key={person}
              className="group relative"
              title={describe({ name: person, ...details })}
            >
              <button
                type="button"
                disabled={ended || (!paused && (!ptt.supported || (ptt.busy && !holding)))}
                onPointerDown={(event) => {
                  event.currentTarget.setPointerCapture(event.pointerId);
                  hold(person);
                }}
                onPointerUp={letGo}
                onPointerCancel={letGo}
                className={`${BUTTON} ${
                  holding
                    ? "border-bad bg-bad text-white"
                    : "border-line bg-white text-ink hover:border-ink-3"
                }`}
              >
                <span className="mr-1.5 text-[11px] text-ink-3 group-has-[button.bg-bad]:text-white/70">
                  {index + 1}
                </span>
                {holding ? `${person} · ${paused ? "answering" : "talking"}` : person}
                <span className={`ml-1.5 text-[11px] ${holding ? "text-white/70" : "text-ink-3"}`}>
                  {details.owns ? `${details.role} · ${details.owns}` : details.role}
                </span>
              </button>
              {!ptt.busy && (
                <button
                  type="button"
                  aria-label={`Remove ${person}`}
                  onClick={() => save(people.filter((other) => other.name !== person))}
                  className="absolute -top-1.5 -right-1.5 hidden size-4 rounded-full bg-ink-3 text-[10px] leading-4 text-white group-hover:block"
                >
                  ×
                </button>
              )}
            </span>
          );
        })}
        <form
          onSubmit={(event) => {
            event.preventDefault();
            add();
          }}
          className="flex gap-1"
        >
          <input
            value={adding}
            onChange={(event) => setAdding(event.target.value)}
            placeholder="Add a person"
            className={`${INPUT} w-32`}
          />
          <select
            value={role}
            onChange={(event) => {
              const next = event.target.value;

              if (isRole(next)) {
                setRole(next);
              }
            }}
            className={INPUT}
          >
            {ROLES.map((option) => (
              <option key={option} value={option}>
                {option}
              </option>
            ))}
          </select>
          <input
            value={owns}
            onChange={(event) => setOwns(event.target.value)}
            placeholder="Owns (optional)"
            className={`${INPUT} w-32`}
          />
          <button
            type="submit"
            disabled={!adding.trim()}
            className={`${BUTTON} border-line bg-white text-ink-2 hover:border-ink-3`}
          >
            Add
          </button>
        </form>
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
            api.endMeeting(meetingId).catch((reason: Error) => setError(reason.message));
          }}
          disabled={ended}
          className={`${BUTTON} border-line bg-white text-ink-2 hover:border-bad/40 hover:text-bad`}
        >
          End meeting
        </button>
      </div>
      <p className="mt-1.5 truncate text-xs text-ink-3">{status}</p>
      {!ptt.supported && (
        <div className="mt-2">
          <Notice tone="error">
            This browser has no speech recognition. Use Chrome, Edge or Safari.
          </Notice>
        </div>
      )}
      {(ptt.error || error) && (
        <div className="mt-2">
          <Notice tone="error">{ptt.error || error}</Notice>
        </div>
      )}
    </div>
  );
}

/** The tickets filed so far in a blank-board meeting. */
function Board({ tickets }: { tickets: BoardTicket[] }) {
  return (
    <div className="mb-4 rounded-xl border border-line bg-white px-4 py-3">
      <h3 className="text-xs font-medium text-ink-3">Team board</h3>
      {tickets.length === 0 ? (
        <p className="mt-1 text-[13px] text-ink-3">No tickets yet. Propose one out loud.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {tickets.map((ticket) => (
            <li key={ticket.id} className="text-[13px] leading-snug">
              <span className="font-mono text-xs text-ink-3">{ticket.id}</span>{" "}
              <span className="font-medium">{ticket.title}</span>
              <span className="text-ink-3"> · approved by {ticket.filed_by_approval_of}</span>
            </li>
          ))}
        </ul>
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
  const [meeting, setMeeting] = useState<{ id: string; live: boolean; blank: boolean } | null>(
    null,
  );

  const [inCall, setInCall] = useState(false);
  const [people, setPeople] = useState(readPeople);
  const [autoAsk, setAutoAsk] = useState(() => localStorage.getItem(AUTO_KEY) !== "off");
  const [autoTarget, setAutoTarget] = useState<string | null>(null);
  const [answering, setAnswering] = useState<string | null>(null);
  // Who last held their button during this call: they may let go before saying "yes".
  const lastAnswerer = useRef<string | null>(null);
  // When the last talk ended; null while someone is talking.
  const [quietSince, setQuietSince] = useState<number | null>(() => Date.now());
  const asked = useRef(new Set<string>());
  const meetingId = meeting?.id ?? null;
  const stream = useMeetingStream(meetingId);
  const failure = stream.events.find((event) => event.kind === "failed");
  const items = itemsOf(stream.events);

  const board = useApi(meeting?.blank ? `board:${meeting.id}` : null, () =>
    api.board(meeting?.id ?? ""),
  );

  const decided = () => {
    board.reload();
    onDecided();
  };

  const savePeople = (next: Participant[]) => {
    setPeople(next);
    writePeople(next);
  };

  const onAnswer = useCallback((person: string | null) => {
    setAnswering(person);

    if (person) {
      lastAnswerer.current = person;
    }
  }, []);

  // Each call starts with no answerer: an earlier call's must not decide this one.
  useEffect(() => {
    if (inCall) {
      lastAnswerer.current = null;
    } else {
      setAnswering(null);
    }
  }, [inCall]);

  const onBusy = useCallback((busy: boolean) => setQuietSince(busy ? null : Date.now()), []);

  // The next spoken prompt waits for a fresh pause after this call.
  const autoDone = useCallback(() => {
    setAutoTarget(null);
    setQuietSince((since) => (since === null ? null : Date.now()));
  }, []);

  // At a pause in a live meeting, ask out loud about the oldest prompt not asked yet.
  const waiting = items.find(
    (item) => item.stage === "prompt" && item.voiceOk && !asked.current.has(item.evaluationId),
  );

  const ready =
    meeting?.live === true && autoAsk && !inCall && autoTarget === null && quietSince !== null;

  const nextId = ready ? waiting?.evaluationId : undefined;

  useEffect(() => {
    if (nextId === undefined || quietSince === null) {
      return;
    }

    const timer = setTimeout(
      () => {
        asked.current.add(nextId);
        setAutoTarget(nextId);
      },
      Math.max(0, quietSince + PAUSE_MS - Date.now()),
    );

    return () => clearTimeout(timer);
  }, [nextId, quietSince]);

  // A target whose card can't call (already decided, no one eligible) mustn't hold the floor.
  useEffect(() => {
    if (autoTarget === null || inCall) {
      return;
    }

    const timer = setTimeout(autoDone, 10_000);

    return () => clearTimeout(timer);
  }, [autoTarget, inCall, autoDone]);

  const leave = () => {
    if (meeting?.live && !stream.ended) {
      // A live meeting waits for its last line; leaving ends it so the server stops too.
      api.endMeeting(meeting.id).catch(() => undefined);
    }

    setMeeting(null);
  };

  return (
    <CallContext.Provider value={setInCall}>
      <RoomContext.Provider
        value={{
          meetingId: meeting?.id ?? "",
          people: people.map((person) => person.name),
          autoTarget,
          autoDone,
          answerer: () => lastAnswerer.current,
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
            <Setup cases={cases} onStart={(id, live, blank) => setMeeting({ id, live, blank })} />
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
                onBusy={onBusy}
                autoAsk={autoAsk}
                answering={answering}
                onAnswer={onAnswer}
                onAutoAsk={(on) => {
                  setAutoAsk(on);
                  localStorage.setItem(AUTO_KEY, on ? "on" : "off");
                }}
              />
            )}
            <div className="grid min-h-0 flex-1 grid-cols-2 divide-x divide-line">
              <section className="min-h-0 overflow-y-auto p-6">
                <h2 className="mb-3 text-xs font-medium text-ink-3">
                  Transcript{stream.ended ? " (ended)" : ""}
                </h2>
                <Transcript segments={segmentsOf(stream.events)} />
              </section>
              <section className="min-h-0 overflow-y-auto bg-cream/50 p-6">
                <h2 className="mb-3 text-xs font-medium text-ink-3">Kangaroo</h2>
                {meeting.blank && <Board tickets={board.data ?? []} />}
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
                    <ItemCard key={item.caseId} item={item} rules={rules} onDecided={decided} />
                  ))}
                </ul>
              </section>
            </div>
          </>
        )}
      </RoomContext.Provider>
    </CallContext.Provider>
  );
}
