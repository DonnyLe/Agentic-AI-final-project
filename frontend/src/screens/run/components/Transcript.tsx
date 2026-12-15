import type { Segment } from "@/api/types.ts";

/** The case transcript, with the lines the decision cites underlined. */
export function Transcript({
  segments,
  cited,
}: {
  segments: Segment[];
  cited: ReadonlySet<string>;
}) {
  return (
    <div className="space-y-4">
      {segments.map((segment) => (
        <div key={segment.segment_id} className="flex gap-3">
          <span
            title={segment.segment_id}
            className="mt-0.5 w-8 shrink-0 font-mono text-[11px] text-ink-3"
          >
            {segment.segment_id.replace(/^.*-/, "")}
          </span>
          <div>
            <p className="text-[13px] font-medium">{segment.speaker}</p>
            <p
              className={`mt-0.5 text-[13px] leading-relaxed ${
                cited.has(segment.segment_id)
                  ? "text-ink underline decoration-butter decoration-2 underline-offset-4"
                  : "text-ink-2"
              }`}
            >
              {segment.text}
            </p>
          </div>
        </div>
      ))}
    </div>
  );
}
