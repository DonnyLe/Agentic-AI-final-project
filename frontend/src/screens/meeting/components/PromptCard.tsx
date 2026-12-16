import { useContext } from "react";

import { api } from "@/api/client.ts";
import { useApi } from "@/api/hooks.ts";
import type { Rule } from "@/api/types.ts";
import { Notice } from "@/components/Notice.tsx";
import { ProposedActionCard } from "@/components/review/ProposedActionCard.tsx";
import { ReviewForm } from "@/components/review/ReviewForm.tsx";
import { readReviewer } from "@/components/review/reviewer.ts";
import { someoneCanDecide, suggestedDecider, whoMayDecide } from "@/screens/meeting/approvers.ts";
import { DecidedSummary } from "@/screens/meeting/components/DecidedSummary.tsx";
import { VoiceControls } from "@/screens/meeting/components/VoiceControls.tsx";
import type { Item } from "@/screens/meeting/items.ts";
import { RoomContext } from "@/screens/meeting/room.ts";

interface PromptCardProps {
  item: Item;
  rules: Rule[];
  onDecided: () => void;
}

/** A run waiting for approval: decide it here, or by voice. */
export function PromptCard({ item, rules, onDecided }: PromptCardProps) {
  const run = useApi(`run:${item.evaluationId}`, () => api.run(item.evaluationId));
  const { meetingId, people } = useContext(RoomContext);

  const approvers = useApi(`approvers:${meetingId}:${item.evaluationId}`, () =>
    api.meetings.approvers(meetingId, item.evaluationId),
  );

  const { reload } = run;

  const refresh = () => {
    reload();
    onDecided();
  };

  if (!run.data) {
    return run.error ? <Notice tone="error">{run.error.message}</Notice> : null;
  }

  const { evaluation, reviews } = run.data;

  // Start the name boxes with someone who may decide, not just whoever last used this browser.
  const suggested = approvers.data
    ? suggestedDecider(approvers.data, people, readReviewer())
    : undefined;

  if (evaluation.review_status !== "pending") {
    return (
      <DecidedSummary evaluation={evaluation} review={reviews[0]} actions={run.data.actions} />
    );
  }

  return (
    <div className="mt-3">
      <ProposedActionCard evaluation={evaluation} />
      {approvers.data && (
        <p className="mt-3 text-[13px] font-medium text-ink-2">{whoMayDecide(approvers.data)}</p>
      )}
      {item.voiceOk && approvers.data && someoneCanDecide(approvers.data) && (
        <VoiceControls
          evaluationId={item.evaluationId}
          approvers={approvers.data}
          onEnded={refresh}
          initialName={suggested ?? ""}
        />
      )}
      {(approvers.data || approvers.error) && (
        <div className="mt-4">
          <ReviewForm
            evaluation={evaluation}
            rules={rules}
            onSaved={refresh}
            submit={(review) => api.meetings.decide(meetingId, item.evaluationId, review)}
            initialReviewer={suggested}
          />
        </div>
      )}
    </div>
  );
}
