import type { Rule } from "@/api/types.ts";

export function TierSection({ tier, rules }: { tier: string; rules: Rule[] }) {
  return (
    <section>
      <h2 className="text-xs font-medium text-ink-3">{tier}</h2>
      <div className="mt-3 space-y-4">
        {rules.map((rule) => (
          <div key={rule.id} id={rule.id} className="scroll-mt-6">
            <p className="text-sm font-medium">
              <span className="mr-2 font-mono text-[12px] text-ink-3">{rule.id}</span>
              {rule.name}
            </p>
            <p className="mt-1 text-[13px] leading-relaxed text-ink-2">{rule.text}</p>
          </div>
        ))}
      </div>
    </section>
  );
}
