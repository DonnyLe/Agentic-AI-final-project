import type { ReactNode } from "react";

export function Chip({ children }: { children: ReactNode }) {
  return (
    <span className="rounded-md border border-line bg-cream px-2 py-0.5 font-mono text-[11px] text-ink-2">
      {children}
    </span>
  );
}
