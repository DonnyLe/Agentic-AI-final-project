import { useCallback, useEffect, useRef, useState } from "react";

import { useLatest } from "@/hooks/useLatest.ts";

interface SpeechResult {
  isFinal: boolean;
  [alternative: number]: { transcript: string };
}

interface SpeechEvent {
  resultIndex: number;
  results: { length: number; [index: number]: SpeechResult };
}

interface Recognizer {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: SpeechEvent) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

declare global {
  interface Window {
    webkitSpeechRecognition?: new () => Recognizer;
  }
}

export interface PushToTalk {
  /** False in browsers without speech recognition (Firefox). */
  supported: boolean;
  /** Who is holding the talk button, if anyone. */
  talking: string | null;
  /** True from a press until the last words after the release are in. */
  busy: boolean;
  /** What is being said right now, before it settles into a line. */
  interim: string;
  error: string;
  press: (speaker: string) => void;
  release: () => void;
}

const NO_MIC =
  "Microphone access was blocked. Allow it for this page in the browser's address bar.";

/** Final phrases go to `onFinal`; returns what's still being said. */
function readResults(event: SpeechEvent, onFinal: (text: string) => void): string {
  let partial = "";

  for (let index = event.resultIndex; index < event.results.length; index += 1) {
    const result = event.results[index];
    const text = result?.[0]?.transcript ?? "";

    if (result?.isFinal) {
      if (text.trim()) {
        onFinal(text.trim());
      }
    } else {
      partial += text;
    }
  }

  return partial;
}

/**
 * Push to talk on one shared laptop: each press starts a recognizer for one speaker, so every
 * finished phrase is credited to whoever held the button, even if it settles after the
 * release. A new press waits until the previous speaker's last words are in.
 */
export function usePushToTalk(onFinal: (speaker: string, text: string) => void): PushToTalk {
  const Recognition = window.webkitSpeechRecognition;
  const [talking, setTalking] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState("");
  const recognizer = useRef<Recognizer | null>(null);
  const finished = useLatest(onFinal);

  const press = useCallback(
    (speaker: string) => {
      if (!Recognition || recognizer.current) {
        return;
      }

      const next = new Recognition();
      next.continuous = true;
      next.interimResults = true;
      next.lang = "en-US";

      next.onresult = (event) => {
        setInterim(readResults(event, (text) => finished.current(speaker, text)));
      };

      next.onerror = (event) => {
        if (event.error === "not-allowed" || event.error === "service-not-allowed") {
          setError(NO_MIC);
        }
      };

      next.onend = () => {
        recognizer.current = null;
        setTalking(null);
        setBusy(false);
        setInterim("");
      };

      setError("");
      recognizer.current = next;
      next.start();
      setTalking(speaker);
      setBusy(true);
    },
    [Recognition, finished],
  );

  const release = useCallback(() => {
    // Stopping (not aborting) lets the words still being heard settle into a final line.
    recognizer.current?.stop();
    setTalking(null);
  }, []);

  useEffect(() => () => recognizer.current?.stop(), []);

  return { supported: Recognition !== undefined, talking, busy, interim, error, press, release };
}
