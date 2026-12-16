import { useEffect, useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { FixJob, FixStatus } from "@/api/types.ts";
import { DitherField } from "@/components/DitherField.tsx";
import { Spinner } from "@/components/Spinner.tsx";

const POLL_MS = 4000;

// How long to wait for a just-filed ticket's job to appear before giving up on it.
const NO_JOB_POLLS = 8;

const LABEL: Record<FixStatus, string> = {
  queued: "Agent queued",
  triaging: "Agent reading the ticket",
  needs_info: "Needs info",
  skipped: "Agent didn't run",
  starting_sandbox: "Agent starting a sandbox",
  cloning: "Agent cloning the repo",
  investigating: "Agent working on a fix",
  testing: "Agent running tests",
  opening_pr: "Agent opening a PR",
  pr_opened: "PR opened",
  failed: "Agent couldn't fix it",
};

const FINAL = new Set<FixStatus>(["needs_info", "skipped", "pr_opened", "failed"]);

// Status marks for a finished job; a running job shows the spinner instead.
const MARK: Partial<Record<FixStatus, [mark: string, tone: string]>> = {
  pr_opened: ["✓", "text-mint"],
  needs_info: ["?", "text-butter"],
  skipped: ["–", "text-cream/60"],
  failed: ["✕", "text-bad-bg"],
};

/** What the fixer agent is doing with a filed ticket, kept current while it works. */
export function TicketFix({ actionId }: { actionId: number }) {
  const [job, setJob] = useState<FixJob | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [starting, setStarting] = useState(false);
  const active = job !== null && !FINAL.has(job.status);

  useEffect(() => {
    let cancelled = false;
    let timer: number | undefined;
    let emptyPolls = 0;

    const load = () => {
      api.fixes.get(actionId).then(
        (latest) => {
          if (cancelled) {
            return;
          }

          setJob(latest);
          setLoaded(true);

          // A just-filed ticket may not have its job yet; look again for a little while.
          const waitingForJob = latest === null && ++emptyPolls < NO_JOB_POLLS;

          if (waitingForJob || (latest !== null && !FINAL.has(latest.status))) {
            timer = window.setTimeout(load, POLL_MS);
          }
        },
        (reason: Error) => {
          if (!cancelled) {
            setError(reason.message);
            setLoaded(true);
          }
        },
      );
    };

    load();

    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [actionId, job?.id]);

  const start = async () => {
    setStarting(true);
    setError("");

    try {
      setJob(await api.fixes.start(actionId));
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't start the agent.");
    } finally {
      setStarting(false);
    }
  };

  if (!loaded || (job === null && !error)) {
    return null;
  }

  const again = job?.status === "needs_info" ? "Run anyway" : "Try again";

  const [mark, markTone] = (job && MARK[job.status]) ?? ["", "text-mint"];

  return (
    <div className="relative mt-2.5 overflow-hidden rounded-lg bg-forest text-xs leading-snug text-cream">
      <DitherField
        intensity={active ? 0.85 : 0.3}
        cell={3}
        fadeFrom={0.5}
        className="pointer-events-none absolute inset-0 size-full text-mint/35"
      />
      <div className="relative space-y-2 p-3">
        <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1">
          {job && (
            <span className={`flex items-center gap-1.5 font-medium ${markTone}`}>
              {active ? <Spinner /> : <span aria-hidden="true">{mark}</span>}
              {LABEL[job.status]}
            </span>
          )}
          {job?.pr_url && (
            <a
              href={job.pr_url}
              target="_blank"
              rel="noreferrer"
              className="rounded font-mono text-[11px] text-cream underline decoration-mint/50 underline-offset-[3px] outline-none hover:decoration-mint focus-visible:ring-1 focus-visible:ring-mint"
            >
              {job.repo}#{job.pr_number} ↗
            </a>
          )}
          {job && FINAL.has(job.status) && job.status !== "pr_opened" && (
            <button
              type="button"
              onClick={start}
              disabled={starting}
              className="rounded-md border border-cream/25 px-2 py-0.5 text-cream hover:bg-cream/10 disabled:opacity-40"
            >
              {starting ? "Starting…" : again}
            </button>
          )}
        </div>
        {job?.message && <p className="text-cream/70">{job.message}</p>}
        {job?.status === "pr_opened" && job.test_command && (
          <p className="flex flex-wrap items-baseline justify-between gap-x-3 rounded-md bg-forest-2/60 px-2.5 py-1.5 font-mono text-[11px] backdrop-blur-[1px]">
            <span className="min-w-0 break-all text-cream/85">
              <span className="text-cream/40">$ </span>
              {job.test_command}
            </span>
            <span className={job.test_exit_code === 0 ? "text-mint" : "text-bad-bg"}>
              {job.test_exit_code === 0 ? "passed" : `failed · exit ${job.test_exit_code}`}
            </span>
          </p>
        )}
        {error && <p className="text-bad-bg">{error}</p>}
      </div>
    </div>
  );
}
