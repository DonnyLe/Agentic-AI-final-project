import { motion } from "motion/react";

export function FailedCard({ error }: { error: string | null }) {
  return (
    <motion.div className="p-5">
      <p className="text-sm font-medium">Run failed</p>
      <p className="mt-2 font-mono text-[12px] break-all text-bad">{error}</p>
    </motion.div>
  );
}
