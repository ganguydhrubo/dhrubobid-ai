import { ExternalLink } from "lucide-react";
import type { Tender, TenderSource } from "../../api/types";

const SOURCE_LABEL: Record<TenderSource, string> = {
  TED: "EU TED",
  KIMDIS: "KIMDIS",
  ESIDIS: "ESIDIS",
  GEM: "GeM",
  CPPP: "CPPP",
};

function safeSourceLink(value?: string | null): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password ? url.href : null;
  } catch {
    return null;
  }
}

export function TenderSourceBadge({ tender }: { tender: Tender }) {
  const url = safeSourceLink(tender.source_url);
  const text = SOURCE_LABEL[tender.source];
  const classes =
    "inline-flex items-center gap-1 rounded-md border border-line bg-sunken px-1.5 py-0.5 text-xs font-medium text-ink-2";

  return url ? (
    <a
      href={url}
      target="_blank"
      rel="noopener noreferrer"
      className={`${classes} hover:underline`}
      aria-label={`Open official ${text} notice in a new tab`}
    >
      {text} <ExternalLink size={11} aria-hidden="true" />
    </a>
  ) : (
    <span className={classes}>{text}</span>
  );
}
