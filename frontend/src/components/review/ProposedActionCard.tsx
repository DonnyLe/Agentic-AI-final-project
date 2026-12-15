import type { Evaluation } from "@/api/types.ts";
import { Section } from "@/components/review/components/Section.tsx";

export function ProposedActionCard({ evaluation }: { evaluation: Evaluation }) {
  const action = evaluation.proposed_action;

  if (!action) {
    return null;
  }

  return (
    <Section title="Proposed action">
      <p className="text-[16px] leading-snug font-medium tracking-[-0.01em]">{action.summary}</p>
      {action.draft && (
        <div className="mt-2.5 rounded-lg border border-line bg-white px-3 py-2">
          <p className="font-mono text-[11px] text-ink-3">{action.operation}</p>
          <p className="mt-0.5 text-[13px] font-medium">{action.draft.title}</p>
          <p className="mt-1 text-[12.5px] whitespace-pre-wrap text-ink-2">{action.draft.body}</p>
        </div>
      )}
      <p className="mt-2 text-xs text-ink-3">
        {action.requires_approval
          ? `Needs approval from ${action.approver || "a reviewer"}.`
          : "Runs without approval (internal record only)."}
        {evaluation.proposers.length > 0 && ` Proposed by ${evaluation.proposers.join(", ")}.`}
      </p>
    </Section>
  );
}
