import type { PushToTalk } from "@/hooks/usePushToTalk.ts";

/** The line under the talk buttons: who has the floor, or how to take it. */
export function liveStatus(paused: boolean, answering: string | null, ptt: PushToTalk): string {
  if (paused) {
    return answering
      ? `${answering} is answering Kangaroo.`
      : "On the approval call: whoever answers, hold your name button while you talk.";
  }

  if (ptt.talking) {
    return `${ptt.talking}: ${ptt.interim || "…"}`;
  }

  return ptt.busy
    ? "Finishing the last line…"
    : "Hold your name (or its number key) while you talk.";
}
