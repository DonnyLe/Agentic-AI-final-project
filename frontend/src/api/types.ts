// Types mirror app/src/kangaroo/db/records.py.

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

export interface CaseContent {
  meeting_id: string;
  meeting_type: string;
  meeting_date: string | null;
  meeting_weekday: string | null;
  meeting_timezone: string | null;
  segments: Segment[];
  candidate_action: string;
  evidence: { [key: string]: Json };
}

export interface GoldenLabel {
  case_id: string;
  final: string;
  notes: string;
  action_tier: string;
}

export interface StoredCase {
  case: { id: string; content: CaseContent };
  source: "corpus" | "custom";
  golden: GoldenLabel | null;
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
  /** The real record it made (a Google Calendar event); "" when simulated. */
  external_id: string;
  external_url: string;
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

/** One row of the policy's tier table. */
export interface TierInfo {
  id: string;
  name: string;
  evidence: string;
  default_action: string;
  approval: string;
}

export interface PolicyView {
  version: string;
  rules: Rule[];
  tiers: TierInfo[];
  markdown: string;
  /** Model ID per agent role the server is running with now. */
  models: { [role: string]: string };
}

export const ROLES = ["engineer", "designer", "product manager", "other"] as const;

export type Role = (typeof ROLES)[number];

/** Someone at the meeting laptop. `owns` is the component they own, if any. */
export interface Participant {
  name: string;
  role: Role;
  owns: string;
  /** Where calendar holds invite them, and whose busy/free is checked; "" if unknown. */
  email: string;
}

/** Mirrors GoogleStatus in app/src/kangaroo/api/routes/google.py. */
export interface GoogleStatus {
  /** False when the server keeps holds simulated (KANGAROO_CALENDAR=simulated). */
  enabled: boolean;
  /** False until the server has its Google client ID, secret and KANGAROO_SECRET_KEY. */
  configured: boolean;
  /** The settings still blank, e.g. ["GOOGLE_CLIENT_ID"]. */
  missing: string[];
  connected: boolean;
  email: string | null;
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
  /** The filed action behind the ticket; the fixer agent's status is keyed by it. */
  action_id: number;
  title: string;
  description: string;
  status: string;
  filed_by_approval_of: string;
}

interface RunRef {
  case_id: string;
  action: string;
  evaluation_id: string;
}

/** Mirrors MeetingEvent in app/src/kangaroo/live/meetings.py. */
export type MeetingEvent = (
  | { seq: number; kind: "segment"; data: Segment }
  | {
      seq: number;
      kind: "scanning";
      data: { scan: number; first_segment: string; last_segment: string; lines: number };
    }
  | { seq: number; kind: "scanned"; data: { scan: number; found: number; error: string } }
  | { seq: number; kind: "reviewing"; data: { [key: string]: never } }
  | { seq: number; kind: "detected"; data: { case_id: string; action: string } }
  | { seq: number; kind: "checking"; data: RunRef }
  | { seq: number; kind: "started"; data: RunRef }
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
  | { seq: number; kind: "failed"; data: { message: string } }
) & {
  /** ISO time the server emitted it. */
  at: string;
};

export interface VoiceSession {
  signed_url: string;
  dynamic_variables: { [name: string]: string };
}

/** Where the fixer agent is with a ticket. needs_info, skipped, pr_opened and failed are final. */
export type FixStatus =
  | "queued"
  | "triaging"
  | "needs_info"
  | "skipped"
  | "starting_sandbox"
  | "cloning"
  | "investigating"
  | "testing"
  | "opening_pr"
  | "pr_opened"
  | "failed";

/** One attempt by the fixer agent at a filed ticket. */
export interface FixJob {
  id: number;
  action_id: number;
  status: FixStatus;
  /** What the agent is doing now, or why it stopped. */
  message: string;
  repo: string;
  goal: string;
  branch: string | null;
  pr_url: string | null;
  pr_number: number | null;
  test_command: string | null;
  test_exit_code: number | null;
  test_output: string | null;
  created_at: string;
  updated_at: string;
}

/** The repository every ticket fix opens its PR against (shared by all users). */
export interface RepoSettings {
  repo: string | null;
  base_branch: string | null;
  updated_by: string;
  /** Server settings ticket fixes still need, e.g. GITHUB_APP_ID; empty when ready. */
  missing: string[];
  /** Where to install Kangaroo's GitHub App on a repo; null without GITHUB_APP_SLUG. */
  install_url: string | null;
}
