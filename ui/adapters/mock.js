/**
 * Mock adapter: the fixture files are the stand-in for the core pipeline, and
 * they already speak the contract in `contract.js`. Everything here is a pure
 * transformation of a loaded fixture plus the current selection state, so
 * swapping in real core output only means implementing `runScenario` elsewhere.
 */

import { AdapterError } from "./errors.js";
import { byTime } from "../lib/format.js";

const DEFAULT_WEIGHTS = Object.freeze({ lambda: 0.35, mu: 0.6 });
const FIXTURE_BASE = new URL("../fixtures/", import.meta.url);
const FIXTURES = new URL("index.json", FIXTURE_BASE);

const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const loadJson = async (url) => {
  let response;
  try {
    response = await fetch(url);
  } catch (error) {
    throw new AdapterError(`Cannot load fixture ${url.pathname}`, { code: "fixture_unreachable", detail: error.message });
  }
  if (!response.ok) {
    throw new AdapterError(`Fixture ${url.pathname} returned ${response.status}`, {
      code: "fixture_status",
      status: response.status,
    });
  }
  try {
    return await response.json();
  } catch (error) {
    throw new AdapterError(`Fixture ${url.pathname} is not valid JSON`, { code: "fixture_json", detail: error.message });
  }
};

/** Anti-bias ranking: log p_Jev + λ·rarity − μ·genericness. */
export const scoreCandidate = (candidate, weights = DEFAULT_WEIGHTS) =>
  Math.log(Math.max(candidate.p_jev, 1e-6)) + weights.lambda * candidate.rarity - weights.mu * candidate.genericness;

const rankCandidates = (candidates, weights) =>
  candidates
    .map((candidate) => ({ ...candidate, score: scoreCandidate(candidate, weights) }))
    .sort((a, b) => b.score - a.score)
    .map((candidate, index) => ({ ...candidate, rank: index + 1 }));

/** The `too-easy` rule from the ranking issue: a generic explanation that fits everything loses to a rare one. */
const applyTooEasyRule = (candidates) => {
  const generic = [...candidates].sort((a, b) => b.explains_all - a.explains_all)[0];
  if (!generic || generic.explains_all <= 0.7) return null;

  const rare = candidates.find(
    (candidate) => candidate.id !== generic.id && candidate.rarity >= 0.6 && candidate.p_jev > 0.2,
  );
  if (!rare) return null;

  return {
    generic_id: generic.id,
    rare_id: rare.id,
    generic_explains_all: generic.explains_all,
    rare_p_jev: rare.p_jev,
    note: "A candidate that explains almost everything was demoted in favour of a rare signal.",
  };
};

/** The recorded `window` is the timeline the toggles filter; `events` only resolves click-through ids. */
const buildWindow = (window, state) =>
  byTime(
    window.filter(
      (event) => (state.noise || !event.noise) && (state.source === "all" || event.source === state.source),
    ),
  );

const injectBrokenCitation = (citations) => [
  ...citations,
  {
    claim: "Injected test citation that points at a record the window never contained.",
    record_id: "evt-missing-0000",
    timestamp: "2017-07-06T14:00:00Z",
    source: "unknown",
  },
];

export const applyOptions = (fixture, state) => {
  const weights = fixture.weights ?? DEFAULT_WEIGHTS;
  const candidates = rankCandidates(
    fixture.candidates.filter((candidate) => state.distractor !== false || candidate.role !== "distractor"),
    weights,
  );
  const citations = state.breakCitation ? injectBrokenCitation(fixture.citations) : fixture.citations;

  return {
    scenario: fixture.scenario,
    sources: fixture.sources ?? [],
    weights,
    noul: fixture.noul,
    options: { ...state },
    obvious: state.distractor === false ? null : fixture.obvious,
    candidates,
    too_easy: applyTooEasyRule(candidates),
    verdict: { ...fixture.verdict, citations },
    citations,
    events: fixture.events,
    window: buildWindow(fixture.window, state),
    meta: { ...fixture.meta, runtime_ms: Math.round(fixture.meta.runtime_ms * (state.noise === false ? 0.94 : 1)) },
  };
};

export const createMockAdapter = ({ latencyMs = 0 } = {}) => ({
  mode: "mock",
  async listScenarios() {
    const index = await loadJson(FIXTURES);
    return index.scenarios ?? [];
  },
  async runScenario(state) {
    const index = await loadJson(FIXTURES);
    const entry = index.scenarios.find((scenario) => scenario.id === state.scenario) ?? index.scenarios[0];
    if (!entry) throw new AdapterError("No fixtures are defined", { code: "fixture_empty" });

    if (latencyMs) await delay(latencyMs + Math.round(Math.random() * latencyMs));
    const fixture = await loadJson(new URL(entry.fixture, FIXTURE_BASE));
    return applyOptions(fixture, { ...state, scenario: entry.id });
  },
  // #50: fixtures cannot run a file the pipeline has never seen — say so instead of faking it.
  async upload() {
    throw new AdapterError("Upload needs the real pipeline: run `python ui/serve.py` and open the board with ?api=1", {
      code: "upload_unavailable",
    });
  },
});

/** Exposed for tooling: the fixture files are the reference implementation of the contract. */
export const FIXTURE_INDEX_URL = FIXTURES;

