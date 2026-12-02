const shortDate = new Intl.DateTimeFormat("el-GR", {
  day: "numeric",
  month: "short",
  year: "numeric",
});

export function formatCurrency(
  value: number | string | null | undefined,
  currency = "EUR",
): string | null {
  if (value === null || value === undefined || value === "") return null;
  const amount = Number(value);
  if (!Number.isFinite(amount) || !/^[A-Z]{3}$/.test(currency)) return null;
  return new Intl.NumberFormat(currency === "INR" ? "en-IN" : "el-GR", {
    style: "currency",
    currency,
  }).format(amount);
}

export function formatCompact(n: number | null): string {
  if (n === null) return "-";
  if (Math.abs(n) >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  if (Math.abs(n) >= 1_000) return `${Math.round(n / 1_000)}K`;
  return String(Math.round(n));
}

export function formatDate(iso: string, locale?: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return locale
    ? new Intl.DateTimeFormat(locale, { dateStyle: "medium" }).format(d)
    : shortDate.format(d);
}

/** Whole days from now until the deadline; negative once it has passed. */
export function daysUntil(iso: string, now: Date = new Date()): number | null {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  return Math.ceil((d.getTime() - now.getTime()) / 86_400_000);
}

export function deadlineLabel(iso: string, now: Date = new Date()): string {
  const days = daysUntil(iso, now);
  if (days === null) return iso;
  if (days < 0) return "Έληξε";
  if (days === 0) return "Λήγει σήμερα";
  if (days === 1) return "Λήγει αύριο";
  return `${days} ημέρες`;
}

export const pct = (v: number) => Math.round(v * 100);

export const ROLE_LABEL = { admin: "Διαχειριστής", member: "Μέλος", viewer: "Θεατής" } as const;
