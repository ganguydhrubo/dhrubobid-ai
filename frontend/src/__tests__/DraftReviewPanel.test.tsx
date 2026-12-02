import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { draftsApi } from "../api/drafts";
import type { BidDraft, Role } from "../api/types";
import { DraftReviewPanel } from "../components/workspace/DraftReviewPanel";
import { useAuthStore } from "../store/authStore";
import { useDraftStore } from "../store/draftStore";

vi.mock("../api/drafts", () => ({ draftsApi: { review: vi.fn() } }));

const timestamp = "2026-11-01T12:00:00Z";
const draft: BidDraft = {
  id: "draft-1",
  company_id: "company-1",
  tender_id: "tender-1",
  sections: [],
  checklist: { tender_id: "tender-1", items: [], extracted_at: timestamp, prompt_version: "v1" },
  gap_report: { company_id: "company-1", tender_id: "tender-1", items: [], coverage_ratio: 0 },
  status: "needs_review",
  prompt_version: "v1",
  created_at: timestamp,
  notice: "",
};

function setSession(role: Role) {
  useAuthStore.getState().setSession({
    access_token: "test",
    token_type: "bearer",
    expires_in: 3600,
    user: { id: "u", email: "e@example.test", company_id: "company-1", role, is_demo: false },
  });
}

function StoredReviewPanel() {
  const current = useDraftStore((s) => s.draft);
  return current && <DraftReviewPanel draft={current} />;
}

describe("human bid review", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useDraftStore.setState({ draft });
  });

  it("lets a company admin record an internal approval and displays the persisted outcome", async () => {
    setSession("admin");
    const user = userEvent.setup();
    vi.mocked(draftsApi.review).mockResolvedValue({
      ...draft,
      status: "approved",
      review: { decision: "approved", reviewer_id: "u", note: "Checked", reviewed_at: timestamp },
    });
    render(<StoredReviewPanel />);
    await user.type(screen.getByLabelText("Σημείωση ελέγχου (προαιρετική)"), "Checked");
    await user.click(screen.getByRole("button", { name: "Έγκριση σχεδίου" }));

    await waitFor(() =>
      expect(screen.getByRole("status")).toHaveTextContent("Εγκρίθηκε εσωτερικά"),
    );
    expect(draftsApi.review).toHaveBeenCalledWith(draft.id, "approved", "Checked");
    expect(screen.queryByRole("button", { name: "Απόρριψη σχεδίου" })).not.toBeInTheDocument();
    expect(screen.getByText("Checked")).toBeInTheDocument();
  });

  it("shows the review state without permitting a member to record a decision", () => {
    setSession("member");
    render(<StoredReviewPanel />);
    expect(screen.getByRole("status")).toHaveTextContent("Σε αναμονή ελέγχου");
    expect(screen.queryByRole("button", { name: "Έγκριση σχεδίου" })).not.toBeInTheDocument();
  });
});
