/** Typed adapter failure so the UI can render the reason instead of "no data". */
export class AdapterError extends Error {
  constructor(message, { code = "adapter_error", detail = "", status = 0 } = {}) {
    super(message);
    this.name = "AdapterError";
    this.code = code;
    this.detail = detail;
    this.status = status;
  }
}

export const toAdapterError = (error) => {
  if (error instanceof AdapterError) return error;
  return new AdapterError("Unexpected adapter failure", { detail: error?.message ?? String(error) });
};
