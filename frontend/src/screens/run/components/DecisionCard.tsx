import { motion } from "motion/react";

import type { Evaluation, Review, Rule, SimulatedAction, TraceRecord } from "@/api/types.ts";
import { EvidenceList } from "@/components/review/EvidenceList.tsx";
import { allFindings } from "@/components/review/findings.ts";
import { PastDecisions } from "@/components/review/PastDecisions.tsx";
import { ProposedActionCard } from "@/components/review/ProposedActionCard.tsx";
import { ReviewForm } from "@/components/review/ReviewForm.tsx";
import { ReviewHistory } from "@/components/review/ReviewHistory.tsx";
import { RulesList } from "@/components/review/RulesList.tsx";
import { ReviewBadge } from "@/components/ReviewBadge.tsx";
import { VerdictPill } from "@/components/VerdictPill.tsx";
import { FlagList } from "@/screens/run/components/FlagList.tsx";
import { EASE } from "@/screens/run/trace.ts";

interface DecisionCardProps {
  evaluation: Evaluation;
  label: string;
  trace: TraceRecord[];
  reviews: Review[];
  actions: SimulatedAction[];
  rules: Rule[];
  onReviewed: () => void;
}

/** A completed run's decision, the evidence behind it, and its review. */
export function DecisionCard({
  evaluation,
  label,
  trace,
  reviews,
  actions,
  rules,
  onReviewed,
}: DecisionCardProps) {
  const byId = new Map(rules.map((rule) => [rule.id, rule]));

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: EASE }}
      className="flex min-h-[440px] flex-1 flex-col p-5"
    >
      <div className="flex items-center justify-between gap-2">
        <p className="text-sm font-medium">Decision</p>
        <div className="flex items-center gap-1.5">
          <VerdictPill label={label} />
          <ReviewBadge status={evaluation.review_status} />
        </div>
      </div>
      {evaluation.golden_match !== null && (
        <p className={`mt-2 text-xs ${evaluation.golden_match ? "text-ok" : "text-bad"}`}>
          {evaluation.golden_match ? "Matches" : "Doesn't match"} the golden label
          {evaluation.golden_label ? ` (${evaluation.golden_label})` : ""}
        </p>
      )}
      <ProposedActionCard evaluation={evaluation} />
      <p className="mt-4 text-[13px] leading-relaxed text-ink-2">{evaluation.rationale}</p>
      {evaluation.review_status === "pending" && (
        <div className="mt-5 border-y border-line py-4">
          <p className="mb-2 text-sm font-medium">Decision needed</p>
          <ReviewForm evaluation={evaluation} rules={rules} onSaved={onReviewed} />
        </div>
      )}
      <RulesList ids={evaluation.rule_ids} rules={byId} />
      <EvidenceList
        findings={allFindings(trace)}
        refs={[...evaluation.cited_segment_ids, ...evaluation.evidence_refs]}
      />
      <FlagList flags={evaluation.flags} />
      <div className="mt-5 border-t border-line pt-4">
        <ReviewHistory reviews={reviews} actions={actions} />
        {evaluation.review_status !== "pending" && (
          <p className="text-xs text-ink-3">
            {evaluation.review_status === "not_required"
              ? "Closed without a reviewer: T1 notes and refusal logs need no approval."
              : "Reviewed. The decision is saved for similar cases."}
          </p>
        )}
      </div>
      <PastDecisions precedents={evaluation.precedents} />
    </motion.div>
  );
}
