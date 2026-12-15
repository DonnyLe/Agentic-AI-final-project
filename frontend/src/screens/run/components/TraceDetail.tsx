import type { TraceRecord } from "@/api/types.ts";
import { findingsOf } from "@/components/review/findings.ts";

/** The extra detail some trace events carry, below their message. */
export function TraceDetail({ record }: { record: TraceRecord }) {
  const { kind, payload } = record.event;

  if (kind === "tool_call") {
    return (
      <p className="mt-1.5 rounded-lg bg-cream-2 px-3 py-2 font-mono text-[11.5px] break-all text-ink-2">
        <span className="text-ink-3">└ args </span>
        {JSON.stringify(payload.args ?? {})}
      </p>
    );
  }

  if (kind === "tool_result") {
    return (
      <details className="mt-1.5 rounded-lg bg-cream-2 px-3 py-2 text-[11.5px]">
        <summary className="cursor-pointer text-ink-3">Show output</summary>
        <pre className="mt-2 max-h-64 overflow-auto font-mono break-all whitespace-pre-wrap text-ink-2">
          {String(payload.output ?? "")}
        </pre>
      </details>
    );
  }

  if (kind === "findings") {
    return (
      <div className="mt-2 space-y-1.5 rounded-lg bg-cream-2 px-3 py-2">
        {findingsOf(payload).map((finding) => (
          <p key={`${finding.task}-${finding.summary}`} className="text-[12px] text-ink-2">
            <span className="font-mono text-[11px] text-ink-3">
              {finding.task} · {finding.status}
            </span>
            <br />
            {finding.summary}
          </p>
        ))}
      </div>
    );
  }

  if (kind === "precedents" && Array.isArray(payload.precedents)) {
    return (
      <p className="mt-1.5 font-mono text-[11px] text-ink-3">
        {payload.precedents.length} found; listed under "Past decisions used"
      </p>
    );
  }

  if (kind === "guard" && Array.isArray(payload.problems)) {
    return (
      <ul className="mt-1.5 list-disc pl-4 text-[12px] text-ink-2">
        {payload.problems.map((problem) => (
          <li key={String(problem)}>{String(problem)}</li>
        ))}
      </ul>
    );
  }

  return null;
}
