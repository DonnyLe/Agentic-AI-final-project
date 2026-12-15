import { AnimatePresence } from "motion/react";

import type { TraceRecord } from "@/api/types.ts";
import { Spinner } from "@/components/Spinner.tsx";
import { TraceItem } from "@/screens/run/components/TraceItem.tsx";

export function TraceList({ trace, running }: { trace: TraceRecord[]; running: boolean }) {
  return (
    <ol className="relative space-y-4 before:absolute before:top-2 before:bottom-2 before:left-[7px] before:w-px before:bg-line">
      <AnimatePresence initial={false}>
        {trace.map((record) => (
          <TraceItem key={record.seq} record={record} />
        ))}
      </AnimatePresence>
      {running && (
        <li className="relative flex items-center gap-2 pl-7 text-[13px] text-ink-3">
          <Spinner className="absolute left-[3px] text-forest" />
          Working
        </li>
      )}
    </ol>
  );
}
