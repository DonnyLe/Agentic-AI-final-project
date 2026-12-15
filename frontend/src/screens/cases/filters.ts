import type { CaseSummary } from "@/api/types.ts";

export const FILTERS = ["All", "Golden", "Run", "Not run"] as const;

export type Filter = (typeof FILTERS)[number];

export function keep(item: CaseSummary, filter: Filter): boolean {
  switch (filter) {
    case "Golden":
      return item.golden_label !== null;
    case "Run":
      return item.last_label !== null;
    case "Not run":
      return item.last_label === null;
    default:
      return true;
  }
}

/** `needle` is already lowercased; an empty one matches everything. */
export function matchesQuery(item: CaseSummary, needle: string): boolean {
  return (
    !needle ||
    item.id.toLowerCase().includes(needle) ||
    item.candidate_action.toLowerCase().includes(needle) ||
    item.meeting_type.toLowerCase().includes(needle)
  );
}
