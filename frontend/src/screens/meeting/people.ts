import { type Participant, type Role, ROLES } from "@/api/types.ts";
import { readReviewer } from "@/components/review/reviewer.ts";

const PEOPLE_KEY = "kangaroo.people";
const AUTO_KEY = "kangaroo.autoAsk";

export function isRole(value: string): value is Role {
  return ROLES.some((role) => role === value);
}

/** Saved one person per line, as name|role|owns. */
export function readPeople(): Participant[] {
  const saved = (localStorage.getItem(PEOPLE_KEY) ?? "").split("\n").flatMap((line) => {
    const [name = "", role = "", owns = ""] = line.split("|");

    return name && isRole(role) ? [{ name, role, owns }] : [];
  });

  const me = readReviewer();

  return saved.length > 0 ? saved : me ? [{ name: me, role: "engineer", owns: "" }] : [];
}

export function writePeople(people: Participant[]) {
  localStorage.setItem(
    PEOPLE_KEY,
    people.map((person) => `${person.name}|${person.role}|${person.owns}`).join("\n"),
  );
}

export function readAutoAsk(): boolean {
  return localStorage.getItem(AUTO_KEY) !== "off";
}

export function writeAutoAsk(on: boolean) {
  localStorage.setItem(AUTO_KEY, on ? "on" : "off");
}

/** For a tooltip: `engineer, owns billing`. */
export function describe(person: Participant): string {
  return person.owns ? `${person.role}, owns ${person.owns}` : person.role;
}

/** For the name button: `engineer · billing`. */
export function roleTag(person: Participant): string {
  return person.owns ? `${person.role} · ${person.owns}` : person.role;
}
