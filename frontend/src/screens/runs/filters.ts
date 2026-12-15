import type { Evaluation } from "@/api/types.ts";

export const FILTERS = ["Waiting for reviewer", "Reviewed", "All"] as const;

export type Filter = (typeof FILTERS)[number];

export function keep(run: Evaluation, filter: Filter): boolean {
  switch (filter) {
    case "Waiting for reviewer":
      return run.status === "completed" && run.review_status === "pending";
    case "Reviewed":
      return run.review_status === "approved" || run.review_status === "rejected";
    default:
      return true;
  }
}

export function when(value: string): string {
  return new Date(value).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}
