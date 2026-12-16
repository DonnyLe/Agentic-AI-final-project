import { useCallback, useEffect, useState } from "react";

import { ApiError, readToken } from "@/api/client.ts";
import type { Evaluation, MeetingEvent, TraceRecord } from "@/api/types.ts";

export interface Loaded<T> {
  data: T | null;
  error: ApiError | null;
  reload: () => void;
}

/**
 * Fetch once per `key` change, or not at all while `load` is null. `reload` refetches without
 * clearing the old data.
 */
export function useApi<T>(key: string, load: (() => Promise<T>) | null): Loaded<T> {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [version, setVersion] = useState(0);
  const enabled = load !== null;

  useEffect(() => {
    if (load === null) {
      return;
    }

    let cancelled = false;

    load().then(
      (value) => {
        if (!cancelled) {
          setData(value);
          setError(null);
        }
      },
      (reason: Error) => {
        if (!cancelled) {
          setError(reason instanceof ApiError ? reason : new ApiError(0, reason.message));
        }
      },
    );

    return () => {
      cancelled = true;
    };
    // `load` is a fresh closure every render; `key` is what identifies the request.
  }, [key, version, enabled]);

  const reload = useCallback(() => setVersion((v) => v + 1), []);

  return { data, error, reload };
}

/** An EventSource for `path`, with the access token in the query (it can't send headers). */
function openEvents(path: string): EventSource {
  const token = readToken();
  const query = token ? `?access_token=${encodeURIComponent(token)}` : "";

  return new EventSource(`${path}${query}`);
}

/** The browser reconnects with Last-Event-ID, but guard against repeats anyway. */
function appendNew<T extends { seq: number }>(current: T[], item: T): T[] {
  return current.some((existing) => existing.seq === item.seq) ? current : [...current, item];
}

export interface RunStream {
  trace: TraceRecord[];
  /** The finished evaluation, once the server sends `done`. */
  finished: Evaluation | null;
}

/** Live trace for a run over SSE. Completed runs replay their stored trace, then finish. */
export function useRunStream(evaluationId: string | null): RunStream {
  const [trace, setTrace] = useState<TraceRecord[]>([]);
  const [finished, setFinished] = useState<Evaluation | null>(null);

  useEffect(() => {
    setTrace([]);
    setFinished(null);

    if (!evaluationId) {
      return;
    }

    const source = openEvents(`/api/runs/${evaluationId}/events`);

    source.addEventListener("trace", (message) => {
      const record: TraceRecord = JSON.parse(message.data);
      setTrace((current) => appendNew(current, record));
    });

    source.addEventListener("done", (message) => {
      const evaluation: Evaluation = JSON.parse(message.data);
      setFinished(evaluation);
      source.close();
    });

    return () => source.close();
  }, [evaluationId]);

  return { trace, finished };
}

export interface MeetingStream {
  events: MeetingEvent[];
  /** True once the server has sent `done` or `failed`. */
  ended: boolean;
}

const MEETING_EVENTS: MeetingEvent["kind"][] = [
  "segment",
  "scanning",
  "scanned",
  "reviewing",
  "detected",
  "checking",
  "started",
  "prompt",
  "settled",
  "run_failed",
  "notice",
  "done",
  "failed",
];

/** Follows a meeting over SSE. A finished meeting replays its events, then ends. */
export function useMeetingStream(meetingId: string | null): MeetingStream {
  const [events, setEvents] = useState<MeetingEvent[]>([]);
  const [ended, setEnded] = useState(false);

  useEffect(() => {
    setEvents([]);
    setEnded(false);

    if (!meetingId) {
      return;
    }

    const source = openEvents(`/api/meetings/${meetingId}/events`);

    for (const kind of MEETING_EVENTS) {
      source.addEventListener(kind, (message) => {
        const event: MeetingEvent = JSON.parse(message.data);
        setEvents((current) => appendNew(current, event));

        if (kind === "done" || kind === "failed") {
          setEnded(true);
          source.close();
        }
      });
    }

    return () => source.close();
  }, [meetingId]);

  return { events, ended };
}
