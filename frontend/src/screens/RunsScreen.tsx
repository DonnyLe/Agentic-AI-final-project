import { useState } from "react";

import type { Evaluation } from "@/api.ts";
import { Notice, TopBar } from "@/components/Shell.tsx";
import { ReviewBadge, VerdictPill } from "@/components/Verdict.tsx";
import { href } from "@/route.ts";

const FILTERS = ["Waiting for reviewer", "Reviewed", "All"] as const;

type Filter = (typeof FILTERS)[number];

function keep(run: Evaluation, filter: Filter): boolean {
  switch (filter) {
    case "Waiting for reviewer":
      return run.status === "completed" && run.review_status === "pending";
    case "Reviewed":
      return run.review_status === "approved" || run.review_status === "rejected";
    default:
      return true;
  }
}

function when(value: string): string {
  return new Date(value).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

function Outcome({ run }: { run: Evaluation }) {
  if (run.status === "running") {
    return <span className="text-xs text-ink-3">Running</span>;
  }

  if (run.status === "failed" || !run.label) {
    return <span className="text-xs text-bad">Failed</span>;
  }

  return <VerdictPill label={run.label} />;
}

function Status({ run }: { run: Evaluation }) {
  if (run.status !== "completed") {
    return <span className="text-xs text-ink-3">—</span>;
  }

  return <ReviewBadge status={run.review_status} />;
}

/** Every run with its review status. The default view is the reviewer's queue. */
export function RunsScreen({ runs, error }: { runs: Evaluation[] | null; error: string }) {
  const [filter, setFilter] = useState<Filter>("Waiting for reviewer");
  const shown = (runs ?? []).filter((run) => keep(run, filter));
  const waiting = (runs ?? []).filter((run) => keep(run, "Waiting for reviewer")).length;

  return (
    <>
      <TopBar crumbs={["Review queue"]}>
        <span className="text-xs text-ink-3">{waiting} waiting for a reviewer</span>
      </TopBar>
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-white px-6 py-3">
        {FILTERS.map((name) => (
          <button
            key={name}
            type="button"
            onClick={() => setFilter(name)}
            className={`rounded-full border px-3 py-1 text-xs ${
              name === filter
                ? "border-ink bg-ink text-cream"
                : "border-line bg-white text-ink-2 hover:border-ink-3"
            }`}
          >
            {name}
          </button>
        ))}
        <span className="ml-auto text-xs text-ink-3">{shown.length} shown</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto bg-white">
        {error && (
          <div className="p-6">
            <Notice tone="error">{error}</Notice>
          </div>
        )}
        <div className="grid grid-cols-[88px_150px_170px_1fr_130px] gap-4 border-b border-line bg-cream/50 px-6 py-2 text-xs font-medium text-ink-3">
          <span>Case</span>
          <span>Decision</span>
          <span>Status</span>
          <span>Proposed action</span>
          <span>Started</span>
        </div>
        {shown.map((run) => (
          <a
            key={run.id}
            href={href({ screen: "run", evaluationId: run.id })}
            className="grid w-full grid-cols-[88px_150px_170px_1fr_130px] items-center gap-4 border-b border-line px-6 py-3 text-left text-sm transition-colors hover:bg-cream/50"
          >
            <span className="font-mono text-[13px]">{run.case_id}</span>
            <span>
              <Outcome run={run} />
            </span>
            <span>
              <Status run={run} />
            </span>
            <span className="truncate text-ink-2">
              {run.proposed_action?.summary ?? run.error ?? ""}
            </span>
            <span className="text-xs text-ink-3">{when(run.created_at)}</span>
          </a>
        ))}
        {runs !== null && shown.length === 0 && (
          <p className="px-6 py-4 text-sm text-ink-3">
            {filter === "Waiting for reviewer"
              ? "Nothing is waiting for a reviewer. Open a case and run it."
              : "No runs here yet."}
          </p>
        )}
      </div>
    </>
  );
}
