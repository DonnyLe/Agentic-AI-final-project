import { useEffect, useRef } from "react";

import type { BoardTicket, MeetingEvent, Rule } from "@/api/types.ts";
import { Notice } from "@/components/Notice.tsx";
import { Board } from "@/screens/meeting/components/Board.tsx";
import { ItemCard } from "@/screens/meeting/components/ItemCard.tsx";
import { ScanStatus } from "@/screens/meeting/components/ScanStatus.tsx";
import {
  failureOf,
  type Item,
  noticesOf,
  reviewingNow,
  scanOf,
  speechEnded,
} from "@/screens/meeting/items.ts";

interface KangarooFeedProps {
  events: MeetingEvent[];
  items: Item[];
  /** The team board, for a blank-board meeting; null otherwise. */
  tickets: BoardTicket[] | null;
  rules: Rule[];
  ended: boolean;
  onDecided: () => void;
}

/** What Kangaroo has caught and asked about so far. */
export function KangarooFeed({
  events,
  items,
  tickets,
  rules,
  ended,
  onDecided,
}: KangarooFeedProps) {
  const failure = failureOf(events);
  const scroller = useRef<HTMLElement>(null);

  const evaluating = items.filter(
    (item) => item.stage === "detected" || item.stage === "checking",
  ).length;

  useEffect(() => {
    const node = scroller.current;

    if (node) {
      node.scrollTo({ top: node.scrollHeight, behavior: "smooth" });
    }
  }, [items.length, evaluating]);

  return (
    <section ref={scroller} className="min-h-0 overflow-y-auto bg-cream/50 p-6">
      <h2 className="mb-3 text-xs font-medium text-ink-3">Kangaroo</h2>
      {tickets && <Board tickets={tickets} />}
      {failure !== null && <Notice tone="error">{failure}</Notice>}
      {noticesOf(events).map((message) => (
        <div key={message} className="mb-3">
          <Notice>{message}</Notice>
        </div>
      ))}
      {failure === null && (
        <div className="mb-3 rounded-xl border border-line bg-white/70 px-4 py-2.5">
          <ScanStatus
            scan={scanOf(events)}
            speechOver={speechEnded(events)}
            reviewing={reviewingNow(events)}
            ended={ended}
          />
        </div>
      )}
      <ul className="space-y-3">
        {items.map((item) => (
          <ItemCard key={item.caseId} item={item} rules={rules} onDecided={onDecided} />
        ))}
      </ul>
    </section>
  );
}
