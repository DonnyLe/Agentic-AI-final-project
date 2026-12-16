import { useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { Evaluation, NewReview, Review, Rule } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";
import { Notice } from "@/components/Notice.tsx";
import { OutcomePicker } from "@/components/review/components/OutcomePicker.tsx";
import { type OutcomeChoice, useOutcome } from "@/components/review/useOutcome.ts";
import { readSessionName } from "@/lib/session.ts";

interface ReviewFormProps {
  evaluation: Evaluation;
  rules: Rule[];
  onSaved: () => void;
  /** Where the decision goes; the review queue's endpoint unless given. */
  submit?: (review: NewReview) => Promise<Review>;
  /** The name to start with; the last name used here unless given. */
  initialReviewer?: string | undefined;
}

/** Why the outcome can't be saved yet: the server needs a name and a reason. */
function missingForOutcome(name: string, note: string, choice: OutcomeChoice): string {
  if (!name) {
    return "Add your name to save an outcome.";
  }

  if (!note.trim()) {
    return "Add a reason above to save an outcome.";
  }

  if (!choice.ready) {
    return `Tick at least one ${choice.tier} rule.`;
  }

  return "";
}

/** Approve the proposal, or choose the correct outcome with a reason. */
export function ReviewForm({
  evaluation,
  rules,
  onSaved,
  submit = (review) => api.review(evaluation.id, review),
  initialReviewer,
}: ReviewFormProps) {
  const [reviewer, setReviewer] = useState(() => initialReviewer ?? readSessionName());
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  // The outcome's missing fields are named only after the reviewer tries to save it.
  const [tried, setTried] = useState(false);
  const choice = useOutcome(rules);
  const held = evaluation.verdict === "needs_review";
  const name = reviewer.trim();
  const missing = missingForOutcome(name, note, choice);

  const send = async (decision: Review["decision"]) => {
    setSaving(true);
    setError("");

    const review: NewReview = { decision, reviewer: name, note: note.trim() };

    if (decision === "reject") {
      review.outcome = choice.outcome;
    }

    try {
      await submit(review);
      setNote("");
      onSaved();
    } catch (reason) {
      setError(reason instanceof ApiError ? reason.message : "Couldn't save the review.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <form className="space-y-2.5" onSubmit={(event) => event.preventDefault()}>
      <input
        value={reviewer}
        onChange={(event) => setReviewer(event.target.value)}
        placeholder="Your name"
        className={`${INPUT} w-full`}
      />
      <textarea
        value={note}
        onChange={(event) => setNote(event.target.value)}
        placeholder={
          held
            ? "Reason for the outcome (required)"
            : "Note (optional to approve, required to reject)"
        }
        rows={2}
        className={`${INPUT} w-full`}
      />
      {!held && (
        <button
          type="button"
          onClick={() => send("approve")}
          disabled={saving || !name}
          className="w-full rounded-lg bg-ink py-2.5 text-sm font-medium text-cream hover:bg-ink-2 disabled:opacity-40"
        >
          Approve and run
        </button>
      )}
      <OutcomePicker
        held={held}
        choice={choice}
        saving={saving}
        missing={tried ? missing : ""}
        onSave={() => {
          setTried(true);

          if (!missing) {
            void send("reject");
          }
        }}
      />
      {error && <Notice tone="error">{error}</Notice>}
    </form>
  );
}
