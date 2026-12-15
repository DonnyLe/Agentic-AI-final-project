import type { Evaluation } from "@/api/types.ts";
import { VerdictPill } from "@/components/VerdictPill.tsx";

export function Outcome({ run }: { run: Evaluation }) {
  if (run.status === "running") {
    return <span className="text-xs text-ink-3">Running</span>;
  }

  if (run.status === "failed" || !run.label) {
    return <span className="text-xs text-bad">Failed</span>;
  }

  return <VerdictPill label={run.label} />;
}
