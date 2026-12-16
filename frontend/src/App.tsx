import { useCallback, useEffect, useState } from "react";

import { type AgentActivity, IDLE } from "@/agentActivity.ts";
import { api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import type { Json } from "@/api/types.ts";
import { Sidebar } from "@/components/sidebar/Sidebar.tsx";
import { TokenGate } from "@/components/TokenGate.tsx";
import { useRoute } from "@/route.ts";
import { CasesScreen } from "@/screens/cases/CasesScreen.tsx";
import { MeetingScreen } from "@/screens/meeting/MeetingScreen.tsx";
import type { Meeting } from "@/screens/meeting/room.ts";
import { PolicyScreen } from "@/screens/policy/PolicyScreen.tsx";
import { CaseRoute } from "@/screens/run/CaseRoute.tsx";
import { RunRoute } from "@/screens/run/RunRoute.tsx";
import { RunsScreen } from "@/screens/runs/RunsScreen.tsx";

function modelLabel(models: { [role: string]: Json } | undefined): string {
  const names = [...new Set(Object.values(models ?? {}).map(String))];

  return names.map((name) => name.replace(/^.*\//, "").replace(/:free$/, "")).join(", ") || "—";
}

export function App() {
  const route = useRoute();
  const [activity, setActivity] = useState<AgentActivity>(IDLE);
  const onActivity = useCallback((next: AgentActivity) => setActivity(next), []);
  // Kept here, not in the meeting room, so visiting another screen does not lose the meeting.
  const [meeting, setMeeting] = useState<Meeting | null>(null);

  // Refetch the lists whenever the screen changes, so new runs show up.
  const listKey = route.screen === "run" || route.screen === "case" ? "detail" : route.screen;
  const cases = useApi(`cases:${listKey}`, api.cases);
  const runs = useApi(`runs:${listKey}`, () => api.evaluations());
  const policy = useApi("policy", api.policy);

  const { reload: reloadRuns } = runs;
  const { reload: reloadCases } = cases;

  // When a run finishes, refresh the counts and latest labels.
  useEffect(() => {
    if (!activity.running) {
      reloadRuns();
      reloadCases();
    }
  }, [activity.running, reloadRuns, reloadCases]);

  if (policy.error?.status === 401) {
    return <TokenGate />;
  }

  return (
    <div className="flex h-screen overflow-hidden">
      <Sidebar
        route={route}
        caseCount={cases.data?.length}
        pendingCount={runs.data?.filter((run) => run.review_status === "pending").length}
        activity={activity}
        model={modelLabel(runs.data?.[0]?.models)}
        policyVersion={policy.data ? `v${policy.data.version}` : "—"}
      />
      <main className="flex min-w-0 flex-1 flex-col">
        {route.screen === "cases" && (
          <CasesScreen cases={cases.data} error={cases.error?.message ?? ""} />
        )}
        {route.screen === "case" && (
          <CaseRoute key={route.caseId} caseId={route.caseId} onActivity={onActivity} />
        )}
        {route.screen === "runs" && (
          <RunsScreen runs={runs.data} error={runs.error?.message ?? ""} />
        )}
        {route.screen === "run" && (
          <RunRoute
            key={route.evaluationId}
            evaluationId={route.evaluationId}
            onActivity={onActivity}
          />
        )}
        {route.screen === "meeting" && (
          <MeetingScreen
            meeting={meeting}
            onMeeting={setMeeting}
            cases={cases.data ?? []}
            rules={policy.data?.rules ?? []}
            onDecided={reloadRuns}
            onActivity={onActivity}
          />
        )}
        {route.screen === "policy" && (
          <PolicyScreen policy={policy.data} error={policy.error?.message ?? ""} />
        )}
      </main>
    </div>
  );
}
