import { api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import type { TierInfo } from "@/api/types.ts";
import { TierCard } from "@/components/review/components/TierCard.tsx";
import { type OutcomeChoice, TIERS } from "@/components/review/useOutcome.ts";

interface OutcomePickerProps {
  /** The agents didn't settle the case, so there's nothing to approve. */
  held: boolean;
  choice: OutcomeChoice;
  saving: boolean;
  /** Why the outcome can't be saved yet, shown once the reviewer tries; blank hides it. */
  missing: string;
  onSave: () => void;
}

/** Choose the correct outcome instead of the proposal, and save it. */
export function OutcomePicker({ held, choice, saving, missing, onSave }: OutcomePickerProps) {
  const policy = useApi("policy", api.policy);
  const tiers = new Map<string, TierInfo>(policy.data?.tiers.map((tier) => [tier.id, tier]));

  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <p className="text-xs font-medium text-ink-2">
        {held ? "Choose the outcome" : "Or reject and choose another outcome"}
      </p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {TIERS.map((option, index) => (
          <span key={option} className="group relative">
            <button
              type="button"
              onClick={() => choice.chooseTier(option)}
              className={`rounded-full border px-2.5 py-0.5 text-xs ${
                option === choice.tier
                  ? "border-ink bg-ink text-cream"
                  : "border-line bg-white text-ink-2 hover:border-ink-3"
              }`}
            >
              {option === "none" ? "No violation" : option}
            </button>
            <TierCard
              tier={option === "none" ? null : tiers.get(option)}
              alignRight={index >= TIERS.length - 2}
            />
          </span>
        ))}
      </div>
      {choice.tierRules.length > 0 && (
        <div className="mt-2 space-y-1">
          {choice.tierRules.map((rule) => (
            <label key={rule.id} className="flex items-center gap-2 text-[12.5px] text-ink-2">
              <input
                type="checkbox"
                checked={choice.chosen.has(rule.id)}
                onChange={() => choice.toggle(rule.id)}
              />
              <span className="font-mono text-[11.5px]">{rule.id}</span> {rule.name}
            </label>
          ))}
        </div>
      )}
      <button
        type="button"
        onClick={onSave}
        disabled={saving}
        className="mt-3 w-full rounded-lg border border-line bg-white py-2 text-sm font-medium text-ink-2 hover:border-bad/40 hover:text-bad disabled:opacity-40"
      >
        {held ? `Save outcome: ${choice.outcome}` : `Reject and save outcome: ${choice.outcome}`}
      </button>
      <p className={`mt-1.5 text-[11px] ${missing ? "text-bad" : "text-ink-3"}`}>
        {missing ||
          "The proposed action doesn't run. Your outcome and reason are saved for similar cases."}
      </p>
    </div>
  );
}
