import type { PolicyView } from "@/api/types.ts";
import { Notice } from "@/components/Notice.tsx";
import { TopBar } from "@/components/TopBar.tsx";
import { TierSection } from "@/screens/policy/components/TierSection.tsx";

export function PolicyScreen({ policy, error }: { policy: PolicyView | null; error: string }) {
  const rules = policy?.rules ?? [];
  const tiers = [...new Set(rules.map((rule) => rule.tier))];

  return (
    <>
      <TopBar crumbs={["Policy", policy ? `v${policy.version}` : ""]} />
      <div className="min-h-0 flex-1 overflow-y-auto bg-white">
        <div className="mx-auto max-w-3xl space-y-8 px-6 py-8">
          {error && <Notice tone="error">{error}</Notice>}
          {tiers.map((tier) => (
            <TierSection
              key={tier}
              tier={tier}
              rules={rules.filter((rule) => rule.tier === tier)}
            />
          ))}
        </div>
      </div>
    </>
  );
}
