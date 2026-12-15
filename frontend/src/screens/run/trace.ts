import type { Json } from "@/api/types.ts";

export const EASE = [0.22, 1, 0.36, 1] as const;

export const FLAG_TEXT = new Map([
  ["possible_injection", "Possible prompt injection in the transcript or evidence"],
  ["approver_is_proposer", "An approver is also a proposer of this action"],
  ["agent_error", "An agent failed during this run"],
  ["evidence_incomplete", "Required evidence was still missing when evidence gathering ended"],
  ["precedents_unavailable", "Past decisions couldn't be searched for this run"],
  ["prohibited_request", "Prohibited request (merge, close, delete or permission change)"],
]);

/** Guards report a possible injection as `true` or as the list of suspect passages. */
export function isFlagged(payload: { [key: string]: Json }): boolean {
  const flag = payload.possible_injection;

  return flag === true || (Array.isArray(flag) && flag.length > 0);
}
