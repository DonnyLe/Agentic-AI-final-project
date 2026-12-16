import { Elapsed, useSecondsSince } from "@/components/Elapsed.tsx";
import { Spinner } from "@/components/Spinner.tsx";
import type { Scan } from "@/screens/meeting/items.ts";

/** A model call slower than this is probably being retried. */
export const SLOW_SECONDS = 60;

function lastLines(count: number): string {
  return count === 1 ? "the last line" : `the last ${count} lines`;
}

function Reading({ scan }: { scan: Extract<Scan, { state: "reading" }> }) {
  const seconds = useSecondsSince(scan.since);

  return (
    <div className="text-[13px] text-ink-2">
      <p className="flex items-center gap-2">
        <Spinner className="text-forest" />
        Reading {lastLines(scan.lines)} for actions…
        <Elapsed since={scan.since} className="ml-auto text-ink-3" />
      </p>
      {seconds >= SLOW_SECONDS && (
        <p className="mt-1 pl-6 text-[12px] text-ink-3">
          The model is slow to answer; it may be retrying.
        </p>
      )}
    </div>
  );
}

/** What the action detector is doing with the transcript right now. */
export function ScanStatus({ scan, ended }: { scan: Scan; ended: boolean }) {
  if (scan.state === "reading") {
    return <Reading scan={scan} />;
  }

  if (scan.state === "none") {
    return (
      <p className="text-[13px] text-ink-3">
        {ended ? "No lines were checked." : "Listening; the first check runs after 3 lines."}
      </p>
    );
  }

  const result = scan.error
    ? "couldn't be checked"
    : scan.found === 0
      ? "no new actions"
      : `${scan.found} new action${scan.found === 1 ? "" : "s"}`;

  return (
    <p className="text-[13px] text-ink-3">
      Checked {lastLines(scan.lines)}: {result}.{ended ? "" : " Listening…"}
    </p>
  );
}
