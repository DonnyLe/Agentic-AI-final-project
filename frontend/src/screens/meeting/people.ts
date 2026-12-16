import { type Participant, type Role, ROLES } from "@/api/types.ts";
import { readReviewer } from "@/components/review/reviewer.ts";

const PEOPLE_KEY = "kangaroo.people";
const AUTO_KEY = "kangaroo.autoAsk";

export function isRole(value: string): value is Role {
  return ROLES.some((role) => role === value);
}

/** Saved one person per line, as name|role|owns|email (older lines have no email). */
export function readPeople(): Participant[] {
  const saved = (localStorage.getItem(PEOPLE_KEY) ?? "").split("\n").flatMap((line) => {
    const [name = "", role = "", owns = "", email = ""] = line.split("|");

    return name && isRole(role) ? [{ name, role, owns, email }] : [];
  });

  const me = readReviewer();

  return saved.length > 0 ? saved : me ? [{ name: me, role: "engineer", owns: "", email: "" }] : [];
}

/** Loose on purpose: the server checks it properly. */
export function looksLikeEmail(text: string): boolean {
  return /^[^@\s|]+@[^@\s|]+\.[^@\s|]+$/.test(text);
}

export function writePeople(people: Participant[]) {
  localStorage.setItem(
    PEOPLE_KEY,
    people
      .map((person) => `${person.name}|${person.role}|${person.owns}|${person.email}`)
      .join("\n"),
  );
}

export function readAutoAsk(): boolean {
  return localStorage.getItem(AUTO_KEY) !== "off";
}

export function writeAutoAsk(on: boolean) {
  localStorage.setItem(AUTO_KEY, on ? "on" : "off");
}

/** For a tooltip: `engineer, owns billing, maya@team.com`. */
export function describe(person: Participant): string {
  const role = person.owns ? `${person.role}, owns ${person.owns}` : person.role;

  return person.email ? `${role}, ${person.email}` : role;
}

/** For the name button: `engineer · billing`. */
export function roleTag(person: Participant): string {
  return person.owns ? `${person.role} · ${person.owns}` : person.role;
}
