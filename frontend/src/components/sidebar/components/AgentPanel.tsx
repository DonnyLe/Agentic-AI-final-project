import { AGENT_STEPS, type AgentActivity } from "@/agentActivity.ts";
import { DitherField } from "@/components/DitherField.tsx";
import { Spinner } from "@/components/Spinner.tsx";

function stepTone(reached: boolean, current: boolean): [tone: string, mark: string] {
  if (current) {
    return ["text-mint", "●"];
  }

  return reached ? ["text-cream", "✓"] : ["text-cream/40", "○"];
}

/** The agent steps of the open run: done, running now, or not reached. */
export function AgentPanel({ activity }: { activity: AgentActivity }) {
  return (
    <div className="relative overflow-hidden rounded-xl bg-forest p-3 text-cream">
      <DitherField
        intensity={activity.running ? 0.8 : 0.35}
        cell={3}
        fadeFrom={0.2}
        className="absolute inset-0 size-full text-mint/40"
      />
      <div className="relative">
        <div className="flex items-center justify-between text-xs">
          <span className="font-medium">Agents</span>
          <span className="flex items-center gap-1 text-mint">
            {activity.running ? (
              <>
                <Spinner /> Running
              </>
            ) : (
              "Idle"
            )}
          </span>
        </div>
        {activity.detail && <p className="mt-1 text-[11px] text-cream/70">{activity.detail}</p>}
        <ol className="mt-3 space-y-1 rounded-lg bg-forest-2/45 px-2.5 py-2 font-mono text-[11px]">
          {AGENT_STEPS.map((step) => {
            const current = activity.running && step === activity.active;
            const [tone, mark] = stepTone(activity.visited.has(step), current);

            return (
              <li key={step} className={`flex items-center gap-2 ${tone}`}>
                <span>{mark}</span>
                {step}
              </li>
            );
          })}
        </ol>
      </div>
    </div>
  );
}
