import type { BoardTicket, MeetingEvent, Rule } from "@/api/types.ts";
import { Notice } from "@/components/Notice.tsx";
import { Board } from "@/screens/meeting/components/Board.tsx";
import { ItemCard } from "@/screens/meeting/components/ItemCard.tsx";
import { failureOf, type Item, noticesOf } from "@/screens/meeting/items.ts";

interface KangarooFeedProps {
  events: MeetingEvent[];
  items: Item[];
  /** The team board, for a blank-board meeting; null otherwise. */
  tickets: BoardTicket[] | null;
  rules: Rule[];
  onDecided: () => void;
}

/** What Kangaroo has caught and asked about so far. */
export function KangarooFeed({ events, items, tickets, rules, onDecided }: KangarooFeedProps) {
  const failure = failureOf(events);

  return (
    <section className="min-h-0 overflow-y-auto bg-cream/50 p-6">
      <h2 className="mb-3 text-xs font-medium text-ink-3">Kangaroo</h2>
      {tickets && <Board tickets={tickets} />}
      {failure !== null && <Notice tone="error">{failure}</Notice>}
      {noticesOf(events).map((message) => (
        <div key={message} className="mb-3">
          <Notice>{message}</Notice>
        </div>
      ))}
      {items.length === 0 && failure === null && (
        <p className="text-[13px] text-ink-3">Listening for actions…</p>
      )}
      <ul className="space-y-3">
        {items.map((item) => (
          <ItemCard key={item.caseId} item={item} rules={rules} onDecided={onDecided} />
        ))}
      </ul>
    </section>
  );
}
