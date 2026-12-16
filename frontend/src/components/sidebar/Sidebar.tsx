import type { AgentActivity } from "@/agentActivity.ts";
import { Logo } from "@/components/Logo.tsx";
import { AgentPanel } from "@/components/sidebar/components/AgentPanel.tsx";
import { NavLinks } from "@/components/sidebar/components/NavLinks.tsx";
import { SessionButton } from "@/components/sidebar/components/SessionButton.tsx";
import { SetupInfo } from "@/components/sidebar/components/SetupInfo.tsx";
import { href, type Route } from "@/route.ts";

interface SidebarProps {
  route: Route;
  caseCount: number | undefined;
  /** Runs waiting for a reviewer. */
  pendingCount: number | undefined;
  activity: AgentActivity;
  model: string;
  policyVersion: string;
}

export function Sidebar({
  route,
  caseCount,
  pendingCount,
  activity,
  model,
  policyVersion,
}: SidebarProps) {
  return (
    <aside className="flex h-screen w-[248px] shrink-0 flex-col border-r border-line bg-cream px-3 py-4">
      <a href={href({ screen: "cases" })} className="px-2">
        <Logo />
      </a>
      <NavLinks route={route} caseCount={caseCount} pendingCount={pendingCount} />
      <div className="mt-auto space-y-3">
        <AgentPanel activity={activity} />
        <SetupInfo model={model} policyVersion={policyVersion} />
        <div className="border-t border-line pt-3">
          <SessionButton />
        </div>
      </div>
    </aside>
  );
}
