const TONES = new Map([
  ["none", "bg-ok-bg text-ok"],
  ["unsupported", "bg-out-bg text-out"],
  ["needs_review", "bg-hold-bg text-hold"],
]);

const VIOLATION_TONE = "bg-bad-bg text-bad";

function describe(label: string) {
  if (label === "none") {
    return "No violation";
  }

  if (label === "unsupported") {
    return "Unsupported";
  }

  if (label === "needs_review") {
    return "Needs review";
  }

  return label.replace(" ", " · ");
}

/** A golden-format label (`none`, `T2 R2.3`, `unsupported`, `needs_review`) as a pill. */
export function VerdictPill({ label, size = "sm" }: { label: string; size?: "sm" | "lg" }) {
  const tone = TONES.get(label) ?? VIOLATION_TONE;
  const sizing = size === "lg" ? "gap-2 px-3 py-1.5 text-sm" : "gap-1.5 px-2.5 py-1 text-xs";

  return (
    <span className={`inline-flex items-center rounded-full font-medium ${sizing} ${tone}`}>
      <span className="size-1.5 rounded-full bg-current" />
      {describe(label)}
    </span>
  );
}

const REVIEW_TEXT = new Map([
  ["pending", ["Waiting for reviewer", "bg-hold-bg text-hold"]],
  ["approved", ["Approved", "bg-ok-bg text-ok"]],
  ["rejected", ["Rejected", "bg-bad-bg text-bad"]],
  ["not_required", ["Closed", "bg-out-bg text-out"]],
]);

/** Where a finished run stands with the reviewer. */
export function ReviewBadge({ status }: { status: string }) {
  const [text, tone] = REVIEW_TEXT.get(status) ?? [status, "bg-out-bg text-out"];

  return (
    <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${tone}`}>
      {text}
    </span>
  );
}
