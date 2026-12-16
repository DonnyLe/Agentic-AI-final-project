import { useEffect, useRef } from "react";

import type { Segment } from "@/api/types.ts";

interface LiveTranscriptProps {
  segments: Segment[];
  /** The newest line, highlighted while it is still "just arrived". */
  freshId: string | null;
}

export function LiveTranscript({ segments, freshId }: LiveTranscriptProps) {
  const scroller = useRef<HTMLOListElement>(null);

  useEffect(() => {
    const node = scroller.current;

    if (node) {
      node.scrollTo({ top: node.scrollHeight, behavior: "smooth" });
    }
  }, [segments.length]);

  return (
    <ol ref={scroller} className="min-h-0 flex-1 space-y-2.5 overflow-y-auto">
      {segments.map((segment) => {
        const fresh = segment.segment_id === freshId;

        return (
          <li
            key={segment.segment_id}
            className={`text-[13.5px] leading-snug ${fresh ? "rounded-md bg-white px-2 py-1 ring-1 ring-forest/30" : ""}`}
          >
            {fresh && (
              <span className="mb-0.5 block text-[10.5px] font-medium tracking-wide text-forest uppercase">
                New line
              </span>
            )}
            <span className="font-medium">{segment.speaker}</span>
            <span className="text-ink-2"> {segment.text}</span>
          </li>
        );
      })}
    </ol>
  );
}
