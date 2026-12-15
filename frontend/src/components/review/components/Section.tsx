import type { ReactNode } from "react";

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="mt-5">
      <p className="text-xs font-medium text-ink-3">{title}</p>
      <div className="mt-1.5">{children}</div>
    </div>
  );
}
