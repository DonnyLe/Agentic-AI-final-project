import { motion } from "motion/react";

import { DitherField } from "@/components/DitherField.tsx";

/** Placeholder until the run has a decision. The dither plays only while it is loading. */
export function PendingCard({ running }: { running: boolean }) {
  if (!running) {
    return (
      <motion.div exit={{ opacity: 0 }} className="p-5">
        <p className="text-sm text-ink-3">Not run yet</p>
      </motion.div>
    );
  }

  return (
    <motion.div exit={{ opacity: 0 }} className="absolute inset-0 bg-forest">
      <DitherField
        intensity={0.75}
        cell={4}
        className="pointer-events-none absolute inset-0 size-full text-mint/70"
      />
      <div className="absolute bottom-5 left-5 rounded-full bg-forest-2/80 px-3 py-1 text-xs text-mint backdrop-blur">
        Waiting for the adjudicator
      </div>
    </motion.div>
  );
}
