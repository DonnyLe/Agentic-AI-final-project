import type { Rule } from "@/api/types.ts";
import { Elapsed } from "@/components/Elapsed.tsx";
import { Spinner } from "@/components/Spinner.tsx";
import { href } from "@/route.ts";
import { PromptCard } from "@/screens/meeting/components/PromptCard.tsx";
import { RunProgress } from "@/screens/meeting/components/RunProgress.tsx";
import type { Item, Stage } from "@/screens/meeting/items.ts";

const STAGE_TEXT: Record<Stage, string> = {
  detected: "Heard an action",
  checking: "Waiting for a free agent…",
  running: "Agents checking policy…",
  prompt: "Needs approval",
  settled: "No approval needed",
  failed: "Check failed",
};

function inProgress(stage: Stage): boolean {
  return stage === "detected" || stage === "checking" || stage === "running";
}

interface ItemCardProps {
  item: Item;
  rules: Rule[];
  onDecided: () => void;
}

export function ItemCard({ item, rules, onDecided }: ItemCardProps) {
  const working = inProgress(item.stage);

  return (
    <li
      className={`rounded-xl border bg-white px-4 py-3 shadow-card ${
        working ? "border-forest/40" : "border-line"
      }`}
    >
      <div className={`flex items-center gap-2 text-xs ${working ? "text-forest" : "text-ink-3"}`}>
        {working && item.stage !== "running" && <Spinner />}
        <span className="font-medium">{STAGE_TEXT[item.stage]}</span>
        {item.stage === "checking" && item.since && <Elapsed since={item.since} />}
        {item.evaluationId && (
          <a
            href={href({ screen: "run", evaluationId: item.evaluationId })}
            className="ml-auto text-ink-3 hover:text-ink-2 hover:underline"
          >
            Open run →
          </a>
        )}
      </div>
      <p className="mt-1 text-[14px] leading-snug font-medium">{item.action}</p>
      {item.stage === "running" && (
        <RunProgress evaluationId={item.evaluationId} since={item.since} />
      )}
      {item.stage === "prompt" && <PromptCard item={item} rules={rules} onDecided={onDecided} />}
      {item.stage === "settled" && (
        <p className="mt-2 text-[13px] text-ink-2">Result: {item.label || "recorded"}.</p>
      )}
      {item.stage === "failed" && <p className="mt-2 text-[13px] text-bad">{item.message}</p>}
    </li>
  );
}
