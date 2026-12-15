import type { ReactNode } from "react";

export function Notice({
  tone = "info",
  children,
}: {
  tone?: "info" | "error";
  children: ReactNode;
}) {
  const colors =
    tone === "error" ? "border-bad/30 bg-bad-bg text-bad" : "border-line bg-cream text-ink-2";

  return <div className={`rounded-lg border px-3 py-2 text-[13px] ${colors}`}>{children}</div>;
}
