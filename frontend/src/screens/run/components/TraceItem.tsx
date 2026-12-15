import { motion } from "motion/react";

import type { TraceRecord } from "@/api/types.ts";
import { TraceDetail } from "@/screens/run/components/TraceDetail.tsx";
import { EASE, isFlagged } from "@/screens/run/trace.ts";

export function TraceItem({ record }: { record: TraceRecord }) {
  const { node, kind, message, payload } = record.event;
  const isError = kind === "error";

  return (
    <motion.li
      initial={{ opacity: 0, y: 8 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.4, ease: EASE }}
      className="relative pl-7"
    >
      <span className="absolute top-1 left-0 grid size-[15px] place-items-center rounded-full border border-line bg-white">
        <span className={`size-[5px] rounded-full ${isError ? "bg-bad" : "bg-forest"}`} />
      </span>
      <p className="flex items-center gap-2 text-xs font-medium text-ink-3">
        <span className="capitalize">{node}</span>
        <span className="font-mono text-[10.5px] font-normal">{kind}</span>
        {isFlagged(payload) && (
          <span className="rounded bg-hold-bg px-1.5 text-[10.5px] text-hold">
            possible injection
          </span>
        )}
      </p>
      <p className={`mt-0.5 text-[13px] leading-snug ${isError ? "text-bad" : ""}`}>{message}</p>
      <TraceDetail record={record} />
    </motion.li>
  );
}
