import { AnimatePresence } from "motion/react";

import type { Evaluation, Review, Rule, SimulatedAction, TraceRecord } from "@/api/types.ts";
import { DecisionCard } from "@/screens/run/components/DecisionCard.tsx";
import { FailedCard } from "@/screens/run/components/FailedCard.tsx";
import { PendingCard } from "@/screens/run/components/PendingCard.tsx";

interface DecisionPanelProps {
  evaluation: Evaluation | null;
  running: boolean;
  trace: TraceRecord[];
  reviews: Review[];
  actions: SimulatedAction[];
  rules: Rule[];
  onReviewed: () => void;
}

/** The decision once there is one, the error if the run failed, and a placeholder until then. */
export function DecisionPanel({ evaluation, running, ...rest }: DecisionPanelProps) {
  return (
    <div className="relative flex min-h-[440px] shrink-0 grow flex-col overflow-hidden rounded-xl border border-line bg-white">
      <AnimatePresence mode="wait">
        {evaluation?.status === "completed" && evaluation.label ? (
          <DecisionCard key="decision" evaluation={evaluation} label={evaluation.label} {...rest} />
        ) : evaluation?.status === "failed" ? (
          <FailedCard key="failed" error={evaluation.error} />
        ) : (
          <PendingCard key="pending" running={running} />
        )}
      </AnimatePresence>
    </div>
  );
}
