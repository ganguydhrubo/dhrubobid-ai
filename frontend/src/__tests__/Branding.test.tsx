import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { IngestDocButton } from "../components/workspace/IngestDocButton";
import { LoginPage } from "../pages/LoginPage";
import { useAuthStore } from "../store/authStore";

describe("DhruboBid AI", () => {
  beforeEach(() => useAuthStore.getState().logout());

  it("renders the independently branded sign-in page", () => {
    render(
      <MemoryRouter>
        <LoginPage />
      </MemoryRouter>,
    );
    expect(screen.getAllByText("DhruboBid AI")).toHaveLength(2);
    expect(screen.getByRole("heading", { name: "Σύνδεση" })).toBeInTheDocument();
  });

  function renderIngestAsAdmin(canManageIngestion: boolean) {
    useAuthStore.getState().setSession({
      access_token: "test",
      token_type: "bearer",
      expires_in: 3600,
      user: {
        id: "u",
        email: "e@example.test",
        company_id: "c",
        role: "admin",
        is_demo: false,
        can_manage_ingestion: canManageIngestion,
      },
    });
    render(<IngestDocButton tenderId="t" docUri="https://ted.europa.eu/example.pdf" />);
  }

  it("does not show shared document ingestion to an ordinary company admin", () => {
    renderIngestAsAdmin(false);
    expect(screen.queryByRole("button", { name: "Φόρτωση εγγράφου" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Έγγραφο προκήρυξης" })).toBeInTheDocument();
  });

  it("keeps shared document ingestion available for a platform operator", () => {
    renderIngestAsAdmin(true);
    expect(screen.getByRole("button", { name: "Φόρτωση εγγράφου" })).toBeInTheDocument();
  });
});
