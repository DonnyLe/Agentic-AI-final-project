import type { TierInfo } from "@/api/types.ts";

interface TierCardProps {
  /** The policy's row for the tier; null for "No violation", undefined while loading. */
  tier: TierInfo | null | undefined;
  /** Anchor to the chip's right edge, so the last chips' cards stay inside the panel. */
  alignRight: boolean;
}

/** The tier's overview from the policy table, shown while its chip is hovered or focused. */
export function TierCard({ tier, alignRight }: TierCardProps) {
  if (tier === undefined) {
    return null;
  }

  return (
    <div
      role="tooltip"
      className={`pointer-events-none invisible absolute top-full z-20 mt-1.5 w-64 rounded-lg border border-line bg-white p-3 text-left opacity-0 shadow-lg transition-opacity group-focus-within:visible group-focus-within:opacity-100 group-hover:visible group-hover:opacity-100 ${
        alignRight ? "right-0" : "left-0"
      }`}
    >
      {tier === null ? (
        <>
          <p className="text-xs font-medium text-ink">No violation</p>
          <p className="mt-1 text-[11.5px] leading-snug text-ink-2">
            The case breaks no policy rule.
          </p>
        </>
      ) : (
        <>
          <p className="text-xs font-medium text-ink">
            {tier.id} · {tier.name}
          </p>
          <dl className="mt-1.5 space-y-1.5 text-[11.5px] leading-snug">
            <div>
              <dt className="text-ink-3">Default action</dt>
              <dd className="text-ink-2">{tier.default_action}</dd>
            </div>
            <div>
              <dt className="text-ink-3">Reviewer approval</dt>
              <dd className="text-ink-2">{tier.approval}</dd>
            </div>
          </dl>
        </>
      )}
    </div>
  );
}
