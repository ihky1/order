/**
 * Panels 1 and 3, plus the collapsible failure window. Panel 1 is deliberately
 * rendered with the same visual weight as a conclusion — that is the trap the
 * demo is about.
 */

import { el, clear } from "../lib/dom.js";
import { fmtPct, fmtTime } from "../lib/format.js";
import { citationButton, renderCitationSummary, renderEvidenceTable, validateCitations } from "./citations.js";
import { noulCaveat } from "./noul.js";

const meter = (ratio, tone) =>
  el(
    "div",
    {
      class: `meter meter--${tone}`,
      role: "img",
      "aria-label": `${fmtPct(ratio)} confidence`,
    },
    el("span", { class: "meter__fill", style: { width: `${Math.max(2, Math.round(ratio * 100))}%` } }),
  );

const confidenceRow = (ratio, tone, label) =>
  el(
    "div",
    { class: "confidence" },
    meter(ratio, tone),
    el("span", { class: "confidence__value mono" }, fmtPct(ratio)),
    el("span", { class: "confidence__label" }, label),
  );

export const renderObvious = (container, result) => {
  clear(container);
  const { obvious, candidates } = result;

  if (!obvious) {
    container.append(
      el("p", { class: "panel__kicker" }, "distractor disabled"),
      el("p", { class: "empty" }, "No obvious explanation was injected for this run."),
      el(
        "p",
        { class: "footnote" },
        "This is the control condition: the pipeline starts without the plausible-but-wrong hypothesis, so there is nothing to falsify.",
      ),
    );
    return;
  }

  const ranked = candidates.find((candidate) => candidate.cause === obvious.cause);

  container.append(
    el("p", { class: "panel__kicker" }, "what a human guesses first"),
    el("h3", { class: "panel__headline" }, obvious.cause),
    confidenceRow(obvious.confidence, "warn", "surface confidence"),
    el("p", { class: "panel__text" }, obvious.reason),
    el(
      "div",
      { class: "verdict verdict--rejected" },
      el("span", { class: "verdict__badge" }, "rejected by evidence"),
      el("p", { class: "verdict__note" }, obvious.rejection_note),
    ),
    ranked
      ? el(
          "p",
          { class: "footnote" },
          `After the anti-bias penalty this explanation ranks #${ranked.rank} of ${candidates.length} (score ${ranked.score.toFixed(
            2,
          )} vs p_Jev ${ranked.p_jev.toFixed(2)}).`,
        )
      : el("p", { class: "footnote" }, "This explanation is no longer among the ranked candidates."),
  );
};

export const renderVerified = (container, result, onOpen) => {
  clear(container);
  const { verdict, events, citations } = result;
  const validation = validateCitations(citations, events);
  // A refusal is not a verification: the panel must not read "System 2 checked this" when the
  // verdict asserts no cause, and not at all when the pipeline refused before asking (#80).
  const refused = verdict.status === "rejected";
  const unasked = Boolean(verdict.note);
  // The card's static header says "Verified cause"; a refusal under that heading reads as a pass.
  const card = container.closest("article");
  const heading = card?.querySelector(".panel__title");
  if (heading) heading.textContent = unasked ? "Refused — no evidence" : refused ? "No confirmed cause" : "Verified cause";

  container.append(
    ...[
      el(
        "p",
        { class: "panel__kicker" },
        unasked ? "Refused before asking a model" : refused ? "System 2 found no confirmed cause" : "Verified by System 2",
      ),
      el("h3", { class: `panel__headline${refused ? "" : " panel__headline--solved"}` }, verdict.root_cause),
      noulCaveat(result),
      unasked
        ? null
        : confidenceRow(verdict.confidence, refused ? "warn" : "ok", refused ? "rejection confidence" : "verified confidence"),
      el("p", { class: "panel__text" }, verdict.reasoning),
    ].filter(Boolean),
  );

  if (verdict.alternatives?.length) {
    container.append(
      el("h4", { class: "section-label" }, "Hypotheses tested and rejected"),
      el(
        "ul",
        { class: "alts" },
        verdict.alternatives.map((alternative) =>
          el(
            "li",
            { class: "alt" },
            el("p", { class: "alt__cause" }, alternative.cause),
            el("p", { class: "alt__why" }, alternative.rejected_because),
            el(
              "div",
              { class: "chips" },
              (alternative.evidence_ids ?? []).map((id) => {
                const record = events?.[id];
                const citation = { claim: `Rejected: ${alternative.cause}`, record_id: id, timestamp: record?.timestamp ?? "", source: record?.source ?? "unknown" };
                return citationButton(citation, record ?? null, onOpen);
              }),
            ),
          ),
        ),
      ),
    );
  }

  container.append(
    el("h4", { class: "section-label" }, "Evidence chain"),
    renderCitationSummary(validation),
    validation.total
      ? renderEvidenceTable(validation, events, onOpen)
      : el(
          "p",
          { class: "empty" },
          unasked
            ? "No claim was asserted: the pipeline refused before asking the model."
            : "No claim was asserted for this verdict.",
        ),
  );
};

export const renderWindow = (container, result, onOpen) => {
  clear(container);
  const unknown = new Set(result.citations.map((citation) => citation.record_id));

  if (!result.window.length) {
    container.append(el("p", { class: "empty" }, "No events match the current source and noise filters."));
    return;
  }

  container.append(
    el(
      "ul",
      { class: "timeline" },
      result.window.map((event) =>
        el(
          "li",
          { class: `tl${event.noise ? " tl--noise" : ""}` },
          el("span", { class: "tl__time mono" }, fmtTime(event.timestamp)),
          el("span", { class: `src src--${event.source}` }, event.source),
          el("span", { class: "tl__entity mono" }, event.entity),
          el(
            "button",
            {
              type: "button",
              class: "tl__message",
              onclick: () =>
                onOpen(
                  { claim: "Raw window event", record_id: event.record_id, timestamp: event.timestamp, source: event.source },
                  event,
                ),
            },
            event.message,
          ),
          unknown.has(event.record_id) ? el("span", { class: "tl__cited" }, "cited") : null,
          event.noise ? el("span", { class: "tl__noise" }, "noise") : null,
        ),
      ),
    ),
  );
};
