import type { BoardTicket } from "@/api/types.ts";
import { TicketFix } from "@/components/tickets/TicketFix.tsx";

/** The tickets filed so far in a blank-board meeting. */
export function Board({ tickets }: { tickets: BoardTicket[] }) {
  return (
    <div className="mb-4 rounded-xl border border-line bg-white px-4 py-3">
      <h3 className="text-xs font-medium text-ink-3">Team board</h3>
      {tickets.length === 0 ? (
        <p className="mt-1 text-[13px] text-ink-3">No tickets yet. Propose one out loud.</p>
      ) : (
        <ul className="mt-2 space-y-2">
          {tickets.map((ticket) => (
            <li key={ticket.id} className="text-[13px] leading-snug">
              <span className="font-mono text-xs text-ink-3">{ticket.id}</span>{" "}
              <span className="font-medium">{ticket.title}</span>
              <span className="text-ink-3"> · approved by {ticket.filed_by_approval_of}</span>
              <TicketFix actionId={ticket.action_id} />
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
