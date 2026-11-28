/**
 * Adapter selection — the only place that knows whether data is mocked.
 *
 *   (default)            mock fixtures
 *   ?api=1               core on the same origin
 *   ?api=http://host:8000  core on another origin
 */

import { createMockAdapter } from "./mock.js";
import { createHttpAdapter } from "./http.js";

export const createAdapter = (search = "", { fetchImpl = fetch } = {}) => {
  const params = new URLSearchParams(search);
  const api = params.get("api");

  if (!api) return createMockAdapter({ latencyMs: 160 });

  const baseUrl = api === "1" || api === "true" ? "" : api;
  return createHttpAdapter({ baseUrl, fetchImpl });
};
