# Connectors: a new source without writing Python

A connector is a JSON config that turns a log file (or an HTTP URL) into
`events.jsonl` rows the core already reads. The parser is
`src/order/adapters/logfile.py`; the config only names the input, the field
map and the kind rules, so adding a source is a config file, not a code
change (#59).

```
python -m order convert --connector app-log --out scenarios/app/events.jsonl
python -m order convert --connector app-log --check
```

`convert` writes one row per Event (the same shape as
`scenarios/checkout-cache/events.jsonl`) and reports every skipped row with
its line number on stderr. It exits non-zero when it would write zero events
- an empty `events.jsonl` is a silently broken scenario, not a result.
`--check` validates the config against the sample input, names the exact
config field on any failure, and writes nothing.

## Config reference

```json
{
  "input": "connectors/samples/app-log.jsonl",
  "source": "checkout-api",
  "format": "jsonl",
  "field_map": {
    "timestamp": "ts",
    "time_format": "%d/%m/%Y %H:%M",
    "entity": "service",
    "message": "msg",
    "record_id": "id"
  },
  "kind_rules": [
    { "level": "ERROR", "kind": "error" },
    { "message": "/timeout/i", "kind": "timeout" },
    { "default": "info" }
  ]
}
```

- `input` - a file path, a glob (`logs/*.jsonl`, sorted by name), or an
  `http(s)://` URL. Relative paths resolve against the repo root when run
  through `python -m order` (so the command works from any directory), and
  against the working directory for direct `run_connector` calls.
- `format` - `jsonl` or `csv`; by default the file suffix decides (a URL
  without `.csv` is read as JSONL).
- `source` - the `source` field of every event; without it the file name
  (or the URL's last segment) is used. A per-row `source` column, renamed in
  `field_map.source`, still wins over this default.
- `field_map` - which raw columns carry the canonical fields; `time_format`
  is a `strptime` format (omit it for ISO 8601; a `Z` offset is read as
  wall-clock time, never converted).
- `kind_rules` - ordered, first match wins. A rule is one or more field
  conditions plus `kind`; a condition value is an exact string or a
  `/regex/` with optional `i`, `m`, `s` flags (search, not fullmatch). A
  condition names a raw column (`level`) or one of the canonical
  `source`/`entity`/`message` names after the field map, so a rule works
  even when the field map renames its column. A condition on a missing or
  null field never matches - the rule is skipped, not the row.
  `{"default": "..."}` must be the last rule. Without `kind_rules` the data
  must carry the column named by `field_map.kind`. Rows matching no rule are
  skipped by convert and reported by line number; `--check` also fails while
  sample rows match no rule, because a silent filter is usually a rule typo -
  label background rows with a kind instead of dropping them.

Top-level keys are validated like `field_map`'s (#71): an unknown key - say
`kind_rule` instead of `kind_rules`, or `sources` instead of `source` - fails
at read time with the expected list, because a typo that changes what the
connector does must not load. Keys starting with `_` are reserved for
annotations (`"_comment": "..."`) and are ignored.

## What kind rules cannot express

Rules map one row to one kind from that row's own fields. The moment a
source needs any of the following, it still needs an adapter in Python -
see `adapters/cicids.py` and `adapters/hadoop.py` for the real shapes:

- **aggregation** - the CIC adapter folds many flow rows per minute into one
  event with a derived `ip:port` entity; rules see one row at a time.
- **multi-line records** - the Hadoop adapter folds a stack trace into the
  row that raised it; a line-oriented rule would split it.
- **identity that is not in the data** - the CIC adapter builds stable
  record ids from five columns and a label; rules cannot compose ids.

`record_id` itself is always required from the data (or derived by the
adapter): citations key on it, so an id the converter invents from a line
number would go stale the day a row is inserted mid-file. A source without a
stable id needs adapter code.

## Shipped examples

- `connectors/app-log.json` - a JSONL app log with `level`/`msg` columns;
  kinds come from rules. The sample contains one malformed line, so
  converting it demonstrates the skip report.
- `connectors/deploy-log.json` - a CSV log (`connectors/samples/checkout-deploy.csv`)
  with a `%d/%m/%Y %H:%M` timestamp and a `level` column; kinds from rules.

The test `tests/test_adapters.py::check_connector_surface` converts the
first sample twice - through the config and through the Python
`load_all(..., kind_rules=...)` call - and asserts identical rows, so the
config file and the API cannot drift apart.
