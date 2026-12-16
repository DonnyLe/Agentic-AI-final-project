export const AGENT_STEPS = [
  "intake",
  "precedents",
  "supervisor",
  "evidence",
  "adjudicator",
  "guards",
  "action",
] as const;

/** What the open run is doing, shown in the sidebar's agent panel. */
export interface AgentActivity {
  running: boolean;
  visited: ReadonlySet<string>;
  active: string | null;
  /** A short note on what is going on, e.g. "2 checks · reading transcript". */
  detail?: string;
}

export const IDLE: AgentActivity = { running: false, visited: new Set(), active: null };
