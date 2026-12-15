import type { Rule } from "@/api/types.ts";
import { PromptCard } from "@/screens/meeting/components/PromptCard.tsx";
import type { Item, Stage } from "@/screens/meeting/items.ts";

const STAGE_TEXT: Record<Stage, string> = {
  detected: "Heard an action",
  checking: "Checking policy…",
  prompt: "Needs approval",
  settled: "No approval needed",
  failed: "Check failed",
};

interface ItemCardProps {
  item: Item;
  rules: Rule[];
  onDecided: () => void;
}

export function ItemCard({ item, rules, onDecided }: ItemCardProps) {
  return (
    <li className="rounded-xl border border-line bg-white px-4 py-3 shadow-card">
      <p className="text-xs font-medium text-ink-3">{STAGE_TEXT[item.stage]}</p>
      <p className="mt-1 text-[14px] leading-snug font-medium">{item.action}</p>
      {item.stage === "prompt" && <PromptCard item={item} rules={rules} onDecided={onDecided} />}
      {item.stage === "settled" && (
        <p className="mt-2 text-[13px] text-ink-2">Result: {item.label || "recorded"}.</p>
      )}
      {item.stage === "failed" && <p className="mt-2 text-[13px] text-bad">{item.message}</p>}
    </li>
  );
}
