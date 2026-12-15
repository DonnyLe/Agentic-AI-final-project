import type { CaseContent, GoldenLabel } from "@/api/types.ts";
import { ErrorBanner } from "@/components/ErrorBanner.tsx";
import { VerdictPill } from "@/components/VerdictPill.tsx";
import { formatDate } from "@/screens/run/format.ts";

interface CaseHeaderProps {
  content: CaseContent | undefined;
  golden: GoldenLabel | null | undefined;
  error: string;
}

/** The case's meeting, candidate action and golden label. */
export function CaseHeader({ content, golden, error }: CaseHeaderProps) {
  return (
    <div className="border-b border-line bg-white px-6 py-4">
      <div className="flex items-start justify-between gap-8">
        <div className="min-w-0">
          <p className="text-xs text-ink-3">
            {content ? (
              <>
                <span className="capitalize">{content.meeting_type}</span> ·{" "}
                {formatDate(content.meeting_date)}
              </>
            ) : (
              "Loading case"
            )}
          </p>
          <h1 className="mt-1 line-clamp-2 text-lg leading-snug font-medium tracking-[-0.01em]">
            {content?.candidate_action}
          </h1>
        </div>
        <div className="flex shrink-0 items-center gap-6 text-xs text-ink-3">
          {golden && (
            <>
              <div>
                <p>Golden label</p>
                <div className="mt-1">
                  <VerdictPill label={golden.final} />
                </div>
              </div>
              <div>
                <p>Action tier</p>
                <p className="mt-1.5 font-medium text-ink">{golden.action_tier}</p>
              </div>
            </>
          )}
        </div>
      </div>
      {error && <ErrorBanner message={error} className="mt-3" />}
    </div>
  );
}
