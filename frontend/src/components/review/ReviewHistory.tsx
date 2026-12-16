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
    <div className="mb-3 space-y-3 text-xs text-ink-3">
      {reviews.map((review) => (
        <p key={review.id} className="flex flex-wrap items-baseline gap-x-1.5">
          <span
            aria-hidden="true"
            className={`size-1.5 shrink-0 translate-y-[-1px] self-center rounded-full ${
              review.decision === "approve" ? "bg-forest" : "bg-bad"
            }`}
          />
          <span className="font-medium text-ink">
            {review.decision === "approve" ? "Approved" : "Rejected"}
          </span>
          <span>by {review.reviewer}</span>
          {review.outcome && <span>· outcome {review.outcome}</span>}
          {review.note && <span className="text-ink-2">· {review.note}</span>}
        </p>
      ))}
      {actions.map((action) => (
        <div key={action.id} className="border-l border-line pl-3">
          <p className="flex flex-wrap items-baseline justify-between gap-x-3 gap-y-0.5">
            <span className="font-mono text-[11px] text-ink-2">{action.operation}</span>
            <span>authorized by {action.authorized_by}</span>
          </p>
          <p className="mt-0.5 text-[13px] leading-snug text-ink">
            {action.title} <ExternalLink action={action} />
          </p>
          {action.operation === "file_ticket" && <TicketFix actionId={action.id} />}
        </div>
      ))}
    </div>
  );
}
