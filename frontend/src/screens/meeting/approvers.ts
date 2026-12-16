import type { Approvers } from "@/api/types.ts";

function samePerson(a: string, b: string): boolean {
  const key = (name: string) => name.toLowerCase().split(/\s+/).filter(Boolean).join(" ");

  return key(a) === key(b);
}

/** Of `people`, those `approvers` lets decide. */
export function eligibleAmong(approvers: Approvers, people: string[]): string[] {
  return people.filter(
    (person) =>
      person.trim() &&
      !approvers.proposers.some((proposer) => samePerson(proposer, person)) &&
      (approvers.names === null || approvers.names.some((name) => samePerson(name, person))),
  );
}

/**
 * Whoever held their name button while answering; with only one person on the call who may
 * decide, it's them.
 */
export function pickDecider(
  approvers: Approvers,
  onCall: string[],
  held: string | null,
): string | undefined {
  const pool = eligibleAmong(approvers, onCall);

  return held ?? (pool.length === 1 ? pool[0] : undefined);
}

/** False only when the policy names approvers and none of them is here. */
export function someoneCanDecide(approvers: Approvers): boolean {
  return approvers.names?.length !== 0;
}

/** Who may decide, in words, for the card. */
export function whoMayDecide(approvers: Approvers): string {
  if (approvers.names === null) {
    const proposers = approvers.proposers.join(" and ");

    return proposers ? `Anyone except ${proposers} can decide.` : "Anyone can decide.";
  }

  if (approvers.names.length === 0) {
    return `No one here can decide this. It needs ${approvers.rule}.`;
  }

  return `Can decide: ${approvers.names.join(", ")} (${approvers.rule}).`;
}

/**
 * The name to start the card's name boxes with: the saved name if that person may decide,
 * otherwise the only person who may, otherwise nobody.
 */
export function suggestedDecider(approvers: Approvers, people: string[], saved: string): string {
  const pool = eligibleAmong(approvers, approvers.names ?? people);
  const remembered = pool.find((person) => samePerson(person, saved));

  return remembered ?? (pool.length === 1 ? (pool[0] ?? "") : "");
}
