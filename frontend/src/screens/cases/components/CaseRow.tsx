import type { CaseSummary } from "@/api/types.ts";
import { VerdictOrBlank } from "@/components/VerdictOrBlank.tsx";
import { href } from "@/route.ts";
import { COLUMNS } from "@/screens/cases/columns.ts";

export function CaseRow({ item }: { item: CaseSummary }) {
  return (
    <a
      href={href({ screen: "case", caseId: item.id })}
      className={`grid w-full ${COLUMNS} items-center gap-4 border-b border-line px-6 py-3 text-left text-sm transition-colors hover:bg-cream/50`}
    >
      <span className="font-mono text-[13px]">{item.id}</span>
      <span className="truncate text-ink-2 capitalize">{item.meeting_type}</span>
      <span className="truncate text-ink-2">{item.candidate_action}</span>
      <span>
        <VerdictOrBlank label={item.golden_label} />
      </span>
      <span>
        <VerdictOrBlank label={item.last_label} blank="Not run yet" />
      </span>
    </a>
  );
}
