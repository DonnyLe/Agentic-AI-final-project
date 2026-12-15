import { type OutcomeChoice, TIERS } from "@/components/review/useOutcome.ts";

interface OutcomePickerProps {
  /** The agents didn't settle the case, so there's nothing to approve. */
  held: boolean;
  choice: OutcomeChoice;
  disabled: boolean;
  onSave: () => void;
}

/** Choose the correct outcome instead of the proposal, and save it. */
export function OutcomePicker({ held, choice, disabled, onSave }: OutcomePickerProps) {
  return (
    <div className="rounded-lg border border-line bg-white p-3">
      <p className="text-xs font-medium text-ink-2">
        {held ? "Choose the outcome" : "Or reject and choose another outcome"}
      </p>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {TIERS.map((option) => (
          <button
            key={option}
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
        disabled={disabled}
        className="mt-3 w-full rounded-lg border border-line bg-white py-2 text-sm font-medium text-ink-2 hover:border-bad/40 hover:text-bad disabled:opacity-40"
      >
        {held ? `Save outcome: ${choice.outcome}` : `Reject and save outcome: ${choice.outcome}`}
      </button>
      <p className="mt-1.5 text-[11px] text-ink-3">
        The proposed action doesn't run. Your outcome and reason are saved for similar cases.
      </p>
    </div>
  );
}
