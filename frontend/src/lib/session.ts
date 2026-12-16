import { readStored, writeStored } from "@/lib/storage.ts";

/**
 * A mock sign-in: the name is kept in this browser only and proves nothing.
 * It fills in the reviewer name and picks whose precedent memory runs use.
 */
const NAME_KEY = "kangaroo.reviewer";
const USER_KEY = "kangaroo.userId";
const COLOR_KEY = "kangaroo.avatarColor";

/** The colors the profile menu offers for the avatar; the first is the default. */
export const AVATAR_COLORS = [
  { name: "Forest", value: "#0f4d3a" },
  { name: "Rust", value: "#b23a1e" },
  { name: "Ochre", value: "#8a6110" },
  { name: "Harbor", value: "#1e4e8c" },
  { name: "Plum", value: "#6b3fa0" },
  { name: "Slate", value: "#4b5563" },
] as const;

/** The signed-in name, or blank. */
export function readSessionName(): string {
  return readStored(NAME_KEY);
}

/** The X-User-Id header value; blank means the server's default user. */
export function readSessionUserId(): string {
  return readStored(USER_KEY);
}

/** The avatar color picked in the profile menu, or the default. */
export function readSessionColor(): string {
  return readStored(COLOR_KEY) || AVATAR_COLORS[0].value;
}

export function saveSessionColor(color: string) {
  writeStored(COLOR_KEY, color);
}

/** `Ana María` → `ana-mar-a`, within the server's `[A-Za-z0-9._@-]{1,64}`. */
export function userIdFor(name: string): string {
  const slug = name
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9._@-]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);

  if (slug) {
    return slug;
  }

  // A name with no Latin letters or digits: spell its characters in base 36.
  const coded = [...name.trim()].map((char) => (char.codePointAt(0) ?? 0).toString(36)).join("");

  return coded ? `user-${coded}`.slice(0, 64) : "";
}

/** Saves the name and reloads, so every screen refetches as the new user. */
export function signIn(name: string) {
  writeStored(NAME_KEY, name.trim());
  writeStored(USER_KEY, userIdFor(name));
  window.location.reload();
}

export function signOut() {
  writeStored(NAME_KEY, "");
  writeStored(USER_KEY, "");
  window.location.reload();
}
