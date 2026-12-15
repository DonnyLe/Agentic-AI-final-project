import type { Evaluation } from "@/api/types.ts";

/** How long the run took, e.g. `12.3s`; empty while it hasn't finished. */
export function seconds(evaluation: Evaluation): string {
  if (!evaluation.finished_at) {
    return "";
  }

  const ms = Date.parse(evaluation.finished_at) - Date.parse(evaluation.created_at);

  return `${(ms / 1000).toFixed(1)}s`;
}

export function formatDate(value: string | null): string {
  if (!value) {
    return "date unknown";
  }

  return new Date(`${value}T00:00:00`).toLocaleDateString(undefined, {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}
