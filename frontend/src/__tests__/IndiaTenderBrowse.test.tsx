import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Tender } from "../api/types";
import { IndiaTenderBrowse } from "../components/feed/IndiaTenderBrowse";
import { useDraftStore } from "../store/draftStore";

const tender: Tender = {
  id: "gem:example",
  title: "Indian notice fixture",
  source: "GEM",
  source_url: "https://bidplus.gem.gov.in/example",
  country_code: "IN",
  currency: "INR",
  budget: "120000",
  deadline: "2027-01-01T12:30:00Z",
  cpv_codes: [],
  nuts: [],
  description: "",
  raw_doc_uri: "",
  exclusion_flags: [],
  status: "open",
};

function renderBrowse() {
  render(
    <MemoryRouter>
      <Routes>
        <Route path="/" element={<IndiaTenderBrowse />} />
        <Route path="/workspace" element={<p>Selected notice</p>} />
      </Routes>
    </MemoryRouter>,
  );
}

describe("India tender browsing", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    useDraftStore.getState().reset();
  });

  it("filters India notices through the versioned API and opens a selected notice", async () => {
    const user = userEvent.setup();
    const fetchMock = vi
      .fn()
      .mockImplementation(() =>
        Promise.resolve(new Response(JSON.stringify([tender]), { status: 200 })),
      );
    vi.stubGlobal("fetch", fetchMock);
    renderBrowse();

    expect(
      await screen.findByRole("heading", { name: "Indian notice fixture" }),
    ).toBeInTheDocument();
    expect(screen.getByText(/₹1,20,000/)).toBeInTheDocument();
    expect(
      screen.getByRole("link", { name: "Open official GeM notice in a new tab" }),
    ).toHaveAttribute("href", tender.source_url);
    await user.selectOptions(screen.getByRole("combobox", { name: "Procurement source" }), "GEM");
    await user.type(screen.getByRole("textbox", { name: "Search imported notices" }), "laptops");
    await user.click(screen.getByRole("button", { name: "Search" }));

    await waitFor(() =>
      expect(fetchMock.mock.calls[fetchMock.mock.calls.length - 1]?.[0]).toMatch(
        /\/api\/v1\/tenders\?/,
      ),
    );
    const requested = new URL(
      String(fetchMock.mock.calls[fetchMock.mock.calls.length - 1]?.[0]),
      "https://frontend.test",
    );
    expect(requested.searchParams.get("country_code")).toBe("IN");
    expect(requested.searchParams.get("source")).toBe("GEM");
    expect(requested.searchParams.get("q")).toBe("laptops");

    await user.click(await screen.findByRole("button", { name: "Open workspace" }));
    expect(screen.getByText("Selected notice")).toBeInTheDocument();
    expect(useDraftStore.getState().selectedTender?.id).toBe(tender.id);
  });

  it("distinguishes an empty import from a live portal search", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response("[]", { status: 200 })));
    renderBrowse();
    expect(
      await screen.findByText(/records from authorized imports, not a live search/i),
    ).toBeInTheDocument();
  });
});
