import { useEffect } from "react";

import { type AgentActivity, IDLE } from "@/agentActivity.ts";
import { useRunStream } from "@/api/hooks.ts";
import type { Item, Scan } from "@/screens/meeting/items.ts";

function plural(count: number, word: string): string {
  return `${count} ${word}${count === 1 ? "" : "s"}`;
}

/** What the meeting's agents are doing, in words, or "" when nothing is. */
export function activityDetail(items: Item[], scan: Scan): string {
  const running = items.filter((item) => item.stage === "running").length;
  const waiting = items.filter((item) => item.stage === "checking").length;

  const parts = [
    running ? `${plural(running, "check")} running` : "",
    waiting ? `${waiting} waiting` : "",
    scan.state === "reading" ? "reading transcript" : "",
  ];

  return parts.filter(Boolean).join(" · ");
}

/** Tell the sidebar what the meeting's agents are doing; its steps follow the newest check. */
export function useMeetingActivity(
  items: Item[],
  scan: Scan,
  onActivity: (activity: AgentActivity) => void,
) {
  const newest = items.findLast((item) => item.stage === "running")?.evaluationId ?? null;
  const { trace } = useRunStream(newest);
  const detail = activityDetail(items, scan);
  const nodes = trace.map((record) => record.event.node).join(",");

  useEffect(() => {
    const visited = new Set(nodes ? nodes.split(",") : []);
    const active = nodes ? (nodes.split(",").at(-1) ?? null) : null;
    onActivity(detail ? { running: true, visited, active, detail } : IDLE);
  }, [nodes, detail, onActivity]);

  useEffect(() => () => onActivity(IDLE), [onActivity]);
}
