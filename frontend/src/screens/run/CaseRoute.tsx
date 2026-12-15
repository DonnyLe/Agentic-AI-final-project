import { api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import type { AgentActivity } from "@/agentActivity.ts";
import { RunScreen } from "@/screens/run/RunScreen.tsx";

interface CaseRouteProps {
  caseId: string;
  onActivity: (activity: AgentActivity) => void;
}

/** A case's page shows its latest run, if it has one. */
export function CaseRoute({ caseId, onActivity }: CaseRouteProps) {
  const runs = useApi(`evaluations:${caseId}`, () => api.evaluations(caseId));

  if (runs.data === null && !runs.error) {
    return null;
  }

  return <RunScreen caseId={caseId} initial={runs.data?.[0] ?? null} onActivity={onActivity} />;
}
