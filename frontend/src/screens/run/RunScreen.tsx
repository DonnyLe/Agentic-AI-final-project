import { api } from "@/api/client.ts";
import { useApi, useRunStream } from "@/api/hooks.ts";
import type { Evaluation, StoredCase } from "@/api/types.ts";
import type { AgentActivity } from "@/agentActivity.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { TopBar } from "@/components/TopBar.tsx";
import { CaseHeader } from "@/screens/run/components/CaseHeader.tsx";
import { DecisionPanel } from "@/screens/run/components/DecisionPanel.tsx";
import { RunStatusBadge } from "@/screens/run/components/RunStatusBadge.tsx";
import { TraceList } from "@/screens/run/components/TraceList.tsx";
import { Transcript } from "@/screens/run/components/Transcript.tsx";
import { useReportActivity } from "@/screens/run/useReportActivity.ts";
import { useStartRun } from "@/screens/run/useStartRun.ts";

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
  const { starting, startError, start } = useStartRun(caseId);

  // Reviews live on the run detail; fetch it once the run is no longer running.
  const detail = useApi(
    `run:${evaluationId}`,
    evaluationId && !running ? () => api.run(evaluationId) : null,
  );

  const evaluation = detail.data?.evaluation ?? finished ?? (running ? null : initial);
  useReportActivity(evaluationId, trace, running, onActivity);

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
      <div className="grid min-h-0 flex-1 grid-cols-1 divide-line overflow-y-auto bg-white lg:grid-cols-[1fr_1fr_380px] lg:divide-x lg:overflow-hidden">
        <div className="min-h-0 p-6 lg:overflow-y-auto">
          <p className="mb-4 text-xs font-medium text-ink-3">Transcript</p>
          {content && (
            <Transcript
              segments={content.segments}
              cited={new Set(evaluation?.cited_segment_ids ?? [])}
            />
          )}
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
