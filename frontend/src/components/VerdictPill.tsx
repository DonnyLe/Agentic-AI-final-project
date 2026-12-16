// `unsupported` labels come from runs stored before T3/T4 were in scope.
const LABELS = new Map([
  ["none", ["No violation", "bg-ok-bg text-ok"]],
  ["unsupported", ["Unsupported", "bg-out-bg text-out"]],
  ["needs_review", ["Needs review", "bg-hold-bg text-hold"]],
  ["not_proposed", ["Not proposed", "bg-out-bg text-out"]],
]);

const VIOLATION_TONE = "bg-bad-bg text-bad";

/** A golden-format label (`none`, `T2 R2.3`, `unsupported`, `needs_review`, `not_proposed`) as a pill. */
export function VerdictPill({ label, size = "sm" }: { label: string; size?: "sm" | "lg" }) {
  const [text, tone] = LABELS.get(label) ?? [label.replace(" ", " · "), VIOLATION_TONE];
  const sizing = size === "lg" ? "gap-2 px-3 py-1.5 text-sm" : "gap-1.5 px-2.5 py-1 text-xs";

  return (
    <span className={`inline-flex items-center rounded-full font-medium ${sizing} ${tone}`}>
      <span className="size-1.5 rounded-full bg-current" />
      {text}
    </span>
  );
}
