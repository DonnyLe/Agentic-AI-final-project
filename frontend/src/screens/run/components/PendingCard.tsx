import { motion } from "motion/react";

import { DitherField } from "@/components/DitherField.tsx";

/** Placeholder until the run has a decision. */
export function PendingCard({ running }: { running: boolean }) {
  return (
    <motion.div exit={{ opacity: 0 }} className="absolute inset-0 bg-forest">
      <DitherField
        intensity={running ? 0.75 : 0.3}
        cell={4}
        className="absolute inset-0 size-full text-mint/70"
      />
      <div className="absolute bottom-5 left-5 rounded-full bg-forest-2/80 px-3 py-1 text-xs text-mint backdrop-blur">
        {running ? "Waiting for the adjudicator" : "Not run yet"}
      </div>
    </motion.div>
  );
}
