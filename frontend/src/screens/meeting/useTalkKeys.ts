import { useEffect } from "react";

import type { Participant } from "@/api/types.ts";
import { useLatest } from "@/hooks/useLatest.ts";

/** Hold 1-9 to talk as the person with that number. */
export function useTalkKeys(
  people: Participant[],
  ended: boolean,
  hold: (person: string) => void,
  letGo: () => void,
) {
  const endedRef = useLatest(ended);

  useEffect(() => {
    const down = (event: KeyboardEvent) => {
      const person = people[Number(event.key) - 1]?.name;
      const typing = event.target instanceof HTMLInputElement;

      if (person && !event.repeat && !typing && !endedRef.current) {
        hold(person);
      }
    };

    const up = (event: KeyboardEvent) => {
      if (people[Number(event.key) - 1]) {
        letGo();
      }
    };

    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);

    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [people, hold, letGo, endedRef]);
}
