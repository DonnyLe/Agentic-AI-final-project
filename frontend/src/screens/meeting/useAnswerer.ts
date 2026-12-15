import { useCallback, useEffect, useRef, useState } from "react";

/** Who is holding their name button to answer the current approval call. */
export function useAnswerer(inCall: boolean) {
  const [answering, setAnswering] = useState<string | null>(null);
  // Who last held their button during this call: they may let go before saying "yes".
  const lastAnswerer = useRef<string | null>(null);

  const onAnswer = useCallback((person: string | null) => {
    setAnswering(person);

    if (person) {
      lastAnswerer.current = person;
    }
  }, []);

  // Each call starts with no answerer: an earlier call's must not decide this one.
  useEffect(() => {
    if (inCall) {
      lastAnswerer.current = null;
    } else {
      setAnswering(null);
    }
  }, [inCall]);

  return { answering, onAnswer, lastAnswerer };
}
