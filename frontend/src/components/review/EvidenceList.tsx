import { Chip } from "@/components/review/components/Chip.tsx";
import { FindingItem } from "@/components/review/components/FindingItem.tsx";
import { Section } from "@/components/review/components/Section.tsx";
import type { Finding } from "@/components/review/findings.ts";

/** What the evidence agent found, with the source of each finding. */
export function EvidenceList({ findings, refs }: { findings: Finding[]; refs: string[] }) {
  return (
    <Section title="Evidence">
      {findings.length === 0 && (
        <p className="text-[13px] text-ink-3">
          No evidence tools ran; the decision rests on the transcript.
        </p>
      )}
      <ul className="space-y-2.5">
        {findings.map((finding) => (
          <FindingItem key={`${finding.task}-${finding.summary}`} finding={finding} />
        ))}
      </ul>
      {refs.length > 0 && (
        <p className="mt-2.5 flex flex-wrap gap-1.5">
          <span className="text-[11px] text-ink-3">Cited:</span>
          {refs.map((ref) => (
            <Chip key={ref}>{ref}</Chip>
          ))}
        </p>
      )}
    </Section>
  );
}
