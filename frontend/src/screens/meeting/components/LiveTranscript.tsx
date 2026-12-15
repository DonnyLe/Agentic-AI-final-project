import type { Segment } from "@/api/types.ts";

export function LiveTranscript({ segments }: { segments: Segment[] }) {
  return (
    <ol className="space-y-2.5">
      {segments.map((segment) => (
        <li key={segment.segment_id} className="text-[13.5px] leading-snug">
          <span className="font-medium">{segment.speaker}</span>
          <span className="text-ink-2"> {segment.text}</span>
        </li>
      ))}
    </ol>
  );
}
