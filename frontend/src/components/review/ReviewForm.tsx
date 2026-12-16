import { useState } from "react";

import { ApiError, api } from "@/api/client.ts";
import type { Evaluation, NewReview, Review, Rule } from "@/api/types.ts";
import { INPUT } from "@/components/classes.ts";
import { Notice } from "@/components/Notice.tsx";
import { OutcomePicker } from "@/components/review/components/OutcomePicker.tsx";
import { readReviewer, rememberReviewer } from "@/components/review/reviewer.ts";
import { useOutcome } from "@/components/review/useOutcome.ts";

interface ReviewFormProps {
  evaluation: Evaluation;
  rules: Rule[];
  onSaved: () => void;
  /** Where the decision goes; the review queue's endpoint unless given. */
  submit?: (review: NewReview) => Promise<Review>;
  /** The name to start with; the last name used here unless given. */
  initialReviewer?: string | undefined;
}

/** Approve the proposal, or choose the correct outcome with a reason. */
export function ReviewForm({
  evaluation,
  rules,
  onSaved,
  submit = (review) => api.review(evaluation.id, review),
  initialReviewer,
}: ReviewFormProps) {
  const [reviewer, setReviewer] = useState(() => initialReviewer ?? readReviewer());
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const choice = useOutcome(rules);
  const held = evaluation.verdict === "needs_review";
  const name = reviewer.trim();

  const send = async (decision: Review["decision"]) => {
    setSaving(true);
    setError("");
    rememberReviewer(name);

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
        placeholder={held ? "Reason for the outcome (required)" : "Note or reason"}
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
        disabled={saving || !name || !note.trim() || !choice.ready}
        onSave={() => send("reject")}
      />
      {error && <Notice tone="error">{error}</Notice>}
    </form>
  );
}
