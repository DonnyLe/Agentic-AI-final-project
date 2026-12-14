import type { VoiceConversation } from "@elevenlabs/client";
import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, api } from "@/api.ts";

export type VoiceState = "idle" | "connecting" | "live";

export type SpokenDecision = "approve" | "reject";

/**
 * Records what the approver confirmed out loud. The agent calls it as its `record_decision`
 * client tool, in this page, which knows who is holding their talk button. It answers in
 * words for the agent to relay: recorded, or why not.
 */
export type RecordDecision = (decision: SpokenDecision, reason: string) => Promise<string>;

export interface VoiceApproval {
  state: VoiceState;
  /** Whether the agent is talking or waiting for the approver. */
  speaking: boolean;
  error: string;
  /** Starts a call for whichever of `approvers` may decide this run. */
  start: (approvers: string[]) => Promise<void>;
  stop: () => Promise<void>;
}

/**
 * One spoken approval for one run. The server mints a signed URL and a session token bound
 * to this run and the people who may decide it, so the agent can only decide this run.
 */
export function useVoiceApproval(
  evaluationId: string,
  onEnded: () => void,
  onDecision: RecordDecision,
): VoiceApproval {
  const [state, setState] = useState<VoiceState>("idle");
  const [speaking, setSpeaking] = useState(false);
  const [error, setError] = useState("");
  const conversation = useRef<VoiceConversation | null>(null);
  const ended = useRef(onEnded);
  ended.current = onEnded;
  const decided = useRef(onDecision);
  decided.current = onDecision;
  const unmounted = useRef(false);

  const start = useCallback(
    async (approvers: string[]) => {
      setError("");
      setState("connecting");

      try {
        const session = await api.voiceSession(evaluationId, approvers);
        // Loaded on demand: the voice SDK is most of the bundle and only approvers use it.
        const { Conversation } = await import("@elevenlabs/client");

        const started = await Conversation.startSession({
          signedUrl: session.signed_url,
          dynamicVariables: session.dynamic_variables,
          textOnly: false,
          clientTools: {
            record_decision: async (parameters: { decision?: string; reason?: string }) => {
              const { decision } = parameters;

              if (decision !== "approve" && decision !== "reject") {
                return "Not recorded: the decision must be approve or reject.";
              }

              return decided.current(decision, parameters.reason ?? "");
            },
          },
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
            // The decision, if any, is saved; let the page refetch it.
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
