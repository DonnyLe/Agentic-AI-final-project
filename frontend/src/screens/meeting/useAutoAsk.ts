import { useCallback, useEffect, useRef, useState } from "react";

import type { Item } from "@/screens/meeting/items.ts";

/** How long nobody holds a talk button before Kangaroo asks out loud. */
const PAUSE_MS = 3000;

/**
 * At a pause in a live meeting, pick the oldest prompt not asked yet for Kangaroo to put to the
 * room out loud. `enabled` covers the meeting being live and the auto-ask switch.
 */
export function useAutoAsk(items: Item[], enabled: boolean, inCall: boolean) {
  const [autoTarget, setAutoTarget] = useState<string | null>(null);
  // When the last talk ended; null while someone is talking.
  const [quietSince, setQuietSince] = useState<number | null>(() => Date.now());
  const asked = useRef(new Set<string>());

  const onBusy = useCallback((busy: boolean) => setQuietSince(busy ? null : Date.now()), []);

  // The next spoken prompt waits for a fresh pause after this call.
  const autoDone = useCallback(() => {
    setAutoTarget(null);
    setQuietSince((since) => (since === null ? null : Date.now()));
  }, []);

  const waiting = items.find(
    (item) => item.stage === "prompt" && item.voiceOk && !asked.current.has(item.evaluationId),
  );

  const ready = enabled && !inCall && autoTarget === null && quietSince !== null;
  const nextId = ready ? waiting?.evaluationId : undefined;

  useEffect(() => {
    if (nextId === undefined || quietSince === null) {
      return;
    }

    const timer = setTimeout(
      () => {
        asked.current.add(nextId);
        setAutoTarget(nextId);
      },
      Math.max(0, quietSince + PAUSE_MS - Date.now()),
    );

    return () => clearTimeout(timer);
  }, [nextId, quietSince]);

  // A target whose card can't call (already decided, no one eligible) mustn't hold the floor.
  useEffect(() => {
    if (autoTarget === null || inCall) {
      return;
    }

    const timer = setTimeout(autoDone, 10_000);

    return () => clearTimeout(timer);
  }, [autoTarget, inCall, autoDone]);

  return { autoTarget, autoDone, onBusy };
}
