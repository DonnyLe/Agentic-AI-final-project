import type { MeetingEvent, Segment } from "@/api/types.ts";

export type Stage = "detected" | "checking" | "prompt" | "settled" | "failed";

export interface Item {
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

type RunEvent = Exclude<MeetingEvent, { kind: "segment" | "done" | "failed" | "notice" }>;

function isRunEvent(event: MeetingEvent): event is RunEvent {
  return !(
    event.kind === "segment" ||
    event.kind === "done" ||
    event.kind === "failed" ||
    event.kind === "notice"
  );
}

function applyEvent(previous: Item, event: RunEvent): Item {
  switch (event.kind) {
    case "detected":
      return previous;
    case "checking":
      return { ...previous, stage: "checking", evaluationId: event.data.evaluation_id };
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

/** Why the meeting failed, or null while it hasn't. */
export function failureOf(events: MeetingEvent[]): string | null {
  for (const event of events) {
    if (event.kind === "failed") {
      return event.data.message;
    }
  }

  return null;
}
