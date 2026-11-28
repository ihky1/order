/**
 * Selection state lives in the URL (`?scenario=…&source=…&noise=0`) so a demo
 * can be reproduced from a link and switching never needs a page reload.
 */

export const DEFAULT_STATE = Object.freeze({
  scenario: "",
  source: "all",
  noise: true,
  distractor: true,
  breakCitation: false,
});

const BOOL_KEYS = ["noise", "distractor"];

const parseBool = (raw, fallback) => {
  if (raw === null) return fallback;
  return !["0", "false", "off", "no"].includes(raw.toLowerCase());
};

export const readState = (search = "") => {
  const params = new URLSearchParams(search);
  const state = {
    scenario: params.get("scenario") ?? DEFAULT_STATE.scenario,
    source: params.get("source") ?? DEFAULT_STATE.source,
    breakCitation: parseBool(params.get("break"), DEFAULT_STATE.breakCitation),
  };
  BOOL_KEYS.forEach((key) => {
    state[key] = parseBool(params.get(key), DEFAULT_STATE[key]);
  });
  return state;
};

export const writeState = (state) => {
  const params = new URLSearchParams();
  if (state.scenario) params.set("scenario", state.scenario);
  if (state.source && state.source !== "all") params.set("source", state.source);
  BOOL_KEYS.forEach((key) => {
    if (state[key] !== DEFAULT_STATE[key]) params.set(key, state[key] ? "1" : "0");
  });
  if (state.breakCitation) params.set("break", "1");
  const query = params.toString();
  return query ? `?${query}` : "";
};

/**
 * Replaces the address bar without adding history entries per toggle.
 * Keeps transport parameters (`?api=…`) so a reload does not silently fall back
 * to mock fixtures mid-demo.
 */
export const syncUrl = (state) => {
  const params = new URLSearchParams(window.location.search);
  ["scenario", "source", "noise", "distractor", "break"].forEach((key) => params.delete(key));
  new URLSearchParams(writeState(state).replace(/^\?/, "")).forEach((value, key) => params.set(key, value));
  const query = params.toString();
  window.history.replaceState(null, "", `${window.location.pathname}${query ? `?${query}` : ""}`);
};

export const describeState = (state, scenarios = []) => {
  const scenario = scenarios.find((item) => item.id === state.scenario);
  const parts = [
    scenario ? scenario.label : state.scenario || "no scenario",
    state.source === "all" ? "all sources" : `source: ${state.source}`,
    `noise ${state.noise ? "on" : "off"}`,
    `distractor ${state.distractor ? "on" : "off"}`,
  ];
  if (state.breakCitation) parts.push("injected broken citation");
  return parts.join(" · ");
};
