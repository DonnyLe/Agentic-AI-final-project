import { useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import { navigate } from "@/route.ts";

/** Start a new run of the case and open it. */
export function useStartRun(caseId: string) {
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");

  const start = async () => {
    setStarting(true);
    setStartError("");

    try {
      const { evaluation_id } = await api.startRun(caseId);
      navigate({ screen: "run", evaluationId: evaluation_id });
    } catch (reason) {
      setStartError(reason instanceof ApiError ? reason.message : "Couldn't start the run.");
    } finally {
      setStarting(false);
    }
  };

  return { starting, startError, start };
}
