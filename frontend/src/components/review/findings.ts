import type { Json, TraceRecord } from "@/api/types.ts";

export type Finding = {
  task: string;
  status: string;
  summary: string;
  sources: string[];
  excerpts: string[];
};

export function findingsOf(payload: { [key: string]: Json }): Finding[] {
  const raw = payload.findings;

  if (!Array.isArray(raw)) {
    return [];
  }

  // SAFETY: the evidence node writes EvidenceFinding.model_dump() items here (evidence.py).
  return raw as Finding[];
}

/** Every finding from every evidence round in the run's trace. */
export function allFindings(trace: TraceRecord[]): Finding[] {
  return trace.flatMap((record) =>
    record.event.kind === "findings" ? findingsOf(record.event.payload) : [],
  );
}
