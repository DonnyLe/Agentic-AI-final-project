import type { Evaluation, Review } from "@/api/types.ts";

/** One line for a run that's been decided: by whom, and why. */
export function DecidedSummary({
  evaluation,
  review,
}: {
  evaluation: Evaluation;
  review: Review | undefined;
}) {
  return (
    <p className="mt-3 text-[13px] text-ink-2">
      {evaluation.review_status === "approved" ? "Approved" : "Rejected"}
      {review && ` by ${review.reviewer}`}
      {review?.note && `: ${review.note}`}
    </p>
  );
}
