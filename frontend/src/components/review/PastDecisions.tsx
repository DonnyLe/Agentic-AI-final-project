import type { Precedent } from "@/api/types.ts";
import { PrecedentItem } from "@/components/review/components/PrecedentItem.tsx";

/** The past decisions the adjudicator was given for this case. Closed until opened. */
export function PastDecisions({ precedents }: { precedents: Precedent[] }) {
  return (
    <details className="mt-5 border-t border-line pt-3">
      <summary className="cursor-pointer text-xs font-medium text-ink-3">
        Past decisions used ({precedents.length})
      </summary>
      <div className="mt-1.5">
        {precedents.length === 0 && (
          <p className="text-[13px] text-ink-3">No similar past decisions were found.</p>
        )}
        <ul className="space-y-2.5">
          {precedents.map((precedent) => (
            <PrecedentItem key={`${precedent.case_id}-${precedent.reason}`} precedent={precedent} />
          ))}
        </ul>
      </div>
    </details>
  );
}
