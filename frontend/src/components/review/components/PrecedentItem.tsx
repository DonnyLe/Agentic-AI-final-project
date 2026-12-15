import type { Precedent } from "@/api/types.ts";
import { VerdictPill } from "@/components/VerdictPill.tsx";
import { href } from "@/route.ts";

const SOURCE_TEXT = new Map([
  ["seed", "Team-reviewed"],
  ["agent", "Agent decision, not reviewed"],
  ["approved", "Approved by a reviewer"],
  ["corrected", "Corrected by a reviewer"],
]);

export function PrecedentItem({ precedent }: { precedent: Precedent }) {
  return (
    <li className="rounded-lg border border-line px-3 py-2 text-[12.5px]">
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
  );
}
