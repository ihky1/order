/**
 * Shape check at the boundary. Both the mock fixture and the future core API
 * must satisfy this contract; when core lands, a mismatch shows up as a banner
 * with the exact missing field instead of a broken render.
 *
 * Python mirror: `order.runner.validate_result` — the one port `order.evaluate`
 * also calls (`shape_errors`). `tests/test_runner.py::check_contract_files` runs
 * both over every recorded result and checks a removed field is named, so change
 * this table and the Python one together in a single commit. `normalizeResult`
 * fills optional fields with defaults first, so only a *malformed* value
 * (e.g. `options.noise: "yes"`) reaches the banner.
 */

const isObject = (value) => typeof value === "object" && value !== null && !Array.isArray(value);
const isArray = Array.isArray;

const CHECKS = [
  ["scenario", (r) => isObject(r.scenario), "scenario must be an object"],
  ["scenario.id", (r) => typeof r.scenario?.id === "string", "scenario.id must be a string"],
  ["scenario.window", (r) => Boolean(r.scenario?.window?.start && r.scenario?.window?.end), "scenario.window.start/end are required"],
  ["candidates", (r) => isArray(r.candidates), "candidates must be an array"],
  ["candidates[].cause", (r) => r.candidates.every((c) => typeof c.cause === "string"), "every candidate needs a cause string"],
  ["candidates[].p_jev", (r) => r.candidates.every((c) => Number.isFinite(c.p_jev)), "every candidate needs a numeric p_jev"],
  ["candidates[].score", (r) => r.candidates.every((c) => Number.isFinite(c.score)), "every candidate needs a numeric score"],
  ["verdict", (r) => isObject(r.verdict), "verdict must be an object"],
  ["verdict.root_cause", (r) => typeof r.verdict?.root_cause === "string", "verdict.root_cause must be a string"],
  ["verdict.citations", (r) => isArray(r.verdict?.citations ?? r.citations), "citations must be an array"],
  ["events", (r) => isObject(r.events), "events must be a record_id keyed object"],
  ["window", (r) => isArray(r.window), "window must be an array of events"],
  ["options", (r) => r.options === undefined || isObject(r.options), "options must be an object when present"],
  ["options.noise", (r) => r.options?.noise === undefined || typeof r.options?.noise === "boolean", "options.noise must be a boolean when present"],
  ["options.distractor", (r) => r.options?.distractor === undefined || typeof r.options?.distractor === "boolean", "options.distractor must be a boolean when present"],
  // Jev's window-level answers (#44). Absent is legal (recorded results predate the
  // field); a present-but-malformed value is named, same rule as `options`.
  ["noul", (r) => r.noul === undefined || isObject(r.noul), "noul must be an object when present"],
  ["noul.fits_anything", (r) => r.noul?.fits_anything === undefined || Number.isFinite(r.noul?.fits_anything), "noul.fits_anything must be a number when present"],
  ["noul.explains_all", (r) => r.noul?.explains_all === undefined || Number.isFinite(r.noul?.explains_all), "noul.explains_all must be a number when present"],
];

/** @returns {{ok: boolean, errors: string[]}} */
export const validateResult = (result) => {
  const errors = CHECKS.filter(([, check]) => !check(result)).map(([name, , message]) => `${name}: ${message}`);

  const citations = result?.verdict?.citations ?? result?.citations ?? [];
  citations.forEach((citation, index) => {
    if (!citation?.record_id) errors.push(`citations[${index}]: missing record_id`);
    if (!citation?.claim) errors.push(`citations[${index}]: missing claim`);
  });

  return { ok: errors.length === 0, errors };
};
