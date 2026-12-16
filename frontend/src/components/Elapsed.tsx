import { useEffect, useState } from "react";

/** Seconds since `since` (an ISO time), ticking once a second. */
export function useSecondsSince(since: string): number {
  const [now, setNow] = useState(() => Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);

    return () => window.clearInterval(timer);
  }, []);

  const start = Date.parse(since);

  return Number.isNaN(start) ? 0 : Math.max(0, Math.floor((now - start) / 1000));
}

export function formatSeconds(seconds: number): string {
  const minutes = Math.floor(seconds / 60);

  return `${minutes}:${String(seconds % 60).padStart(2, "0")}`;
}

/** A running m:ss timer, for anything still in progress. */
export function Elapsed({ since, className = "" }: { since: string; className?: string }) {
  const seconds = useSecondsSince(since);

  return <span className={`font-mono tabular-nums ${className}`}>{formatSeconds(seconds)}</span>;
}
