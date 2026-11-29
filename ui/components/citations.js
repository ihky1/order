/**
 * Citation resolution and rendering. A citation is only valid if its
 * `record_id` exists in the window's event map; anything else is shown as an
 * error, never silently dropped (issue #19).
 */

import { el, svgIcon, ICONS } from "../lib/dom.js";
import { fmtTime } from "../lib/format.js";

export const validateCitations = (citations = [], events = {}) => {
  const resolved = [];
  const broken = [];

  citations.forEach((citation) => {
    const record = events?.[citation.record_id];
    if (record) resolved.push({ citation, record });
    else broken.push(citation);
  });

  return { resolved, broken, total: citations.length, ok: broken.length === 0 };
};

export const citationButton = (citation, record, onOpen) =>
  el(
    "button",
    {
      type: "button",
      class: `citation${record ? "" : " citation--broken"}`,
      title: record
        ? `${record.source} · ${record.timestamp} · ${record.kind}`
        : `Unresolved citation: ${citation.record_id}`,
      "aria-label": record
        ? `Open record ${citation.record_id}`
        : `Broken citation ${citation.record_id}, open details`,
      onclick: () => onOpen(citation, record ?? null),
    },
    record ? null : svgIcon(ICONS.warning, 13),
    el("span", { class: "citation__id" }, citation.record_id),
  );

export const renderCitationSummary = (validation) => {
  const { total, broken, ok } = validation;
  // "0/0 citations resolve" reads as a pass; an empty chain is a refusal, and must say so.
  if (!total) {
    return el(
      "p",
      { class: "citation-summary is-ok", role: "status" },
      svgIcon(ICONS.check, 14),
      el("strong", {}, "No claims to check"),
      el("span", {}, " — this verdict asserts no cause, so there is nothing to tie to a record"),
    );
  }
  // The product's core promise - "every claim opens the raw record" - is the badge's
  // first words, not a footnote (#51). The broken state borrows the broken-citation look.
  return el(
    "p",
    { class: `citation-summary ${ok ? "is-ok" : "is-broken"}`, role: ok ? "status" : "alert" },
    svgIcon(ok ? ICONS.check : ICONS.warning, 14),
    el("strong", {}, ok ? "Every claim opens the raw record" : "Broken citation"),
    el(
      "span",
      {},
      ok
        ? ` — ${total}/${total} citations resolve to records in this window`
        : ` — ${total - broken.length}/${total} resolve: ${broken.map((citation) => citation.record_id).join(", ")}`,
    ),
  );
};

export const renderEvidenceTable = (validation, events, onOpen) => {
  const rows = [...validation.resolved, ...validation.broken.map((citation) => ({ citation, record: null }))].map(
    ({ citation, record }) =>
      el(
        "tr",
        { class: record ? "" : "row--broken" },
        el("td", { class: "cell-claim" }, citation.claim),
        el("td", {}, citationButton(citation, record, onOpen)),
        el("td", { class: "cell-time mono" }, fmtTime(citation.timestamp)),
        el("td", {}, el("span", { class: `src src--${citation.source ?? "unknown"}` }, citation.source ?? "unknown")),
      ),
  );

  return el(
    "table",
    { class: "evidence" },
    el(
      "caption",
      { class: "evidence__caption" },
      "Evidence chain — every claim is tied to a record you can open",
    ),
    el(
      "thead",
      {},
      el(
        "tr",
        {},
        el("th", { scope: "col" }, "Claim"),
        el("th", { scope: "col" }, "Record"),
        el("th", { scope: "col" }, "Time (UTC)"),
        el("th", { scope: "col" }, "Source"),
      ),
    ),
    el("tbody", {}, rows),
  );
};
