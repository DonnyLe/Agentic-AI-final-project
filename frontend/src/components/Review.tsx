import { type ReactNode, useState } from "react";

import {
  ApiError,
  api,
  type Evaluation,
  type Json,
  type NewReview,
  type Precedent,
  type Review,
  type Rule,
  type SimulatedAction,
  type TraceRecord,
} from "@/api.ts";
import { Notice } from "@/components/Shell.tsx";
import { VerdictPill } from "@/components/Verdict.tsx";
import { href } from "@/route.ts";

const REVIEWER_KEY = "kangaroo.reviewer";
const TIERS = ["none", "T1", "T2", "T3", "T4"] as const;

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

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mt-5">
      <p className="text-xs font-medium text-ink-3">{title}</p>
      <div className="mt-1.5">{children}</div>
    </div>
  );
}

function Chip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-md border border-line bg-cream px-2 py-0.5 font-mono text-[11px] text-ink-2">
      {children}
    </span>
  );
}

export function RulesList({ ids, rules }: { ids: string[]; rules: ReadonlyMap<string, Rule> }) {
  if (ids.length === 0) {
    return null;
  }

  return (
    <Section title="Rules">
      <ul className="space-y-1 text-[13px] text-ink-2">
        {ids.map((id) => (
          <li key={id}>
            <span className="font-mono text-[12px] text-ink">{id}</span> {rules.get(id)?.name ?? ""}
          </li>
        ))}
      </ul>
    </Section>
  );
}

/** What the evidence agent found, with the source of each finding. */
export function EvidenceList({ findings, refs }: { findings: Finding[]; refs: string[] }) {
  return (
    <Section title="Evidence">
      {findings.length === 0 && (
        <p className="text-[13px] text-ink-3">
          No evidence tools ran; the decision rests on the transcript.
        </p>
      )}
      <ul className="space-y-2.5">
        {findings.map((finding) => (
          <li
            key={`${finding.task}-${finding.summary}`}
            className="rounded-lg bg-cream-2/60 px-3 py-2 text-[12.5px]"
          >
            <p className="font-mono text-[11px] text-ink-3">
              {finding.task} · {finding.status}
            </p>
            <p className="mt-0.5 text-ink-2">{finding.summary}</p>
            {finding.excerpts.map((quote) => (
              <p key={quote} className="mt-1 border-l-2 border-line pl-2 text-[12px] text-ink-3">
                {quote}
              </p>
            ))}
            {finding.sources.length > 0 && (
              <p className="mt-1.5 flex flex-wrap gap-1">
                <span className="text-[11px] text-ink-3">Source:</span>
                {finding.sources.map((source) => (
                  <Chip key={source}>{source}</Chip>
                ))}
              </p>
            )}
          </li>
        ))}
      </ul>
      {refs.length > 0 && (
        <p className="mt-2.5 flex flex-wrap gap-1.5">
          <span className="text-[11px] text-ink-3">Cited:</span>
          {refs.map((ref) => (
            <Chip key={ref}>{ref}</Chip>
          ))}
        </p>
      )}
    </Section>
  );
}

const SOURCE_TEXT = new Map([
  ["seed", "Team-reviewed"],
  ["agent", "Agent decision, not reviewed"],
  ["approved", "Approved by a reviewer"],
  ["corrected", "Corrected by a reviewer"],
]);

/** The past decisions the adjudicator was given for this case. */
export function PastDecisions({ precedents }: { precedents: Precedent[] }) {
  return (
    <Section title="Past decisions used">
      {precedents.length === 0 && (
        <p className="text-[13px] text-ink-3">No similar past decisions were found.</p>
      )}
      <ul className="space-y-2.5">
        {precedents.map((precedent) => (
          <li
            key={`${precedent.case_id}-${precedent.reason}`}
            className="rounded-lg border border-line px-3 py-2 text-[12.5px]"
          >
            <div className="flex items-center justify-between gap-2">
              <a
                href={href({ screen: "case", caseId: precedent.case_id })}
                className="font-mono text-[12px] underline decoration-line underline-offset-2"
              >
                {precedent.case_id}
              </a>
              <VerdictPill label={precedent.outcome} />
            </div>
            <p className="mt-1 text-[11px] text-ink-3">
              {SOURCE_TEXT.get(precedent.source) ?? precedent.source}
              {precedent.similarity !== null && ` · similarity ${precedent.similarity.toFixed(2)}`}
            </p>
            <p className="mt-1 text-ink-2">{precedent.reason}</p>
          </li>
        ))}
      </ul>
    </Section>
  );
}

export function ProposedActionCard({ evaluation }: { evaluation: Evaluation }) {
  const action = evaluation.proposed_action;

  if (!action) {
    return null;
  }

  return (
    <Section title="Proposed action">
      <p className="text-[16px] leading-snug font-medium tracking-[-0.01em]">{action.summary}</p>
      {action.draft && (
        <div className="mt-2.5 rounded-lg border border-line bg-white px-3 py-2">
          <p className="font-mono text-[11px] text-ink-3">{action.operation}</p>
          <p className="mt-0.5 text-[13px] font-medium">{action.draft.title}</p>
          <p className="mt-1 text-[12.5px] whitespace-pre-wrap text-ink-2">{action.draft.body}</p>
        </div>
      )}
      <p className="mt-2 text-xs text-ink-3">
        {action.requires_approval
          ? `Needs approval from ${action.approver || "a reviewer"}.`
          : "Runs without approval (internal record only)."}
        {evaluation.proposers.length > 0 && ` Proposed by ${evaluation.proposers.join(", ")}.`}
      </p>
    </Section>
  );
}

/** Past reviews and the writes they caused. */
export function ReviewHistory({
  reviews,
  actions,
}: {
  reviews: Review[];
  actions: SimulatedAction[];
}) {
  if (reviews.length === 0 && actions.length === 0) {
    return null;
  }

  return (
    <div className="mb-3 space-y-2 text-xs text-ink-2">
      {reviews.map((review) => (
        <p key={review.id}>
          <span
            className={
              review.decision === "approve" ? "font-medium text-ok" : "font-medium text-bad"
            }
          >
            {review.decision === "approve" ? "Approved" : "Rejected"}
          </span>{" "}
          by {review.reviewer}
          {review.outcome && <> · outcome {review.outcome}</>}
          {review.note && <span className="text-ink-3"> · {review.note}</span>}
        </p>
      ))}
      {actions.map((action) => (
        <p key={action.id} className="rounded-md bg-ok-bg px-2 py-1 text-ok">
          Ran {action.operation}: {action.title} (authorized by {action.authorized_by})
        </p>
      ))}
    </div>
  );
}

export function readReviewer(): string {
  try {
    return window.localStorage.getItem(REVIEWER_KEY) ?? "";
  } catch {
    return "";
  }
}

export function rememberReviewer(name: string) {
  try {
    window.localStorage.setItem(REVIEWER_KEY, name);
  } catch {
    // Storage blocked; the name just won't be remembered.
  }
}

const INPUT =
  "w-full min-w-0 rounded-lg border border-line bg-white px-2.5 py-1.5 text-[13px] outline-none focus:border-ink-3";

interface ReviewFormProps {
  evaluation: Evaluation;
  rules: Rule[];
  onSaved: () => void;
  /** Where the decision goes; the review queue's endpoint unless given. */
  submit?: (review: NewReview) => Promise<Review>;
}

/** Approve the proposal, or choose the correct outcome with a reason. */
export function ReviewForm({ evaluation, rules, onSaved, submit }: ReviewFormProps) {
  const [reviewer, setReviewer] = useState(readReviewer);
  const [note, setNote] = useState("");
  const [tier, setTier] = useState<(typeof TIERS)[number]>("none");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  const held = evaluation.verdict === "needs_review";
  const tierRules = rules.filter((rule) => rule.tier === tier);
  const outcome = tier === "none" ? "none" : [tier, ...[...chosen].sort()].join(" ");
  const outcomeReady = tier === "none" || chosen.size > 0;
  const name = reviewer.trim();

  const send = async (decision: Review["decision"]) => {
    setSaving(true);
    setError("");
    rememberReviewer(name);

    const review: NewReview = { decision, reviewer: name, note: note.trim() };

    if (decision === "reject") {
      review.outcome = outcome;
    }

    try {
      await (submit ? submit(review) : api.review(evaluation.id, review));
      setNote("");
      onSaved();
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't save the review.");
    } finally {
      setSaving(false);
    }
  };

  const toggle = (id: string) => {
    const next = new Set(chosen);

    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
    }

    setChosen(next);
  };

  return (
    <form className="space-y-2.5" onSubmit={(event) => event.preventDefault()}>
      <input
        value={reviewer}
        onChange={(event) => setReviewer(event.target.value)}
        placeholder="Your name"
        className={INPUT}
      />
      <textarea
        value={note}
        onChange={(event) => setNote(event.target.value)}
        placeholder={held ? "Reason for the outcome (required)" : "Note or reason"}
        rows={2}
        className={INPUT}
      />
      {!held && (
        <button
          type="button"
          onClick={() => send("approve")}
          disabled={saving || !name}
          className="w-full rounded-lg bg-ink py-2.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          Approve and run
        </button>
      )}
      <div className="rounded-lg border border-line bg-white p-3">
        <p className="text-xs font-medium text-ink-2">
          {held ? "Choose the outcome" : "Or reject and choose another outcome"}
        </p>
        <div className="mt-2 flex flex-wrap gap-1.5">
          {TIERS.map((option) => (
            <button
              key={option}
              type="button"
              onClick={() => {
                setTier(option);
                setChosen(new Set());
              }}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                option === tier
                  ? "border-ink bg-ink text-cream"
                  : "border-line bg-white text-ink-2 hover:border-ink-3"
              }`}
            >
              {option === "none" ? "No violation" : option}
            </button>
          ))}
        </div>
        {tierRules.length > 0 && (
          <div className="mt-2 space-y-1">
            {tierRules.map((rule) => (
              <label key={rule.id} className="flex items-center gap-2 text-[12.5px] text-ink-2">
                <input
                  type="checkbox"
                  checked={chosen.has(rule.id)}
                  onChange={() => toggle(rule.id)}
                />
                <span className="font-mono text-[11.5px]">{rule.id}</span> {rule.name}
              </label>
            ))}
          </div>
        )}
        <button
          type="button"
          onClick={() => send("reject")}
          disabled={saving || !name || !note.trim() || !outcomeReady}
          className="mt-3 w-full rounded-lg border border-line bg-white py-2 text-sm font-medium text-ink-2 hover:border-bad/40 hover:text-bad disabled:opacity-40"
        >
          {held ? `Save outcome: ${outcome}` : `Reject and save outcome: ${outcome}`}
        </button>
        <p className="mt-1.5 text-[11px] text-ink-3">
          The proposed action doesn't run. Your outcome and reason are saved for similar cases.
        </p>
      </div>
      {error && <Notice tone="error">{error}</Notice>}
    </form>
  );
}
