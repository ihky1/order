/** Formatting helpers. All timestamps are rendered in UTC so demos never shift. */

const TIME = new Intl.DateTimeFormat("en-GB", {
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  hour12: false,
  timeZone: "UTC",
});

const DATE = new Intl.DateTimeFormat("en-GB", {
  day: "2-digit",
  month: "short",
  year: "numeric",
  timeZone: "UTC",
});

export const parseTime = (iso) => {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? null : date;
};

export const fmtTime = (iso) => {
  const date = parseTime(iso);
  return date ? TIME.format(date) : "—";
};

export const fmtDate = (iso) => {
  const date = parseTime(iso);
  return date ? DATE.format(date) : "—";
};

export const fmtPct = (ratio, digits = 0) =>
  Number.isFinite(ratio) ? `${(ratio * 100).toFixed(digits)}%` : "—";

export const fmtDecimal = (value, digits = 2) =>
  Number.isFinite(value) ? value.toFixed(digits) : "—";

export const fmtMs = (ms) =>
  Number.isFinite(ms) ? `${Math.round(ms)} ms` : "—";

export const plural = (count, one, many = `${one}s`) =>
  `${count} ${count === 1 ? one : many}`;

/** Sorts by timestamp, keeping the input untouched. */
export const byTime = (events) =>
  [...events].sort((a, b) => String(a.timestamp).localeCompare(String(b.timestamp)));
