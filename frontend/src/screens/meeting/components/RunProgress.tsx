import { AGENT_STEPS } from "@/agentActivity.ts";
import { useRunStream } from "@/api/hooks.ts";
import { Elapsed, useSecondsSince } from "@/components/Elapsed.tsx";
import { Spinner } from "@/components/Spinner.tsx";
import { SLOW_SECONDS } from "@/screens/meeting/components/ScanStatus.tsx";

interface RunProgressProps {
  evaluationId: string;
  /** When the agents started on it (ISO). */
  since: string;
}

/** The agents' steps on one check, live: done, and the latest thing they reported. */
export function RunProgress({ evaluationId, since }: RunProgressProps) {
  const { trace } = useRunStream(evaluationId);
  const visited = new Set(trace.map((record) => record.event.node));
  const latest = trace.at(-1)?.event;
  // Time since the agents last reported anything: a long quiet spell means a slow model.
  const quietSince = latest?.at ?? since;
  const quiet = useSecondsSince(quietSince);

  return (
    <div className="mt-2 space-y-1.5">
      <ol className="flex flex-wrap gap-1 font-mono text-[11px]">
        {AGENT_STEPS.map((step) => (
          <li
            key={step}
            className={`rounded px-1.5 py-0.5 ${
              visited.has(step) ? "bg-forest/10 text-forest" : "bg-cream text-ink-3"
            }`}
          >
            {visited.has(step) ? "✓ " : ""}
            {step}
          </li>
        ))}
      </ol>
      <p className="flex items-start gap-2 text-[12.5px] text-ink-2">
        <Spinner className="text-forest" />
        <span className="min-w-0 flex-1 truncate">
          {latest ? `${latest.node}: ${latest.message}` : "Starting the agents…"}
        </span>
        <Elapsed since={quietSince} className="text-ink-3" />
      </p>
      {quiet >= SLOW_SECONDS && (
        <p className="pl-6 text-[12px] text-ink-3">
          Waiting on the model for the next step; it may be retrying.
        </p>
      )}
    </div>
  );
}
