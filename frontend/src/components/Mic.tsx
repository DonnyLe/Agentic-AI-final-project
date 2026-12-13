import { useCallback, useEffect, useRef, useState } from "react";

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

export interface Mic {
  /** False in browsers without speech recognition (Firefox). */
  supported: boolean;
  listening: boolean;
  /** What is being said right now, before it settles into a line. */
  interim: string;
  error: string;
  start: () => void;
  stop: () => void;
}

const NO_MIC =
  "Microphone access was blocked. Allow it for this page in the browser's address bar.";

/**
 * Browser speech recognition, one finished phrase at a time. It stops while `paused` (for
 * example during a spoken approval, so the approver's answer isn't taken as meeting speech)
 * and picks up again afterwards.
 */
export function useMic(onFinal: (text: string) => void, paused: boolean): Mic {
  const Recognition = window.webkitSpeechRecognition;
  const [listening, setListening] = useState(false);
  const [interim, setInterim] = useState("");
  const [error, setError] = useState("");
  const wanted = useRef(false);
  const pausedRef = useRef(paused);
  const recognizer = useRef<Recognizer | null>(null);
  const finished = useRef(onFinal);
  finished.current = onFinal;
  pausedRef.current = paused;

  const open = useCallback(() => {
    if (!Recognition || recognizer.current) {
      return;
    }

    const next = new Recognition();
    next.continuous = true;
    next.interimResults = true;
    next.lang = "en-US";

    next.onresult = (event) => {
      let partial = "";

      for (let index = event.resultIndex; index < event.results.length; index += 1) {
        const result = event.results[index];
        const text = result?.[0]?.transcript ?? "";

        if (result?.isFinal) {
          if (text.trim()) {
            finished.current(text.trim());
          }
        } else {
          partial += text;
        }
      }

      setInterim(partial);
    };

    next.onerror = (event) => {
      if (event.error === "not-allowed" || event.error === "service-not-allowed") {
        wanted.current = false;
        setError(NO_MIC);
      }
    };

    next.onend = () => {
      recognizer.current = null;
      setInterim("");

      // Browsers end a session after a pause in speech; keep going while we're wanted.
      if (wanted.current && !pausedRef.current) {
        open();
      } else {
        setListening(false);
      }
    };

    recognizer.current = next;
    next.start();
    setListening(true);
  }, [Recognition]);

  const start = useCallback(() => {
    setError("");
    wanted.current = true;
    open();
  }, [open]);

  const stop = useCallback(() => {
    wanted.current = false;
    recognizer.current?.stop();
    setListening(false);
  }, []);

  useEffect(() => {
    if (paused) {
      recognizer.current?.stop();
    } else if (wanted.current) {
      open();
    }
  }, [paused, open]);

  useEffect(
    () => () => {
      wanted.current = false;
      recognizer.current?.stop();
    },
    [],
  );

  return { supported: Recognition !== undefined, listening, interim, error, start, stop };
}
