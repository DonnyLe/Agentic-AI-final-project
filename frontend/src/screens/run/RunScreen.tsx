import { useEffect, useRef, useState } from "react";

import { api } from "@/api/client.ts";
import { useApi, useRunStream } from "@/api/hooks.ts";
import type { Evaluation, StoredCase } from "@/api/types.ts";
import type { AgentActivity } from "@/agentActivity.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { Spinner } from "@/components/Spinner.tsx";
import { TopBar } from "@/components/TopBar.tsx";
import { CaseHeader } from "@/screens/run/components/CaseHeader.tsx";
import { DecisionPanel } from "@/screens/run/components/DecisionPanel.tsx";
import { RunStatusBadge } from "@/screens/run/components/RunStatusBadge.tsx";
import { TraceList } from "@/screens/run/components/TraceList.tsx";
import { Transcript } from "@/screens/run/components/Transcript.tsx";
import { useReportActivity } from "@/screens/run/useReportActivity.ts";
import { useStartRun } from "@/screens/run/useStartRun.ts";

type Panel = "transcript" | "trace" | "results";

const PANELS: { id: Panel; label: string }[] = [
  { id: "transcript", label: "Transcript" },
  { id: "trace", label: "Agent trace" },
  { id: "results", label: "Results" },
];

function openingPanel(running: boolean, hasRun: boolean): Panel {
  if (running) {
    return "trace";
  }

  return hasRun ? "results" : "transcript";
}

/** Identity of the decision panel, so a new result can pull the user onto that tab. */
function resultStamp(evaluation: Evaluation | null): string {
  if (!evaluation || evaluation.status === "running") {
    return "";
  }

  return `${evaluation.id}:${evaluation.status}:${evaluation.label ?? ""}:${evaluation.review_status}`;
}

interface RunScreenProps {
  caseId: string;
  /** The run to show (live if still running), or null when the case has none. */
  initial: Evaluation | null;
  onActivity: (activity: AgentActivity) => void;
}

/** A case with one of its runs: transcript, live agent trace, and the decision, one tab at a time. */
export function RunScreen({ caseId, initial, onActivity }: RunScreenProps) {
  const evaluationId = initial?.id ?? null;
  const stored = useApi<StoredCase>(`case:${caseId}`, () => api.getCase(caseId));
  const policy = useApi("policy", api.policy);
  const { trace, finished } = useRunStream(evaluationId);
  const running = initial?.status === "running" && finished === null;
  const { starting, startError, start } = useStartRun(caseId);

  const [tab, setTab] = useState<Panel>(() =>
    openingPanel(initial?.status === "running", initial !== null),
  );

  // Reviews live on the run detail; fetch it once the run is no longer running.
  const detail = useApi(
    `run:${evaluationId}`,
    evaluationId && !running ? () => api.run(evaluationId) : null,
  );

  const evaluation = detail.data?.evaluation ?? finished ?? (running ? null : initial);
  const stamp = resultStamp(evaluation);
  const seenResult = useRef(stamp);

  useReportActivity(evaluationId, trace, running, onActivity);

  useEffect(() => {
    if (stamp === seenResult.current) {
      return;
    }

    seenResult.current = stamp;
    setTab("results");
  }, [stamp]);

  if (stored.error) {
    return <ErrorBanner message={stored.error.message} />;
  }

  const content = stored.data?.case.content;

  return (
    <>
      <TopBar crumbs={evaluationId ? ["Runs", caseId] : ["Cases", caseId]}>
        <RunStatusBadge running={running} evaluation={evaluation} />
        <button
          type="button"
          onClick={start}
          disabled={starting || running}
          className="rounded-lg bg-ink px-3 py-1.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          {evaluationId ? "Run again" : "Run case"}
        </button>
      </TopBar>
      <CaseHeader content={content} golden={stored.data?.golden} error={startError} />
      <div className="flex min-h-0 flex-1 flex-col bg-white">
        <div role="tablist" className="flex shrink-0 gap-1 border-b border-line px-4">
          {PANELS.map((panel) => {
            const selected = tab === panel.id;

            return (
              <button
                key={panel.id}
                type="button"
                role="tab"
                aria-selected={selected}
                onClick={() => setTab(panel.id)}
                className={`flex items-center gap-1.5 border-b-2 px-3 py-2.5 text-xs font-medium ${
                  selected
                    ? "border-ink text-ink"
                    : "border-transparent text-ink-3 hover:text-ink-2"
                }`}
              >
                {panel.id === "trace" && running && <Spinner />}
                {panel.label}
                {panel.id === "results" && evaluation?.review_status === "pending" && (
                  <span className="size-1.5 rounded-full bg-hold" />
                )}
              </button>
            );
          })}
        </div>
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          {tab === "transcript" && (
            <div className="p-6">
              {content && (
                <Transcript
                  segments={content.segments}
                  cited={new Set(evaluation?.cited_segment_ids ?? [])}
                />
              )}
            </div>
          )}
          {tab === "trace" && (
            <div className="p-6">
              {evaluationId ? (
                <TraceList trace={trace} running={running} />
              ) : (
                <p className="text-[13px] text-ink-3">
                  No runs for this case yet. Press "Run case" to send it through the agents.
                </p>
              )}
            </div>
          )}
          {tab === "results" && (
            <div className="flex shrink-0 grow flex-col bg-cream/40 p-4">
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
          )}
        </div>
      </div>
    </>
  );
}
