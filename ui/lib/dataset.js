/**
 * Upload-format inspection (#50): what the chosen file looks like before the server's
 * authoritative parse. CSV columns must match the adapter's names after trimming spaces;
 * JSONL is one object per line. Line numbers are 1-based file lines, so a user can find
 * the named row. This is guidance, not a gate: the server still rejects a broken file
 * with its own line numbers.
 */

export const MAX_BYTES = 5 * 1024 * 1024;
export const MAX_ROWS = 5000;
export const REQUIRED_COLUMNS = ["timestamp", "entity", "kind", "message", "record_id"];
export const OPTIONAL_COLUMNS = ["source"];

const parseCsv = (text) => {
  const rows = [];
  let row = [];
  let field = "";
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const char = text[i];
    if (quoted) {
      if (char === '"') {
        if (text[i + 1] === '"') {
          field += '"';
          i += 1;
        } else {
          quoted = false;
        }
      } else {
        field += char;
      }
    } else if (char === '"') {
      quoted = true;
    } else if (char === ",") {
      row.push(field);
      field = "";
    } else if (char === "\n") {
      row.push(field);
      rows.push(row);
      row = [];
      field = "";
    } else if (char !== "\r") {
      field += char;
    }
  }
  if (field !== "" || row.length) {
    row.push(field);
    rows.push(row);
  }
  return rows.filter((cells) => cells.some((cell) => cell.trim() !== ""));
};

const formatOf = (name) => {
  const lower = String(name).toLowerCase();
  if (lower.endsWith(".csv")) return "csv";
  if (lower.endsWith(".jsonl") || lower.endsWith(".json")) return "jsonl";
  return null;
};

const build = (format, rows, columns, problems, bytes) => {
  const missing = REQUIRED_COLUMNS.filter((column) => !columns.includes(column));
  return {
    format,
    rows,
    columns,
    missing,
    problems,
    tooManyRows: rows > MAX_ROWS,
    tooLarge: bytes > MAX_BYTES,
    ok:
      Boolean(format) &&
      missing.length === 0 &&
      problems.length === 0 &&
      rows > 0 &&
      rows <= MAX_ROWS &&
      bytes <= MAX_BYTES,
  };
};

const duplicateId = (entries) => {
  const seen = new Map();
  for (const [line, value] of entries) {
    if (!value) continue;
    if (seen.has(value)) return `duplicate record_id "${value}" on lines ${seen.get(value)} and ${line}`;
    seen.set(value, line);
  }
  return null;
};

export const inspectDataset = (text, name = "events.csv") => {
  const source = String(text ?? "");
  const bytes = new TextEncoder().encode(source).length;
  const format = formatOf(name);
  if (!format) return build(null, 0, [], ["expected a .csv, .jsonl or .json file"], bytes);

  if (format === "csv") {
    const rows = parseCsv(source);
    const header = (rows[0] || []).map((cell) => cell.trim());
    const column = header.indexOf("record_id");
    const entries = rows.slice(1).map((cells, index) => [index + 2, (cells[column] ?? "").trim()]);
    const problems = [];
    if (column >= 0) {
      const duplicate = duplicateId(entries);
      if (duplicate) problems.push(duplicate);
    }
    return build("csv", Math.max(0, rows.length - 1), header, problems, bytes);
  }

  const problems = [];
  const columns = [];
  const entries = [];
  let rows = 0;
  source.split(/\r?\n/).forEach((line, index) => {
    const trimmed = line.trim();
    if (!trimmed) return;
    let record;
    try {
      record = JSON.parse(trimmed);
    } catch (error) {
      problems.push(`line ${index + 1}: not valid JSON`);
      return;
    }
    if (!record || typeof record !== "object" || Array.isArray(record)) {
      problems.push(`line ${index + 1}: expected a JSON object`);
      return;
    }
    rows += 1;
    entries.push([index + 1, String(record.record_id ?? "").trim()]);
    Object.keys(record).forEach((key) => {
      if (!columns.includes(key)) columns.push(key);
    });
  });
  const duplicate = duplicateId(entries);
  if (duplicate) problems.push(duplicate);
  return build("jsonl", rows, columns, problems.slice(0, 3), bytes);
};

export const describeDataset = (report, name = "events") => {
  if (!report.format) return `${name} - expected a .csv, .jsonl or .json file`;
  const rows = `${report.rows} ${report.rows === 1 ? "row" : "rows"}`;
  const parts = [`${name} - ${rows}`];
  if (report.missing.length) parts.push(`missing required column(s): ${report.missing.join(", ")}`);
  else if (report.rows > 0) parts.push("all required columns present");
  if (report.problems.length) parts.push(report.problems.join("; "));
  if (report.tooManyRows) parts.push(`over the ${MAX_ROWS}-row limit`);
  if (report.tooLarge) parts.push(`over the ${MAX_BYTES / (1024 * 1024)} MB limit`);
  if (!report.rows) parts.push("no data rows found");
  return parts.join(" - ");
};
