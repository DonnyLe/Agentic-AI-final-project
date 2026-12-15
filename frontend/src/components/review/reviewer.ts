import { readStored, writeStored } from "@/lib/storage.ts";

const REVIEWER_KEY = "kangaroo.reviewer";

export function readReviewer(): string {
  return readStored(REVIEWER_KEY);
}

export function rememberReviewer(name: string) {
  writeStored(REVIEWER_KEY, name);
}
