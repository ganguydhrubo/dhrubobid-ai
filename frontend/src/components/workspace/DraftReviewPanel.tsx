import { useState } from "react";
import { draftsApi } from "../../api/drafts";
import type { BidDraft, ReviewDecision } from "../../api/types";
import { errorMessage } from "../../lib/errors";
import { useAuthStore } from "../../store/authStore";
import { useDraftStore } from "../../store/draftStore";
import { ErrorAlert } from "../ui/Alert";
import { btnPrimary, btnSecondary, card, input, label, sectionTitle } from "../ui/styles";

const status = {
  needs_review: "Σε αναμονή ελέγχου",
  approved: "Εγκρίθηκε εσωτερικά",
  rejected: "Απορρίφθηκε",
} as const;

export function DraftReviewPanel({ draft }: { draft: BidDraft }) {
  const canReview = useAuthStore((s) => s.user?.role === "admin" && !s.user.is_demo);
  const replaceReviewedDraft = useDraftStore((s) => s.replaceReviewedDraft);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");

  async function record(decision: ReviewDecision) {
    setBusy(true);
    setError(null);
    try {
      replaceReviewedDraft(await draftsApi.review(draft.id, decision, note));
    } catch (e) {
      setError(errorMessage(e, "Η καταχώριση του ελέγχου απέτυχε."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={`${card} p-5`} aria-labelledby="draft-review-heading">
      <h3 className={sectionTitle} id="draft-review-heading">
        Έλεγχος προσφοράς
      </h3>
      <p className="mt-2 text-sm font-medium text-ink" role="status">
        {status[draft.status]}
      </p>
      <p className="mt-1 text-sm text-muted">
        Ο έλεγχος είναι εσωτερικός. Η προσφορά δεν υποβάλλεται από την εφαρμογή.
      </p>
      {draft.status === "needs_review" && canReview && (
        <div className="mt-4 space-y-3">
          <div>
            <label htmlFor="draft-review-note" className={label}>
              Σημείωση ελέγχου (προαιρετική)
            </label>
            <textarea
              id="draft-review-note"
              className={input}
              maxLength={2000}
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </div>
          <p className="text-xs text-muted">Η απόφαση καταγράφεται μία φορά για αυτό το σχέδιο.</p>
          {error && <ErrorAlert>{error}</ErrorAlert>}
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              className={btnPrimary}
              disabled={busy}
              onClick={() => void record("approved")}
            >
              Έγκριση σχεδίου
            </button>
            <button
              type="button"
              className={btnSecondary}
              disabled={busy}
              onClick={() => void record("rejected")}
            >
              Απόρριψη σχεδίου
            </button>
          </div>
        </div>
      )}
      {draft.review?.note && (
        <p className="mt-3 whitespace-pre-wrap text-sm text-ink-2">{draft.review.note}</p>
      )}
    </section>
  );
}
