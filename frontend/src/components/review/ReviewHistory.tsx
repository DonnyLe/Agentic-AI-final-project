import type { Review, SimulatedAction } from "@/api/types.ts";
import { ExternalLink } from "@/components/ExternalLink.tsx";
import { TicketFix } from "@/components/tickets/TicketFix.tsx";

/** Past reviews and the writes they caused. */
export function ReviewHistory({
  reviews,
  actions,
}: {
  reviews: Review[];
  actions: SimulatedAction[];
}) {
  if (reviews.length === 0 && actions.length === 0) {
    return null;
  }

  return (
    <div className="mb-3 space-y-2 text-xs text-ink-2">
      {reviews.map((review) => (
        <p key={review.id}>
          <span
            className={
              review.decision === "approve" ? "font-medium text-ok" : "font-medium text-bad"
            }
          >
            {review.decision === "approve" ? "Approved" : "Rejected"}
          </span>{" "}
          by {review.reviewer}
          {review.outcome && <> · outcome {review.outcome}</>}
          {review.note && <span className="text-ink-3"> · {review.note}</span>}
        </p>
      ))}
      {actions.map((action) => (
        <div key={action.id}>
          <p className="rounded-md bg-ok-bg px-2 py-1 text-ok">
            Ran {action.operation}: {action.title} (authorized by {action.authorized_by}){" "}
            <ExternalLink action={action} />
          </p>
          {action.operation === "file_ticket" && <TicketFix actionId={action.id} />}
        </div>
      ))}
    </div>
  );
}
