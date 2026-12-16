import type { Evaluation, Review, SimulatedAction } from "@/api/types.ts";
import { ExternalLink } from "@/components/ExternalLink.tsx";

/** One line for a run that's been decided: by whom, why, and the real record it made. */
export function DecidedSummary({
  evaluation,
  review,
  actions = [],
}: {
  evaluation: Evaluation;
  review: Review | undefined;
  actions?: SimulatedAction[];
}) {
  return (
    <div className="mt-3 space-y-1 text-[13px] text-ink-2">
      <p>
        {evaluation.review_status === "approved" ? "Approved" : "Rejected"}
        {review && ` by ${review.reviewer}`}
        {review?.note && `: ${review.note}`}
      </p>
      {actions
        .filter((action) => action.external_url)
        .map((action) => (
          <p key={action.id} className="text-ok">
            <ExternalLink action={action} />
          </p>
        ))}
    </div>
  );
}
