/**
 * Real pipeline adapter (issue #19). The core is expected to expose:
 *
 *   GET  {base}/api/scenarios        -> { scenarios: [{id, label, domain, domain_label}] }
 *   POST {base}/api/run  {state}     -> result shape validated by contract.js
 *   POST {base}/api/upload {name, blame, events}  -> the same shape, for a user's own file (#50)
 *
 * Errors are always raised, never swallowed: the UI must be able to say why a
 * run failed instead of showing an empty board.
 */

import { AdapterError } from "./errors.js";

const snippet = (text, limit = 240) => (text.length > limit ? `${text.slice(0, limit)}…` : text);

const request = async (fetchImpl, url, init) => {
  let response;
  try {
    response = await fetchImpl(url, init);
  } catch (error) {
    throw new AdapterError(`Pipeline API is unreachable at ${url}`, {
      code: "network",
      detail: error.message,
    });
  }

  const body = await response.text();
  if (!response.ok) {
    throw new AdapterError(`Pipeline API returned ${response.status}`, {
      code: "http_status",
      status: response.status,
      detail: snippet(body),
    });
  }
  try {
    return JSON.parse(body);
  } catch (error) {
    throw new AdapterError("Pipeline API returned non-JSON", {
      code: "bad_json",
      detail: `${snippet(body)} (${error.message})`,
    });
  }
};

export const createHttpAdapter = ({ baseUrl = "", fetchImpl = fetch } = {}) => {
  const root = baseUrl.replace(/\/$/, "");

  return {
    mode: "http",
    endpoint: root || "(same origin)",
    async listScenarios() {
      const payload = await request(fetchImpl, `${root}/api/scenarios`, { headers: { accept: "application/json" } });
      const scenarios = payload.scenarios ?? payload;
      if (!Array.isArray(scenarios)) {
        throw new AdapterError("Pipeline API did not return a scenario list", {
          code: "bad_scenarios",
          detail: JSON.stringify(payload).slice(0, 240),
        });
      }
      return scenarios;
    },
    async runScenario(state) {
      return request(fetchImpl, `${root}/api/run`, {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify(state),
      });
    },
    // #50: user data has no recorded caches, so this only works against a `--live` server.
    async upload({ name, blame, events, service, window_start, window_end }) {
      return request(fetchImpl, `${root}/api/upload`, {
        method: "POST",
        headers: { "content-type": "application/json", accept: "application/json" },
        body: JSON.stringify({ name, blame, events, service, window_start, window_end }),
      });
    },
  };
};
