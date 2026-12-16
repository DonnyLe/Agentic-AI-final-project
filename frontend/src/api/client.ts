import type {
  Approvers,
  BoardTicket,
  CaseSummary,
  Evaluation,
  GoogleStatus,
  FixJob,
  NewReview,
  Participant,
  PolicyView,
  RepoSettings,
  Review,
  RunDetail,
  Segment,
  StoredCase,
  VoiceSession,
} from "@/api/types.ts";
import { readStored, writeStored } from "@/lib/storage.ts";

const TOKEN_KEY = "kangaroo.accessToken";

/** Whose precedent memory runs use; blank means the server's default user. */
const USER_KEY = "kangaroo.userId";

export function readToken(): string {
  return readStored(TOKEN_KEY);
}

export function saveToken(token: string) {
  writeStored(TOKEN_KEY, token);
}

export function readUserId(): string {
  return readStored(USER_KEY);
}

export function saveUserId(userId: string) {
  writeStored(USER_KEY, userId);
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** The server's `detail`, or the status text when the body isn't JSON. */
async function errorDetail(response: Response): Promise<string> {
  try {
    const body: { detail?: string } = await response.json();

    return body.detail ?? response.statusText;
  } catch {
    return response.statusText;
  }
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  const token = readToken();

  if (token) {
    headers.set("x-access-token", token);
  }

  const userId = readUserId();

  if (userId) {
    headers.set("x-user-id", userId);
  }

  if (init.body) {
    headers.set("content-type", "application/json");
  }

  const response = await fetch(path, { ...init, headers });

  if (!response.ok) {
    throw new ApiError(response.status, await errorDetail(response));
  }

  const data: T = await response.json();

  return data;
}

const meetings = {
  startReplay: (caseId: string, delaySeconds: number) =>
    request<{ meeting_id: string }>("/api/meetings", {
      method: "POST",
      body: JSON.stringify({ case_id: caseId, delay_seconds: delaySeconds }),
    }),
  /** With no case, the meeting starts from a blank ticket board. Times like "tomorrow at 2"
   * are read in this browser's time zone. */
  startLive: (evidenceCaseId: string | null) =>
    request<{ meeting_id: string }>("/api/meetings/live", {
      method: "POST",
      body: JSON.stringify({
        evidence_case_id: evidenceCaseId,
        timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      }),
    }),
  setParticipants: (meetingId: string, participants: Participant[]) =>
    request<{ ok: boolean }>(`/api/meetings/${meetingId}/participants`, {
      method: "PUT",
      body: JSON.stringify(participants),
    }),
  approvers: (meetingId: string, evaluationId: string) =>
    request<Approvers>(`/api/meetings/${meetingId}/runs/${evaluationId}/approvers`),
  /** The meeting room's decision: refused unless the reviewer may decide this run. */
  decide: (meetingId: string, evaluationId: string, review: NewReview) =>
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
  end: (meetingId: string) =>
    request<{ ok: boolean }>(`/api/meetings/${meetingId}/end`, { method: "POST" }),
};

const google = {
  status: () => request<GoogleStatus>("/api/google/status"),
  /** A page navigation, not a fetch: Google's consent screen takes over the tab. */
  connectUrl: () => {
    const token = readToken();

    return `/api/google/connect${token ? `?access_token=${encodeURIComponent(token)}` : ""}`;
  },
  disconnect: () => request<GoogleStatus>("/api/google/disconnect", { method: "POST" }),
};

const settings = {
  repo: () => request<RepoSettings>("/api/settings/repo"),
  /** `repo` is owner/name or a github.com URL; a blank branch means the repo's default. */
  saveRepo: (repo: string, baseBranch: string) =>
    request<RepoSettings>("/api/settings/repo", {
      method: "PUT",
      body: JSON.stringify({ repo, base_branch: baseBranch }),
    }),
  clearRepo: () => request<RepoSettings>("/api/settings/repo", { method: "DELETE" }),
  /** The repositories Kangaroo's GitHub App is installed on. */
  repoChoices: () => request<string[]>("/api/settings/repo/choices"),
};

const fixes = {
  /** The ticket's latest fix job, or null if the agent never started on it. */
  get: (actionId: number) => request<FixJob | null>(`/api/tickets/${actionId}/fix`),
  /** Run the agent now, even on a ticket the clarity check held back. */
  start: (actionId: number) => request<FixJob>(`/api/tickets/${actionId}/fix`, { method: "POST" }),
};

export const api = {
  google,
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
  meetings,
  settings,
  fixes,
  /** Only those of `approvers` the policy lets decide end up in the session. */
  voiceSession: (evaluationId: string, approvers: string[]) =>
    request<VoiceSession>("/api/voice/session", {
      method: "POST",
      body: JSON.stringify({ evaluation_id: evaluationId, approvers }),
    }),
};
