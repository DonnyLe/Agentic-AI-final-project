import type { SimulatedAction } from "@/api/types.ts";

/** "Open in Google Calendar →" for an action that made a real record; nothing otherwise. */
export function ExternalLink({ action }: { action: SimulatedAction }) {
  if (!action.external_url) {
    return null;
  }

  return (
    <a
      href={action.external_url}
      target="_blank"
      rel="noreferrer"
      className="font-medium underline-offset-2 hover:underline"
    >
      Open in Google Calendar →
    </a>
  );
}
