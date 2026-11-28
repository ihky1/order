/**
 * Panel 2 — System 1 weak signals: candidates with their score breakdown and the
 * events that pulled each one up. No ground truth is shown here; the verdict
 * lives in panel 3.
 */

import { el, clear } from "../lib/dom.js";
import { fmtDecimal, fmtPct } from "../lib/format.js";
import { citationButton } from "./citations.js";

const stat = (label, value) => [el("dt", {}, label), el("dd", { class: "mono" }, value)];

const scoreBar = (candidate, candidates) => {
  const scores = candidates.map((item) => item.score);
  const min = Math.min(...scores);
  const max = Math.max(...scores);
  const ratio = max === min ? 1 : (candidate.score - min) / (max - min);
  const width = `${Math.round(12 + ratio * 88)}%`;

  return el(
    "div",
    {
      class: "bar",
      role: "img",
      "aria-label": `Relative score ${fmtDecimal(candidate.score)} out of a range of ${fmtDecimal(min)} to ${fmtDecimal(max)}`,
    },
    el("span", { class: "bar__fill", style: { width } }),
  );
};

const supportChips = (candidate, events, onOpen) =>
  candidate.supporting_event_ids?.length
    ? el(
        "div",
        { class: "chips" },
        el("span", { class: "chips__label" }, "pulled up by"),
        candidate.supporting_event_ids.map((id) => {
          const record = events?.[id];
          const citation = {
            claim: `Supporting signal for: ${candidate.cause}`,
            record_id: id,
            timestamp: record?.timestamp ?? "",
            source: record?.source ?? "unknown",
          };
          return citationButton(citation, record ?? null, onOpen);
        }),
      )
    : null;

const candidateCard = (candidate, candidates, events, onOpen) => {
  const isDistractor = candidate.role === "distractor";

  return el(
    "li",
    { class: `cand${isDistractor ? " cand--distractor" : ""}` },
    el(
      "div",
      { class: "cand__head" },
      el("span", { class: "cand__rank mono" }, `#${candidate.rank}`),
      el("p", { class: "cand__cause" }, candidate.cause),
      el("span", { class: "cand__score mono" }, fmtDecimal(candidate.score)),
    ),
    scoreBar(candidate, candidates),
    el(
      "dl",
      { class: "cand__stats" },
      stat("p_Jev", fmtDecimal(candidate.p_jev)),
      stat("rarity", fmtDecimal(candidate.rarity)),
      stat("genericity", fmtDecimal(candidate.genericness)),
      stat("explains-all", fmtPct(candidate.explains_all)),
    ),
    supportChips(candidate, events, onOpen),
    isDistractor
      ? el("p", { class: "cand__flag" }, "Generic explanation — demoted by the anti-bias penalty, not by prompt wording.")
      : null,
  );
};

const tooEasyBanner = (tooEasy, candidates) => {
  if (!tooEasy) return null;
  const rare = candidates.find((candidate) => candidate.id === tooEasy.rare_id);
  return el(
    "p",
    { class: "rule" },
    el("span", { class: "rule__tag" }, "too-easy rule"),
    ` A candidate explaining ${fmtPct(tooEasy.generic_explains_all)} of the timeline was demoted because a rare signal holds p_Jev ${fmtDecimal(
      tooEasy.rare_p_jev,
    )}${rare ? ` — "${rare.cause}"` : ""}.`,
  );
};

export const renderSignals = (container, result, onOpen) => {
  clear(container);
  const { candidates, events, too_easy: tooEasy, weights } = result;

  if (!candidates.length) {
    container.append(el("p", { class: "empty" }, "No candidates were produced for this window."));
    return;
  }

  const banner = tooEasyBanner(tooEasy, candidates);
  container.append(
    ...(banner ? [banner] : []),
    el(
      "ol",
      { class: "cands" },
      candidates.map((candidate) => candidateCard(candidate, candidates, events, onOpen)),
    ),
    el(
      "p",
      { class: "footnote" },
      `rank = log p_Jev + λ·rarity − μ·genericity, λ=${fmtDecimal(weights.lambda)}, μ=${fmtDecimal(weights.mu)}.`,
    ),
  );
};
