import { useState } from "react";

import type { Rule } from "@/api/types.ts";

export const TIERS = ["none", "T1", "T2", "T3", "T4"] as const;

export type OutcomeTier = (typeof TIERS)[number];

export interface OutcomeChoice {
  tier: OutcomeTier;
  /** Picks a tier and clears the rules chosen for the previous one. */
  chooseTier: (tier: OutcomeTier) => void;
  chosen: ReadonlySet<string>;
  toggle: (ruleId: string) => void;
  tierRules: Rule[];
  /** The outcome label, e.g. `none` or `T2 R2.1 R2.3`. */
  outcome: string;
  /** A violation needs at least one rule. */
  ready: boolean;
}

/** The reviewer's own outcome: a tier and the rules it breaks. */
export function useOutcome(rules: Rule[]): OutcomeChoice {
  const [tier, setTier] = useState<OutcomeTier>("none");
  const [chosen, setChosen] = useState<ReadonlySet<string>>(new Set());

  const chooseTier = (next: OutcomeTier) => {
    setTier(next);
    setChosen(new Set());
  };

  const toggle = (id: string) => {
    const next = new Set(chosen);

    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
    }

    setChosen(next);
  };

  return {
    tier,
    chooseTier,
    chosen,
    toggle,
    tierRules: rules.filter((rule) => rule.tier === tier),
    outcome: tier === "none" ? "none" : [tier, ...[...chosen].sort()].join(" "),
    ready: tier === "none" || chosen.size > 0,
  };
}
