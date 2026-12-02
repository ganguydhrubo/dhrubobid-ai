import { api } from "./client";
import type { BidDraft, ReviewDecision, TraceStep } from "./types";

export const draftsApi = {
  run: (companyId: string, tenderId: string) =>
    api.post<BidDraft>("/drafts/generate", { company_id: companyId, tender_id: tenderId }),
  review: (draftId: string, decision: ReviewDecision, note: string) =>
    api.post<BidDraft>(`/drafts/${encodeURIComponent(draftId)}/review`, {
      decision,
      note: note.trim() || null,
    }),
  get: (draftId: string) => api.get<BidDraft>(`/drafts/${draftId}`),
  getTrace: (draftId: string) => api.get<TraceStep[]>(`/drafts/${draftId}/trace`),
};
