import type { Precedent } from "@/api/types.ts";
import { PrecedentItem } from "@/components/review/components/PrecedentItem.tsx";
import { Section } from "@/components/review/components/Section.tsx";

/** The past decisions the adjudicator was given for this case. */
export function PastDecisions({ precedents }: { precedents: Precedent[] }) {
  return (
    <Section title="Past decisions used">
      {precedents.length === 0 && (
        <p className="text-[13px] text-ink-3">No similar past decisions were found.</p>
      )}
      <ul className="space-y-2.5">
        {precedents.map((precedent) => (
          <PrecedentItem key={`${precedent.case_id}-${precedent.reason}`} precedent={precedent} />
        ))}
      </ul>
    </Section>
  );
}
