/** Self-check for the alert prefill (#69). Run: node --test ui/tests/ */
import assert from "node:assert/strict";
import test from "node:test";

import { hasPrefill, uploadPrefill } from "../lib/prefill.js";

test("an alert link prefills every field", () => {
  const prefill = uploadPrefill(
    "?api=1&service=checkout&from=2026-11-28T14:00:00&to=2026-11-28T14:30:00&blame=provider%20outage",
  );
  assert.deepEqual(prefill, {
    service: "checkout",
    from: "2026-11-28T14:00",
    to: "2026-11-28T14:30",
    blame: "provider outage",
  });
  assert.equal(hasPrefill(prefill), true);
});

test("a plain board link leaves the form alone", () => {
  assert.equal(hasPrefill(uploadPrefill("")), false);
  assert.equal(hasPrefill(uploadPrefill("?scenario=tuesday-ssh&api=1&noise=0")), false);
});
