import type { Rule } from "@/api/types.ts";
import { Section } from "@/components/review/components/Section.tsx";

export function RulesList({ ids, rules }: { ids: string[]; rules: ReadonlyMap<string, Rule> }) {
  if (ids.length === 0) {
    return null;
  }

  return (
    <Section title="Rules">
      <ul className="space-y-1 text-[13px] text-ink-2">
        {ids.map((id) => (
          <li key={id}>
            <span className="font-mono text-[12px] text-ink">{id}</span> {rules.get(id)?.name ?? ""}
          </li>
        ))}
      </ul>
    </Section>
  );
}
