import { Chip } from "@/components/review/components/Chip.tsx";
import type { Finding } from "@/components/review/findings.ts";

export function FindingItem({ finding }: { finding: Finding }) {
  return (
    <li className="rounded-lg bg-cream-2/60 px-3 py-2 text-[12.5px]">
      <p className="font-mono text-[11px] text-ink-3">
        {finding.task} · {finding.status}
      </p>
      <p className="mt-0.5 text-ink-2">{finding.summary}</p>
      {finding.excerpts.map((quote) => (
        <p key={quote} className="mt-1 border-l-2 border-line pl-2 text-[12px] text-ink-3">
          {quote}
        </p>
      ))}
      {finding.sources.length > 0 && (
        <p className="mt-1.5 flex flex-wrap gap-1">
          <span className="text-[11px] text-ink-3">Source:</span>
          {finding.sources.map((source) => (
            <Chip key={source}>{source}</Chip>
          ))}
        </p>
      )}
    </li>
  );
}
