import type { VoiceConversation } from "@elevenlabs/client";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "@/api.ts";

export type VoiceState = "idle" | "connecting" | "live";

export interface VoiceApproval {
  state: VoiceState;
  /** Whether the agent is talking or waiting for the approver. */
  speaking: boolean;
  error: string;
  start: (approver: string) => Promise<void>;
  stop: () => Promise<void>;
}

/**
 * One spoken approval for one run. The server mints a signed URL and a session token bound
 * to this run and this approver, so the agent can only decide this run.
 */
export function useVoiceApproval(evaluationId: string, onEnded: () => void): VoiceApproval {
  const [state, setState] = useState<VoiceState>("idle");
  const [speaking, setSpeaking] = useState(false);
  const [error, setError] = useState("");
  const conversation = useRef<VoiceConversation | null>(null);
  const ended = useRef(onEnded);
  ended.current = onEnded;
  const unmounted = useRef(false);

  const start = useCallback(
    async (approver: string) => {
      setError("");
      setState("connecting");

      try {
        const session = await api.voiceSession(evaluationId, approver);
        // Loaded on demand: the voice SDK is most of the bundle and only approvers use it.
        const { Conversation } = await import("@elevenlabs/client");

        const started = await Conversation.startSession({
          signedUrl: session.signed_url,
          dynamicVariables: session.dynamic_variables,
          textOnly: false,
          onConnect: () => setState("live"),
          onModeChange: ({ mode }) => setSpeaking(mode === "speaking"),
          onError: (message) => setError(message),
          onDisconnect: () => {
            if (unmounted.current) {
              return;
            }

            conversation.current = null;
            setState("idle");
            setSpeaking(false);
            // The decision, if any, was written by the server; let the page refetch it.
            ended.current();
          },
        });

        // The card can go away while the call connects; don't leave the microphone open.
        if (unmounted.current) {
          await started.endSession();

          return;
        }

        conversation.current = started;
      } catch (reason) {
        setState("idle");
        setError(
          reason instanceof ApiError
            ? reason.message
            : "Couldn't start the call. Check microphone access.",
        );
      }
    },
    [evaluationId],
  );

  const stop = useCallback(async () => {
    await conversation.current?.endSession();
  }, []);

  // Hang up if the card goes away mid-call.
  useEffect(() => {
    unmounted.current = false;

    return () => {
      unmounted.current = true;
      void conversation.current?.endSession();
    };
  }, []);

  return { state, speaking, error, start, stop };
}
