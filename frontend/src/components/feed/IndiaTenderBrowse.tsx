import { ArrowRight, Radar } from "lucide-react";
import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { tendersApi } from "../../api/tenders";
import type { Tender } from "../../api/types";
import { errorMessage } from "../../lib/errors";
import { formatCurrency, formatDate } from "../../lib/format";
import { useDraftStore } from "../../store/draftStore";
import { EmptyState, ErrorAlert } from "../ui/Alert";
import { btnPrimary, btnSecondary, card, input, label } from "../ui/styles";
import { TenderSourceBadge } from "./TenderSourceBadge";

type IndiaSource = "" | "GEM" | "CPPP";
const BROWSE_LIMIT = 50;

export function IndiaTenderBrowse() {
  const [source, setSource] = useState<IndiaSource>("");
  const [text, setText] = useState("");
  const [query, setQuery] = useState("");
  const [tenders, setTenders] = useState<Tender[]>([]);
  const [isLoading, setIsLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const selectTender = useDraftStore((s) => s.selectTender);
  const navigate = useNavigate();

  useEffect(() => {
    let active = true;
    setIsLoading(true);
    setError(null);
    void tendersApi
      .list({ country_code: "IN", source: source || undefined, q: query, limit: BROWSE_LIMIT })
      .then((results) => {
        if (active) setTenders(results);
      })
      .catch((cause: unknown) => {
        if (active) setError(errorMessage(cause, "India tender notices could not be loaded."));
      })
      .finally(() => {
        if (active) setIsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [source, query]);

  function open(tender: Tender) {
    selectTender(tender);
    navigate("/workspace");
  }

  return (
    <section lang="en" aria-labelledby="india-tenders-heading" className="min-w-0 space-y-4">
      <header>
        <h1 id="india-tenders-heading" className="text-xl font-semibold tracking-tight text-ink">
          India tender notices
        </h1>
        <p className="mt-1 text-sm text-muted">
          Browse the GeM and CPPP notices imported into this deployment. Verify deadlines and bid
          terms at the official source.
        </p>
      </header>
      <form
        className={`${card} grid gap-3 p-4 sm:grid-cols-[10rem_minmax(0,1fr)_auto] sm:items-end`}
        onSubmit={(event) => {
          event.preventDefault();
          setQuery(text.trim());
        }}
      >
        <div>
          <label htmlFor="india-source" className={label}>
            Procurement source
          </label>
          <select
            id="india-source"
            className={input}
            value={source}
            onChange={(event) => setSource(event.target.value as IndiaSource)}
          >
            <option value="">All India sources</option>
            <option value="GEM">GeM</option>
            <option value="CPPP">CPPP</option>
          </select>
        </div>
        <div>
          <label htmlFor="india-query" className={label}>
            Search imported notices
          </label>
          <input
            id="india-query"
            className={input}
            maxLength={120}
            value={text}
            onChange={(event) => setText(event.target.value)}
          />
        </div>
        <button type="submit" className={btnPrimary}>
          Search
        </button>
      </form>
      {isLoading ? (
        <p className="text-sm text-muted" role="status">
          Loading notices…
        </p>
      ) : error ? (
        <ErrorAlert>{error}</ErrorAlert>
      ) : tenders.length === 0 ? (
        <EmptyState
          icon={<Radar size={28} strokeWidth={1.5} />}
          title="No imported notices match these filters"
          hint="This view uses records from authorized imports, not a live search of the official portals."
        />
      ) : (
        <>
          <p className="text-sm text-muted" role="status">
            Showing {tenders.length}
            {tenders.length === BROWSE_LIMIT ? " recent" : ""} notices
          </p>
          <ul className="grid gap-3">
            {tenders.map((tender) => (
              <li key={tender.id} className={`${card} p-4`}>
                <div className="flex flex-wrap items-center gap-2.5">
                  <TenderSourceBadge tender={tender} />
                  <span className="text-xs capitalize text-muted">{tender.status}</span>
                </div>
                <h2 className="mt-2 break-words font-medium text-ink">{tender.title}</h2>
                <p className="mt-1 text-sm text-muted">
                  Closes {formatDate(tender.deadline, "en-IN")}
                  {tender.currency && formatCurrency(tender.budget, tender.currency)
                    ? ` · ${formatCurrency(tender.budget, tender.currency)}`
                    : ""}
                </p>
                <button
                  type="button"
                  className={`${btnSecondary} mt-3`}
                  onClick={() => open(tender)}
                >
                  Open workspace <ArrowRight size={14} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </>
      )}
    </section>
  );
}
