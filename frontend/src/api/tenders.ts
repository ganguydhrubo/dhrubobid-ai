import { api } from "./client";
import type { Tender, TenderSource } from "./types";

export interface TenderFilters {
  status?: string;
  cpv?: string;
  source?: TenderSource;
  country_code?: string;
  q?: string;
  limit?: number;
}

export const tendersApi = {
  list: (filters: TenderFilters = {}) => {
    const params = new URLSearchParams();
    if (filters.status) params.set("status", filters.status);
    if (filters.cpv) params.set("cpv", filters.cpv);
    if (filters.source) params.set("source", filters.source);
    if (filters.country_code) params.set("country_code", filters.country_code);
    if (filters.q) params.set("q", filters.q);
    if (filters.limit !== undefined) params.set("limit", String(filters.limit));
    const qs = params.toString();
    return api.get<Tender[]>(`/tenders${qs ? `?${qs}` : ""}`);
  },
  ingestDoc: (tenderId: string) =>
    api.post<{ tender_id: string; chunks_ingested: number }>(
      `/tenders/${encodeURIComponent(tenderId)}/ingest-doc`,
    ),
  triggerIngest: () => api.post<{ ingested: number }>("/tenders/ingest"),
};
