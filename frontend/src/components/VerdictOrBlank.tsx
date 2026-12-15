import { VerdictPill } from "@/components/VerdictPill.tsx";

/** The label as a pill, or muted `blank` text when there is no label. */
export function VerdictOrBlank({ label, blank = "—" }: { label: string | null; blank?: string }) {
  return label ? (
    <VerdictPill label={label} />
  ) : (
    <span className="text-xs text-ink-3">{blank}</span>
  );
}
