import { useEffect } from "react";

import type { TraceRecord } from "@/api/types.ts";
import { type AgentActivity, IDLE } from "@/agentActivity.ts";

/** Tell the sidebar which agents this run has reached; idle once the screen closes. */
export function useReportActivity(
  evaluationId: string | null,
  trace: TraceRecord[],
  running: boolean,
  onActivity: (activity: AgentActivity) => void,
) {
  useEffect(() => {
    const visited = new Set(trace.map((record) => record.event.node));
    const active = trace.at(-1)?.event.node ?? null;
    onActivity(evaluationId ? { running, visited, active } : IDLE);
  }, [trace, running, evaluationId, onActivity]);

  useEffect(() => () => onActivity(IDLE), [onActivity]);
}
