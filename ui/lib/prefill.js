/**
 * Alert prefill (#69): `?service=&from=&to=&blame=` -> upload-form values.
 *
 * A blank or absent parameter leaves its field alone, so a hand-written link never
 * wipes what the user typed. `from`/`to` keep the first 16 characters because
 * `<input type="datetime-local">` shows `YYYY-MM-DDTHH:MM` and rejects the rest.
 */

export const uploadPrefill = (search = "") => {
  const params = new URLSearchParams(search);
  const value = (key) => (params.get(key) ?? "").trim();
  return {
    service: value("service"),
    from: value("from").slice(0, 16),
    to: value("to").slice(0, 16),
    blame: value("blame"),
  };
};

/** True when at least one field would be filled — the caller opens the box only then. */
export const hasPrefill = (prefill) => Object.values(prefill).some(Boolean);
