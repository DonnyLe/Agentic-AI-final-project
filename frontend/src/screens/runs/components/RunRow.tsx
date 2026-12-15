import type { Evaluation } from "@/api/types.ts";
import { href } from "@/route.ts";
import { COLUMNS } from "@/screens/runs/columns.ts";
import { Outcome } from "@/screens/runs/components/Outcome.tsx";
import { Status } from "@/screens/runs/components/Status.tsx";
import { when } from "@/screens/runs/filters.ts";

export function RunRow({ run }: { run: Evaluation }) {
  return (
    <a
      href={href({ screen: "run", evaluationId: run.id })}
      className={`grid w-full ${COLUMNS} items-center gap-4 border-b border-line px-6 py-3 text-left text-sm transition-colors hover:bg-cream/50`}
    >
      <span className="font-mono text-[13px]">{run.case_id}</span>
      <span>
        <Outcome run={run} />
      </span>
      <span>
        <Status run={run} />
      </span>
      <span className="truncate text-ink-2">{run.proposed_action?.summary ?? run.error ?? ""}</span>
      <span className="text-xs text-ink-3">{when(run.created_at)}</span>
    </a>
  );
}
