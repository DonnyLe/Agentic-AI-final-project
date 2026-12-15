import type { Evaluation } from "@/api/types.ts";
import { Spinner } from "@/components/Spinner.tsx";
import { seconds } from "@/screens/run/format.ts";

export function RunStatusBadge({
  running,
  evaluation,
}: {
  running: boolean;
  evaluation: Evaluation | null;
}) {
  return (
    <>
      {running && (
        <span className="flex items-center gap-1.5 rounded-full bg-cream-2 px-2.5 py-1 text-xs font-medium text-ink-2">
          <Spinner className="text-forest" /> Running
        </span>
      )}
      {evaluation?.status === "completed" && (
        <span className="rounded-full bg-ok-bg px-2.5 py-1 text-xs font-medium text-ok">
          Completed in {seconds(evaluation)}
        </span>
      )}
      {evaluation?.status === "failed" && (
        <span className="rounded-full bg-bad-bg px-2.5 py-1 text-xs font-medium text-bad">
          Failed
        </span>
      )}
    </>
  );
}
