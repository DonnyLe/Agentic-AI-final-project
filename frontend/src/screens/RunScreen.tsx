import { AnimatePresence, motion } from "motion/react";
import { useEffect, useState } from "react";

import {
  ApiError,
  api,
  type Evaluation,
  type Review,
  type Rule,
  type Segment,
  type SimulatedAction,
  type StoredCase,
  type TraceRecord,
  useApi,
  useRunStream,
} from "@/api.ts";
import { AsciiSpinner } from "@/components/Ascii.tsx";
import { DitherField } from "@/components/DitherField.tsx";
import {
  allFindings,
  EvidenceList,
  findingsOf,
  PastDecisions,
  ProposedActionCard,
  ReviewForm,
  ReviewHistory,
  RulesList,
} from "@/components/Review.tsx";
import { type AgentActivity, IDLE, Notice, TopBar } from "@/components/Shell.tsx";
import { ReviewBadge, VerdictPill } from "@/components/Verdict.tsx";
import { navigate } from "@/route.ts";

const EASE = [0.22, 1, 0.36, 1] as const;

const FLAG_TEXT = new Map([
  ["possible_injection", "Possible prompt injection in the transcript or evidence"],
  ["approver_is_proposer", "An approver is also a proposer of this action"],
  ["agent_error", "An agent failed during this run"],
  ["evidence_incomplete", "Required evidence was still missing when evidence gathering ended"],
  ["precedents_unavailable", "Past decisions couldn't be searched for this run"],
  ["prohibited_request", "Prohibited request (merge, close, delete or permission change)"],
]);

function seconds(evaluation: Evaluation): string {
  if (!evaluation.finished_at) {
    return "";
  }

  const ms = Date.parse(evaluation.finished_at) - Date.parse(evaluation.created_at);

  return `${(ms / 1000).toFixed(1)}s`;
}

function formatDate(value: string | null): string {
  if (!value) {
    return "date unknown";
  }

  return new Date(`${value}T00:00:00`).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

function Transcript({ segments, cited }: { segments: Segment[]; cited: ReadonlySet<string> }) {
  return (
    <div className="space-y-4">
      {segments.map((segment) => {
        const isCited = cited.has(segment.segment_id);

        return (
          <div key={segment.segment_id} className="flex gap-3">
            <span
              title={segment.segment_id}
              className="mt-0.5 w-8 shrink-0 font-mono text-[11px] text-ink-3"
            >
              {segment.segment_id.replace(/^.*-/, "")}
            </span>
            <div>
              <p className="text-[13px] font-medium">{segment.speaker}</p>
              <p
                className={`mt-0.5 text-[13px] leading-relaxed ${
                  isCited
                    ? "text-ink underline decoration-butter decoration-2 underline-offset-4"
                    : "text-ink-2"
                }`}
              >
                {segment.text}
              </p>
            </div>
          </div>
        );
      })}
    </div>
  );
}

function TraceDetail({ record }: { record: TraceRecord }) {
  const { kind, payload } = record.event;

  if (kind === "tool_call") {
    return (
      <p className="mt-1.5 rounded-lg bg-cream-2 px-3 py-2 font-mono text-[11.5px] break-all text-ink-2">
        <span className="text-ink-3">└ args </span>
        {JSON.stringify(payload.args ?? {})}
      </p>
    );
  }

  if (kind === "tool_result") {
    return (
      <details className="mt-1.5 rounded-lg bg-cream-2 px-3 py-2 text-[11.5px]">
        <summary className="cursor-pointer text-ink-3">Show output</summary>
        <pre className="mt-2 max-h-64 overflow-auto font-mono break-all whitespace-pre-wrap text-ink-2">
          {String(payload.output ?? "")}
        </pre>
      </details>
    );
  }

  if (kind === "findings") {
    return (
      <div className="mt-2 space-y-1.5 rounded-lg bg-cream-2 px-3 py-2">
        {findingsOf(payload).map((finding) => (
          <p key={`${finding.task}-${finding.summary}`} className="text-[12px] text-ink-2">
            <span className="font-mono text-[11px] text-ink-3">
              {finding.task} · {finding.status}
            </span>
            <br />
            {finding.summary}
          </p>
        ))}
      </div>
    );
  }

  if (kind === "precedents" && Array.isArray(payload.precedents)) {
    return (
      <p className="mt-1.5 font-mono text-[11px] text-ink-3">
        {payload.precedents.length} found; listed under "Past decisions used"
      </p>
    );
  }

  if (kind === "guard" && Array.isArray(payload.problems)) {
    return (
      <ul className="mt-1.5 list-disc pl-4 text-[12px] text-ink-2">
        {payload.problems.map((problem) => (
          <li key={String(problem)}>{String(problem)}</li>
        ))}
      </ul>
    );
  }

  return null;
}

function TraceList({ trace, running }: { trace: TraceRecord[]; running: boolean }) {
  return (
    <ol className="relative space-y-4 before:absolute before:top-2 before:bottom-2 before:left-[7px] before:w-px before:bg-line">
      <AnimatePresence initial={false}>
        {trace.map((record) => {
          const { node, kind, message, payload } = record.event;

          const flagged =
            payload.possible_injection === true ||
            (Array.isArray(payload.possible_injection) && payload.possible_injection.length > 0);

          const isError = kind === "error";

          return (
            <motion.li
              key={record.seq}
              initial={{ opacity: 0, y: 8 }}
              animate={{ opacity: 1, y: 0 }}
              transition={{ duration: 0.4, ease: EASE }}
              className="relative pl-7"
            >
              <span className="absolute top-1 left-0 grid size-[15px] place-items-center rounded-full border border-line bg-white">
                <span className={`size-[5px] rounded-full ${isError ? "bg-bad" : "bg-forest"}`} />
              </span>
              <p className="flex items-center gap-2 text-xs font-medium text-ink-3">
                <span className="capitalize">{node}</span>
                <span className="font-mono text-[10.5px] font-normal">{kind}</span>
                {flagged && (
                  <span className="rounded bg-hold-bg px-1.5 text-[10.5px] text-hold">
                    possible injection
                  </span>
                )}
              </p>
              <p className={`mt-0.5 text-[13px] leading-snug ${isError ? "text-bad" : ""}`}>
                {message}
              </p>
              <TraceDetail record={record} />
            </motion.li>
          );
        })}
      </AnimatePresence>
      {running && (
        <li className="relative flex items-center gap-2 pl-7 text-[13px] text-ink-3">
          <AsciiSpinner className="absolute left-[3px] text-forest" />
          Working
        </li>
      )}
    </ol>
  );
}

interface DecisionPanelProps {
  evaluation: Evaluation | null;
  running: boolean;
  trace: TraceRecord[];
  reviews: Review[];
  actions: SimulatedAction[];
  rules: Rule[];
  onReviewed: () => void;
}

function DecisionPanel(props: DecisionPanelProps) {
  const { evaluation, running, trace, rules } = props;
  const completed = evaluation?.status === "completed";
  const byId = new Map(rules.map((rule) => [rule.id, rule]));

  return (
    <div className="relative flex min-h-full flex-col overflow-hidden rounded-xl border border-line bg-white">
      <AnimatePresence mode="wait">
        {evaluation && completed && evaluation.label ? (
          <motion.div
            key="decision"
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, ease: EASE }}
            className="flex min-h-[440px] flex-1 flex-col p-5"
          >
            <div className="flex items-center justify-between gap-2">
              <p className="text-sm font-medium">Decision</p>
              <div className="flex items-center gap-1.5">
                <VerdictPill label={evaluation.label} />
                <ReviewBadge status={evaluation.review_status} />
              </div>
            </div>
            {evaluation.golden_match !== null && (
              <p className={`mt-2 text-xs ${evaluation.golden_match ? "text-ok" : "text-bad"}`}>
                {evaluation.golden_match ? "Matches" : "Doesn't match"} the golden label
                {evaluation.golden_label ? ` (${evaluation.golden_label})` : ""}
              </p>
            )}
            <ProposedActionCard evaluation={evaluation} />
            <p className="mt-4 text-[13px] leading-relaxed text-ink-2">{evaluation.rationale}</p>
            <RulesList ids={evaluation.rule_ids} rules={byId} />
            <EvidenceList
              findings={allFindings(trace)}
              refs={[...evaluation.cited_segment_ids, ...evaluation.evidence_refs]}
            />
            <PastDecisions precedents={evaluation.precedents} />
            {evaluation.flags.length > 0 && (
              <div className="mt-4 space-y-1">
                {evaluation.flags.map((flag) => (
                  <p key={flag} className="rounded-md bg-hold-bg px-2 py-1 text-xs text-hold">
                    {FLAG_TEXT.get(flag) ?? flag}
                  </p>
                ))}
              </div>
            )}
            <div className="mt-auto border-t border-line pt-4">
              <ReviewHistory reviews={props.reviews} actions={props.actions} />
              {evaluation.review_status === "pending" ? (
                <ReviewForm evaluation={evaluation} rules={rules} onSaved={props.onReviewed} />
              ) : (
                <p className="text-xs text-ink-3">
                  {evaluation.review_status === "not_required"
                    ? "Closed without a reviewer: T1 notes and refusal logs need no approval."
                    : "Reviewed. The decision is saved for similar cases."}
                </p>
              )}
            </div>
          </motion.div>
        ) : evaluation?.status === "failed" ? (
          <motion.div key="failed" className="p-5">
            <p className="text-sm font-medium">Run failed</p>
            <p className="mt-2 font-mono text-[12px] break-all text-bad">{evaluation.error}</p>
          </motion.div>
        ) : (
          <motion.div key="pending" exit={{ opacity: 0 }} className="absolute inset-0 bg-forest">
            <DitherField
              intensity={running ? 0.75 : 0.3}
              cell={4}
              className="absolute inset-0 size-full text-mint/70"
            />
            <div className="absolute bottom-5 left-5 rounded-full bg-forest-2/80 px-3 py-1 text-xs text-mint backdrop-blur">
              {running ? "Waiting for the adjudicator" : "Not run yet"}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

interface RunScreenProps {
  caseId: string;
  /** The run to show (live if still running), or null when the case has none. */
  initial: Evaluation | null;
  onActivity: (activity: AgentActivity) => void;
}

/** A case with one of its runs: transcript, live agent trace, and the decision. */
export function RunScreen({ caseId, initial, onActivity }: RunScreenProps) {
  const evaluationId = initial?.id ?? null;
  const stored = useApi<StoredCase>(`case:${caseId}`, () => api.getCase(caseId));
  const policy = useApi("policy", api.policy);
  const { trace, finished } = useRunStream(evaluationId);
  const running = initial?.status === "running" && finished === null;

  // Reviews live on the run detail; fetch it once the run is no longer running.
  const detail = useApi(evaluationId && !running ? `run:${evaluationId}` : null, () =>
    api.run(evaluationId ?? ""),
  );

  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");

  const evaluation = detail.data?.evaluation ?? finished ?? (running ? null : initial);

  useEffect(() => {
    const visited = new Set(trace.map((record) => record.event.node));
    const active = trace.at(-1)?.event.node ?? null;
    onActivity(evaluationId ? { running, visited, active } : IDLE);
  }, [trace, running, evaluationId, onActivity]);

  useEffect(() => () => onActivity(IDLE), [onActivity]);

  const start = async () => {
    setStarting(true);
    setStartError("");

    try {
      const { evaluation_id } = await api.startRun(caseId);
      navigate({ screen: "run", evaluationId: evaluation_id });
    } catch (reason) {
      setStartError(reason instanceof ApiError ? reason.message : "Couldn't start the run.");
    } finally {
      setStarting(false);
    }
  };

  if (stored.error) {
    return (
      <div className="p-6">
        <Notice tone="error">{stored.error.message}</Notice>
      </div>
    );
  }

  const content = stored.data?.case.content;
  const golden = stored.data?.golden;
  const cited = new Set(evaluation?.cited_segment_ids ?? []);

  return (
    <>
      <TopBar crumbs={evaluationId ? ["Runs", caseId] : ["Cases", caseId]}>
        {running && (
          <span className="flex items-center gap-1.5 rounded-full bg-cream-2 px-2.5 py-1 text-xs font-medium text-ink-2">
            <AsciiSpinner className="text-forest" /> Running
          </span>
        )}
        {evaluation?.status === "completed" && (
          <span className="rounded-full bg-ok-bg px-2.5 py-1 text-xs font-medium text-ok">
            Completed in {seconds(evaluation)}
          </span>
        )}
        {evaluation?.status === "failed" && (
          <span className="rounded-full bg-bad-bg px-2.5 py-1 text-xs font-medium text-bad">
            Failed
          </span>
        )}
        <button
          type="button"
          onClick={start}
          disabled={starting || running}
          className="rounded-lg bg-ink px-3 py-1.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          {evaluationId ? "Run again" : "Run case"}
        </button>
      </TopBar>
      <div className="border-b border-line bg-white px-6 py-4">
        <div className="flex items-start justify-between gap-8">
          <div className="min-w-0">
            <p className="text-xs text-ink-3">
              {content ? (
                <>
                  <span className="capitalize">{content.meeting_type}</span> ·{" "}
                  {formatDate(content.meeting_date)}
                </>
              ) : (
                "Loading case"
              )}
            </p>
            <h1 className="mt-1 line-clamp-2 text-lg leading-snug font-medium tracking-[-0.01em]">
              {content?.candidate_action}
            </h1>
          </div>
          <div className="flex shrink-0 items-center gap-6 text-xs text-ink-3">
            {golden && (
              <div>
                <p>Golden label</p>
                <div className="mt-1">
                  <VerdictPill label={golden.final} />
                </div>
              </div>
            )}
            {golden && (
              <div>
                <p>Action tier</p>
                <p className="mt-1.5 font-medium text-ink">{golden.action_tier}</p>
              </div>
            )}
          </div>
        </div>
        {startError && (
          <div className="mt-3">
            <Notice tone="error">{startError}</Notice>
          </div>
        )}
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-1 divide-line overflow-y-auto bg-white lg:grid-cols-[1fr_1fr_380px] lg:divide-x lg:overflow-hidden">
        <div className="min-h-0 p-6 lg:overflow-y-auto">
          <p className="mb-4 text-xs font-medium text-ink-3">Transcript</p>
          {content && <Transcript segments={content.segments} cited={cited} />}
        </div>
        <div className="min-h-0 p-6 lg:overflow-y-auto">
          <p className="mb-4 text-xs font-medium text-ink-3">Agent trace</p>
          {evaluationId ? (
            <TraceList trace={trace} running={running} />
          ) : (
            <p className="text-[13px] text-ink-3">
              No runs for this case yet. Press "Run case" to send it through the agents.
            </p>
          )}
        </div>
        <div className="min-h-0 bg-cream/40 p-4 lg:overflow-y-auto">
          <DecisionPanel
            evaluation={evaluation}
            running={running}
            trace={trace}
            reviews={detail.data?.reviews ?? []}
            actions={detail.data?.actions ?? []}
            rules={policy.data?.rules ?? []}
            onReviewed={detail.reload}
          />
        </div>
      </div>
    </>
  );
}
