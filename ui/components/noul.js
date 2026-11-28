/**
 * Jev's two window-level answers (#44): `fits_anything` ("at least one candidate
 * explains the events" — low means the events need a cause not among them) and
 * `explains_all` ("the obvious explanation alone accounts for every event" — the
 * too-easy input). Both are computed on the prepared window *before* the source/noise
 * filters are applied in `build_result`, so every label here says "unfiltered window":
 * a per-filter reading would claim facts the pipeline never computed.
 */

import { el } from "../lib/dom.js";
import { fmtPct } from "../lib/format.js";

/**
 * Below this, Jev's own "anything fits" leans no, so the verified headline must carry
 * the doubt instead of reading as quiet certainty. The shipped windows sit at 0.19
 * (thursday) vs 0.40+ elsewhere — the caveat only fires where Jev actually doubted.
 */
export const NOUL_FITS_WARN = 0.3;

/** The window-level pair, falling back to the per-row duplicate the pre-#44 results carried. */
export const windowNoul = (result) => {
  const from = result?.noul ?? {};
  const fits = Number.isFinite(from.fits_anything)
    ? from.fits_anything
    : result?.candidates?.[0]?.fits_anything;
  return { fits, explains_all: from.explains_all };
};

const FITS_HINT =
  'Jev\'s answer to "at least one candidate explains the events" — low means the events may need a cause that is not among the candidates';
const EXPLAINS_HINT =
  'Jev\'s answer to "the obvious explanation alone accounts for every event" — high is the too-easy risk the anti-bias ranking demotes';

/** Both numbers in one line for the Signals panel; hidden when the result carries neither. */
export const noulRow = (result) => {
  const { fits, explains_all: explains } = windowNoul(result);
  if (!Number.isFinite(fits) && !Number.isFinite(explains)) return null;
  return el(
    "p",
    { class: "noul" },
    el("span", { class: "noul__label" }, "System 1 · unfiltered window"),
    el("span", { class: "noul__chip mono", title: FITS_HINT }, `anything fits ${fmtPct(fits)}`),
    el("span", { class: "noul__chip mono", title: EXPLAINS_HINT }, `obvious explains all ${fmtPct(explains)}`),
  );
};

/** Qualifies the verified headline when Jev itself doubts the candidate set (#44). */
export const noulCaveat = (result) => {
  const { fits } = windowNoul(result);
  if (!Number.isFinite(fits) || fits >= NOUL_FITS_WARN) return null;
  return el(
    "p",
    { class: "caveat", role: "note" },
    el("span", { class: "caveat__tag" }, "System 1 is unconfident"),
    ` Jev puts "at least one candidate explains the events" at ${fmtPct(fits)} on the unfiltered window — the true cause may not be among the candidates.`,
  );
};
