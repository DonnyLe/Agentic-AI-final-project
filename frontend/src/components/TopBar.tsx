import type { ReactNode } from "react";

export function TopBar({ crumbs, children }: { crumbs: string[]; children?: ReactNode }) {
  return (
    <div className="flex h-14 shrink-0 items-center justify-between gap-4 border-b border-line bg-white px-6">
      <p className="truncate text-sm text-ink-3">
        {crumbs.map((crumb, index) => (
          <span key={crumb}>
            {index > 0 && <span className="px-1.5">/</span>}
            <span className={index === crumbs.length - 1 ? "font-medium text-ink" : ""}>
              {crumb}
            </span>
          </span>
        ))}
      </p>
      <div className="flex shrink-0 items-center gap-2">{children}</div>
    </div>
  );
}
