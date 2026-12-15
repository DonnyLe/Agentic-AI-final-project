import { useState } from "react";

import type { Evaluation } from "@/api/types.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { PillToggle } from "@/components/PillToggle.tsx";
import { TopBar } from "@/components/TopBar.tsx";
import { COLUMNS } from "@/screens/runs/columns.ts";
import { RunRow } from "@/screens/runs/components/RunRow.tsx";
import { FILTERS, type Filter, keep } from "@/screens/runs/filters.ts";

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
        <PillToggle options={FILTERS} value={filter} onChange={setFilter} />
        <span className="ml-auto text-xs text-ink-3">{shown.length} shown</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto bg-white">
        {error && <ErrorBanner message={error} />}
        <div
          className={`grid ${COLUMNS} gap-4 border-b border-line bg-cream/50 px-6 py-2 text-xs font-medium text-ink-3`}
        >
          <span>Case</span>
          <span>Decision</span>
          <span>Status</span>
          <span>Proposed action</span>
          <span>Started</span>
        </div>
        {shown.map((run) => (
          <RunRow key={run.id} run={run} />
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
