// Typed client for the FastAPI backend. Types mirror app/src/kangaroo/db/records.py.
import { useCallback, useEffect, useState } from "react";

export type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

export type EvaluationStatus = "running" | "completed" | "failed";

/** pending runs are the reviewer's queue; not_required runs closed on their own. */
export type ReviewStatus = "not_required" | "pending" | "approved" | "rejected";

export interface CaseSummary {
  id: string;
  source: "corpus" | "custom";
  meeting_type: string;
  meeting_date: string | null;
  candidate_action: string;
  golden_label: string | null;
  last_label: string | null;
}

export interface Segment {
  segment_id: string;
  speaker_id: string;
  speaker: string;
  text: string;
}

export interface StoredCase {
  case: {
    id: string;
    content: {
      meeting_id: string;
      meeting_type: string;
      meeting_date: string | null;
      meeting_weekday: string | null;
      meeting_timezone: string | null;
      segments: Segment[];
      candidate_action: string;
      evidence: { [key: string]: Json };
    };
  };
  source: "corpus" | "custom";
  golden: { case_id: string; final: string; notes: string; action_tier: string } | null;
}

export interface ActionDraft {
  title: string;
  body: string;
}

export interface ProposedAction {
  restrictiveness: number;
  summary: string;
  requires_approval: boolean;
  approver: string;
  operation: string;
  draft: ActionDraft | null;
}

export interface Precedent {
  case_id: string;
  description: string;
  outcome: string;
  rule_ids: string[];
  reason: string;
  source: "seed" | "agent" | "approved" | "corrected";
  similarity: number | null;
}

export interface Evaluation {
  id: string;
  case_id: string;
  status: EvaluationStatus;
  verdict: string | null;
  tier: string | null;
  label: string | null;
  rule_ids: string[];
  rationale: string;
  proposed_action: ProposedAction | null;
  cited_segment_ids: string[];
  evidence_refs: string[];
  flags: string[];
  models: { [role: string]: Json };
  policy_version: string;
  golden_label: string | null;
  golden_match: boolean | null;
  error: string | null;
  review_status: ReviewStatus;
  proposers: string[];
  precedents: Precedent[];
  created_at: string;
  finished_at: string | null;
}

export type TraceKind =
  | "intake"
  | "precedents"
  | "route"
  | "tool_call"
  | "tool_result"
  | "findings"
  | "adjudication"
  | "guard"
  | "decision"
  | "action"
  | "error";

export interface TraceRecord {
  seq: number;
  event: {
    node: string;
    kind: TraceKind;
    message: string;
    payload: { [key: string]: Json };
    at: string;
  };
}

export interface Review {
  id: number;
  evaluation_id: string;
  decision: "approve" | "reject";
  reviewer: string;
  note: string;
  /** On a rejection, the outcome the reviewer chose instead. */
  outcome: string | null;
  created_at: string;
}

/** A write to Kangaroo's simulated team systems. */
export interface SimulatedAction {
  id: number;
  evaluation_id: string;
  operation: string;
  title: string;
  body: string;
  authorized_by: string;
  created_at: string;
}

export interface RunDetail {
  evaluation: Evaluation;
  trace: TraceRecord[];
  reviews: Review[];
  actions: SimulatedAction[];
}

export interface NewReview {
  decision: Review["decision"];
  reviewer: string;
  note: string;
  outcome?: string;
}

export interface Rule {
  id: string;
  tier: string;
  name: string;
  text: string;
}

export interface PolicyView {
  version: string;
  rules: Rule[];
  markdown: string;
}

const TOKEN_KEY = "kangaroo.accessToken";

export function readToken(): string {
  try {
    return window.localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function saveToken(token: string) {
  try {
    window.localStorage.setItem(TOKEN_KEY, token);
  } catch {
    // Private windows can block storage; the token then lasts only for this page.
  }
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

export const ROLES = ["engineer", "designer", "product manager", "other"] as const;

export type Role = (typeof ROLES)[number];

/** Someone at the meeting laptop. `owns` is the component they own, if any. */
export interface Participant {
  name: string;
  role: Role;
  owns: string;
}

/** Who the policy lets decide a run. `names` null: anyone who isn't a proposer. */
export interface Approvers {
  rule: string;
  names: string[] | null;
  proposers: string[];
}

/** A ticket filed during a blank-board meeting. */
export interface BoardTicket {
  id: string;
  title: string;
  description: string;
  status: string;
  filed_by_approval_of: string;
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = readToken();

  if (token) {
    headers.set("x-access-token", token);
  }

  if (init.body) {
    headers.set("content-type", "application/json");
  }

  const response = await fetch(path, { ...init, headers });

  if (!response.ok) {
    let detail = response.statusText;

    try {
      const body: { detail?: string } = await response.json();
      detail = body.detail ?? detail;
    } catch {
      // Non-JSON error body; keep the status text.
    }

    throw new ApiError(response.status, detail);
  }

  const data: T = await response.json();

  return data;
}

interface RunRef {
  case_id: string;
  action: string;
  evaluation_id: string;
}

/** Mirrors MeetingEvent in app/src/kangaroo/live/meetings.py. */
export type MeetingEvent =
  | { seq: number; kind: "segment"; data: Segment }
  | { seq: number; kind: "detected"; data: { case_id: string; action: string } }
  | { seq: number; kind: "checking"; data: RunRef }
  | {
      seq: number;
      kind: "prompt";
      data: RunRef & {
        label: string | null;
        summary: string;
        proposers: string[];
        voice_ok: boolean;
      };
    }
  | { seq: number; kind: "settled"; data: RunRef & { label: string | null } }
  | { seq: number; kind: "run_failed"; data: RunRef & { message: string } }
  | { seq: number; kind: "notice"; data: { message: string } }
  | { seq: number; kind: "done"; data: { [key: string]: never } }
  | { seq: number; kind: "failed"; data: { message: string } };

export interface VoiceSession {
  signed_url: string;
  dynamic_variables: { [name: string]: string };
}

export const api = {
  cases: () => request<CaseSummary[]>("/api/cases"),
  getCase: (id: string) => request<StoredCase>(`/api/cases/${encodeURIComponent(id)}`),
  evaluations: (caseId?: string) =>
    request<Evaluation[]>(
      caseId ? `/api/evaluations?case_id=${encodeURIComponent(caseId)}` : "/api/evaluations",
    ),
  run: (id: string) => request<RunDetail>(`/api/runs/${id}`),
  startRun: (caseId: string) =>
    request<{ evaluation_id: string }>("/api/runs", {
      method: "POST",
      body: JSON.stringify({ case_id: caseId }),
    }),
  review: (evaluationId: string, review: NewReview) =>
    request<Review>(`/api/evaluations/${evaluationId}/reviewer-decision`, {
      method: "POST",
      body: JSON.stringify(review),
    }),
  policy: () => request<PolicyView>("/api/policy"),
  startMeeting: (caseId: string, delaySeconds: number) =>
    request<{ meeting_id: string }>("/api/meetings", {
      method: "POST",
      body: JSON.stringify({ case_id: caseId, delay_seconds: delaySeconds }),
    }),
  /** With no case, the meeting starts from a blank ticket board. */
  startLiveMeeting: (evidenceCaseId: string | null) =>
    request<{ meeting_id: string }>("/api/meetings/live", {
      method: "POST",
      body: JSON.stringify({ evidence_case_id: evidenceCaseId }),
    }),
  setParticipants: (meetingId: string, participants: Participant[]) =>
    request<{ ok: boolean }>(`/api/meetings/${meetingId}/participants`, {
      method: "PUT",
      body: JSON.stringify(participants),
    }),
  approvers: (meetingId: string, evaluationId: string) =>
    request<Approvers>(`/api/meetings/${meetingId}/runs/${evaluationId}/approvers`),
  /** The meeting room's decision: refused unless the reviewer may decide this run. */
  meetingDecision: (meetingId: string, evaluationId: string, review: NewReview) =>
    request<Review>(`/api/meetings/${meetingId}/runs/${evaluationId}/decision`, {
      method: "POST",
      body: JSON.stringify(review),
    }),
  board: (meetingId: string) => request<BoardTicket[]>(`/api/meetings/${meetingId}/board`),
  sendSegment: (meetingId: string, speaker: string, text: string) =>
    request<Segment>(`/api/meetings/${meetingId}/segments`, {
      method: "POST",
      body: JSON.stringify({ speaker, text }),
    }),
  endMeeting: (meetingId: string) =>
    request<{ ok: boolean }>(`/api/meetings/${meetingId}/end`, { method: "POST" }),
  /** Only those of `approvers` the policy lets decide end up in the session. */
  voiceSession: (evaluationId: string, approvers: string[]) =>
    request<VoiceSession>("/api/voice/session", {
      method: "POST",
      body: JSON.stringify({ evaluation_id: evaluationId, approvers }),
    }),
};

export interface Loaded<T> {
  data: T | null;
  error: ApiError | null;
  reload: () => void;
}

/** Fetch once per `key` change. `reload` refetches without clearing the old data. */
export function useApi<T>(key: string | null, load: () => Promise<T>): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (key === null) {
      return;
    }

    let cancelled = false;

    load().then(
      (value) => {
        if (!cancelled) {
          setData(value);
          setError(null);
        }
      },
      (reason: Error) => {
        if (!cancelled) {
          setError(reason instanceof ApiError ? reason : new ApiError(0, reason.message));
        }
      },
    );

    return () => {
      cancelled = true;
    };
    // `load` is a fresh closure every render; `key` is what identifies the request.
  }, [key, version]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  return { data, error, reload };
}

export interface RunStream {
  trace: TraceRecord[];
  /** The finished evaluation, once the server sends `done`. */
  finished: Evaluation | null;
}

/** Live trace for a run over SSE. Completed runs replay their stored trace, then finish. */
export function useRunStream(evaluationId: string | null): RunStream {
  const [trace, setTrace] = useState<TraceRecord[]>([]);
  const [finished, setFinished] = useState<Evaluation | null>(null);

  useEffect(() => {
    setTrace([]);
    setFinished(null);

    if (!evaluationId) {
      return;
    }

    const token = readToken();
    const query = token ? `?access_token=${encodeURIComponent(token)}` : "";
    const source = new EventSource(`/api/runs/${evaluationId}/events${query}`);

    source.addEventListener("trace", (message) => {
      const record: TraceRecord = JSON.parse(message.data);

      // The browser reconnects with Last-Event-ID, but guard against repeats anyway.
      setTrace((current) =>
        current.some((r) => r.seq === record.seq) ? current : [...current, record],
      );
    });

    source.addEventListener("done", (message) => {
      const evaluation: Evaluation = JSON.parse(message.data);
      setFinished(evaluation);
      source.close();
    });

    return () => source.close();
  }, [evaluationId]);

  return { trace, finished };
}

export interface MeetingStream {
  events: MeetingEvent[];
  /** True once the server has sent `done` or `failed`. */
  ended: boolean;
}

const MEETING_EVENTS: MeetingEvent["kind"][] = [
  "segment",
  "detected",
  "checking",
  "prompt",
  "settled",
  "run_failed",
  "notice",
  "done",
  "failed",
];

/** Follows a meeting over SSE. A finished meeting replays its events, then ends. */
export function useMeetingStream(meetingId: string | null): MeetingStream {
  const [events, setEvents] = useState<MeetingEvent[]>([]);
  const [ended, setEnded] = useState(false);

  useEffect(() => {
    setEvents([]);
    setEnded(false);

    if (!meetingId) {
      return;
    }

    const token = readToken();
    const query = token ? `?access_token=${encodeURIComponent(token)}` : "";
    const source = new EventSource(`/api/meetings/${meetingId}/events${query}`);

    for (const kind of MEETING_EVENTS) {
      source.addEventListener(kind, (message) => {
        const event: MeetingEvent = JSON.parse(message.data);

        // The browser reconnects with Last-Event-ID, but guard against repeats anyway.
        setEvents((current) =>
          current.some((e) => e.seq === event.seq) ? current : [...current, event],
        );

        if (kind === "done" || kind === "failed") {
          setEnded(true);
          source.close();
        }
      });
    }

    return () => source.close();
  }, [meetingId]);

  return { events, ended };
}
