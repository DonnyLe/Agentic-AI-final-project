import { api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import type { AgentActivity } from "@/agentActivity.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { RunScreen } from "@/screens/run/RunScreen.tsx";

interface RunRouteProps {
  evaluationId: string;
  onActivity: (activity: AgentActivity) => void;
}

/** A run's page needs its case ID before it can show the transcript. */
export function RunRoute({ evaluationId, onActivity }: RunRouteProps) {
  const run = useApi(`run:${evaluationId}`, () => api.run(evaluationId));

  if (run.error) {
    return <ErrorBanner message={run.error.message} />;
  }

  if (!run.data) {
    return null;
  }

  return (
    <RunScreen
      key={evaluationId}
      caseId={run.data.evaluation.case_id}
      initial={run.data.evaluation}
      onActivity={onActivity}
    />
  );
}
