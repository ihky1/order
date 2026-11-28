/**
 * Record inspector. Opens beside the board, keeps focus inside itself while
 * open, closes on Escape or backdrop click, and returns focus to the trigger.
 */

import { el, clear, svgIcon, ICONS } from "../lib/dom.js";
import { fmtDate, fmtTime } from "../lib/format.js";

const FIELDS = [
  ["record_id", "Record ID"],
  ["timestamp", "Timestamp"],
  ["source", "Source"],
  ["entity", "Entity"],
  ["kind", "Event kind"],
  ["message", "Message"],
];

const renderMissing = (citation) => [
  el("p", { class: "drawer__lead" }, "This citation does not resolve to any record in the window."),
  el(
    "p",
    { class: "drawer__note" },
    "The pipeline cited a record it did not pass to System 2. Treat this verdict as unverified: the claim is not backed by evidence the UI can show.",
  ),
  el(
    "dl",
    { class: "fields" },
    el("dt", {}, "Cited record_id"),
    el("dd", { class: "mono" }, citation.record_id),
    el("dt", {}, "Claim"),
    el("dd", {}, citation.claim),
  ),
];

const renderRecord = (citation, record) => [
  el(
    "p",
    { class: "drawer__lead" },
    el("strong", {}, record.entity),
    " — ",
    record.message,
  ),
  el(
    "dl",
    { class: "fields" },
    FIELDS.flatMap(([key, label]) => [
      el("dt", {}, label),
      el(
        "dd",
        { class: key === "message" ? "" : "mono" },
        key === "timestamp" ? `${fmtDate(record[key])} ${fmtTime(record[key])} UTC` : record[key] ?? "—",
      ),
    ]),
  ),
  el("p", { class: "drawer__note" }, `Cited claim: ${citation.claim}`),
];

export const createRecordDrawer = (root) => {
  const body = root.querySelector("[data-drawer-body]");
  const title = root.querySelector("[data-drawer-title]");
  const closeButton = root.querySelector("[data-drawer-close]");
  const backdrop = root.querySelector("[data-drawer-backdrop]");
  let trigger = null;

  const close = () => {
    if (root.hidden) return;
    root.hidden = true;
    root.classList.remove("is-open");
    document.body.classList.remove("drawer-open");
    if (trigger?.isConnected) trigger.focus();
    trigger = null;
  };

  const open = (citation, record) => {
    trigger = document.activeElement;
    title.textContent = record ? `Record ${record.record_id}` : "Unresolved citation";
    root.classList.toggle("is-broken", !record);
    clear(body);
    body.append(...(record ? renderRecord(citation, record) : renderMissing(citation)));
    root.hidden = false;
    root.classList.add("is-open");
    document.body.classList.add("drawer-open");
    closeButton.focus();
  };

  closeButton.addEventListener("click", close);
  backdrop.addEventListener("click", close);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") close();
  });

  return { open, close };
};
