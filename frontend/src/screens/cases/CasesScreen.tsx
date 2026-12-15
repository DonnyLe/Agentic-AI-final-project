import { useState } from "react";

import type { CaseSummary } from "@/api/types.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { PillToggle } from "@/components/PillToggle.tsx";
import { TopBar } from "@/components/TopBar.tsx";
import { COLUMNS } from "@/screens/cases/columns.ts";
import { CaseRow } from "@/screens/cases/components/CaseRow.tsx";
import { FILTERS, type Filter, keep, matchesQuery } from "@/screens/cases/filters.ts";

export function CasesScreen({ cases, error }: { cases: CaseSummary[] | null; error: string }) {
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("Golden");
  const needle = query.trim().toLowerCase();
  const shown = (cases ?? []).filter((item) => keep(item, filter) && matchesQuery(item, needle));

  return (
    <>
      <TopBar crumbs={["Cases"]} />
      <div className="flex flex-wrap items-center gap-2 border-b border-line bg-white px-6 py-3">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="Search cases"
          className="w-72 max-w-full rounded-lg border border-line bg-cream/50 px-3 py-1.5 text-sm outline-none placeholder:text-ink-3 focus:border-ink-3"
        />
        <PillToggle options={FILTERS} value={filter} onChange={setFilter} />
        <span className="ml-auto text-xs text-ink-3">{shown.length} shown</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto bg-white">
        {error && <ErrorBanner message={error} />}
        <div
          className={`grid ${COLUMNS} gap-4 border-b border-line bg-cream/50 px-6 py-2 text-xs font-medium text-ink-3`}
        >
          <span>Case</span>
          <span>Meeting</span>
          <span>Candidate action</span>
          <span>Golden</span>
          <span>Latest run</span>
        </div>
        {shown.map((item) => (
          <CaseRow key={item.id} item={item} />
        ))}
        {cases === null && !error && <p className="px-6 py-4 text-sm text-ink-3">Loading cases</p>}
      </div>
    </>
  );
}
