import type { Evaluation } from "@/api/types.ts";
import { ReviewBadge } from "@/components/ReviewBadge.tsx";

export function Status({ run }: { run: Evaluation }) {
  if (run.status !== "completed") {
    return <span className="text-xs text-ink-3">—</span>;
  }

  return <ReviewBadge status={run.review_status} />;
}
