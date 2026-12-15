const STATUSES = new Map([
  ["pending", ["Waiting for reviewer", "bg-hold-bg text-hold"]],
  ["approved", ["Approved", "bg-ok-bg text-ok"]],
  ["rejected", ["Rejected", "bg-bad-bg text-bad"]],
  ["not_required", ["Closed", "bg-out-bg text-out"]],
]);

/** Where a finished run stands with the reviewer. */
export function ReviewBadge({ status }: { status: string }) {
  const [text, tone] = STATUSES.get(status) ?? [status, "bg-out-bg text-out"];

  return (
    <span className={`inline-flex rounded-full px-2.5 py-1 text-xs font-medium ${tone}`}>
      {text}
    </span>
  );
}
