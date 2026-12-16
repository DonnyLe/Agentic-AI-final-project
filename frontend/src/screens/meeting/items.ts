import type { MeetingEvent, Segment } from "@/api/types.ts";

/** `checking`: waiting for a free agent slot; `running`: the agents are on it. */
export type Stage = "detected" | "checking" | "running" | "prompt" | "settled" | "failed";

export interface Item {
  caseId: string;
  action: string;
  stage: Stage;
  evaluationId: string;
  label: string;
  summary: string;
  voiceOk: boolean;
  message: string;
  /** When the item reached its current stage (ISO), for the elapsed timer. */
  since: string;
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
  since: "",
};

const MEETING_ONLY = [
  "segment",
  "scanning",
  "scanned",
  "reviewing",
  "done",
  "failed",
  "notice",
] as const;

const MEETING_ONLY_KINDS: ReadonlySet<string> = new Set(MEETING_ONLY);

type RunEvent = Exclude<MeetingEvent, { kind: (typeof MEETING_ONLY)[number] }>;

function isRunEvent(event: MeetingEvent): event is RunEvent {
  return !MEETING_ONLY_KINDS.has(event.kind);
}

function stageOf(previous: Item, event: RunEvent): Item {
  switch (event.kind) {
    case "detected":
      return previous;
    case "checking":
      return { ...previous, stage: "checking", evaluationId: event.data.evaluation_id };
    case "started":
      return { ...previous, stage: "running", evaluationId: event.data.evaluation_id };
    case "prompt":
      return {
        ...previous,
        stage: "prompt",
        evaluationId: event.data.evaluation_id,
        label: event.data.label ?? "",
        summary: event.data.summary,
        voiceOk: event.data.voice_ok,
      };
    case "settled":
      return { ...previous, stage: "settled", label: event.data.label ?? "" };
    case "run_failed":
      return { ...previous, stage: "failed", message: event.data.message };
  }
}

function applyEvent(previous: Item, event: RunEvent): Item {
  const next = stageOf(previous, event);

  return next.stage === previous.stage && previous.since ? next : { ...next, since: event.at };
}

/** What Kangaroo has done so far, one entry per detected action, in order. */
export function itemsOf(events: MeetingEvent[]): Item[] {
  const items = new Map<string, Item>();

  for (const event of events.filter(isRunEvent)) {
    const { case_id: caseId, action } = event.data;
    const previous = items.get(caseId) ?? { ...BLANK, caseId, action };
    items.set(caseId, applyEvent(previous, event));
  }

  return [...items.values()];
}

export function noticesOf(events: MeetingEvent[]): string[] {
  return events.flatMap((event) => (event.kind === "notice" ? [event.data.message] : []));
}

export function segmentsOf(events: MeetingEvent[]): Segment[] {
  return events.flatMap((event) => (event.kind === "segment" ? [event.data] : []));
}

/** True once the transcript has stopped, even if checks are still running. */
export function speechEnded(events: MeetingEvent[]): boolean {
  return events.some(
    (event) => event.kind === "reviewing" || event.kind === "done" || event.kind === "failed",
  );
}

/** Speech is over and the final detector pass hasn't started yet (or isn't needed and the
 * checks are finishing): the room should say so rather than look idle. */
export function reviewingNow(events: MeetingEvent[]): boolean {
  let reviewing = false;

  for (const event of events) {
    if (event.kind === "reviewing") {
      reviewing = true;
    } else if (event.kind === "scanning" || event.kind === "done" || event.kind === "failed") {
      reviewing = false;
    }
  }

  return reviewing;
}

/** Why the meeting failed, or null while it hasn't. */
export function failureOf(events: MeetingEvent[]): string | null {
  for (const event of events) {
    if (event.kind === "failed") {
      return event.data.message;
    }
  }

  return null;
}

/** The detector's latest pass over the transcript: reading now, or how the last one went. */
export type Scan =
  | { state: "none" }
  | { state: "reading"; scan: number; first: string; last: string; lines: number; since: string }
  | {
      state: "read";
      scan: number;
      first: string;
      last: string;
      lines: number;
      found: number;
      error: string;
    };

export function scanOf(events: MeetingEvent[]): Scan {
  let scan: Scan = { state: "none" };

  for (const event of events) {
    if (event.kind === "scanning") {
      const { scan: number, first_segment: first, last_segment: last, lines } = event.data;
      scan = { state: "reading", scan: number, first, last, lines, since: event.at };
    } else if (event.kind === "scanned" && scan.state === "reading") {
      const { found, error } = event.data;
      scan = {
        state: "read",
        scan: event.data.scan,
        first: scan.first,
        last: scan.last,
        lines: scan.lines,
        found,
        error,
      };
    }
  }

  return scan;
}
