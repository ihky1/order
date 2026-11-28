"""Self-checks for the data adapters. Run: uv run python tests/test_adapters.py"""
import contextlib
import io
import json
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

from order.__main__ import main as cli_main
from order.adapters.cicids import kind_for_label, load, parse_timestamp
from order.adapters.hadoop import parse_app
from order.adapters.logfile import (
    ConnectorError,
    FieldMap,
    check_connector,
    load_all,
    read_connector,
    run_connector,
)

HEADER = (
    "Flow ID,Source IP,Destination IP,Destination Port,Protocol,Timestamp,"
    "Total Fwd Packets,Total Backward Packets,"
    "Total Length of Fwd Packets,Total Length of Bwd Packets,Label\n"
)


def _csv(tmp: Path, rows: list[str]) -> Path:
    path = tmp / "day.csv"
    path.write_bytes(HEADER.encode("ascii") + "".join(rows).encode("latin-1"))
    return path


def check_parse_timestamp():
    assert parse_timestamp("4/7/2017 2:09") == datetime(2017, 7, 4, 14, 9)  # D/M/Y; 12h clock: 2 == 14
    assert parse_timestamp("4/7/2017 8:54") == datetime(2017, 7, 4, 8, 54)  # morning stays AM
    assert parse_timestamp("4/7/2017 12:30") == datetime(2017, 7, 4, 12, 30)  # noon is noon
    assert parse_timestamp("11/7/2017 7:59:31") == datetime(2017, 7, 11, 19, 59, 31)


def check_kind_for_label():
    assert kind_for_label("SSH-Patator") == "auth_failure"
    assert kind_for_label("FTP-Patator") == "auth_failure"
    assert kind_for_label("BENIGN") == "flow"
    assert kind_for_label("DoS slowloris") == "dos"
    assert kind_for_label("Web Attack \x96 XSS") == "web_attack"  # en-dash byte, latin-1 read
    assert kind_for_label("Infiltration") == "infiltration"


def check_cicids_pipeline(tmp: Path):
    rows = [
        # one brute-force minute from 10.0.0.9 against 10.0.0.5:22 (two identical rows = dupes)
        "f1,10.0.0.9,10.0.0.5,22,6,4/7/2017 2:00,10,2,500,100,SSH-Patator\n",
        "f1,10.0.0.9,10.0.0.5,22,6,4/7/2017 2:00,10,2,500,100,SSH-Patator\n",
        # benign browsing in the same minute (kept only when benign_keep=1)
        "f2,10.0.0.9,10.0.0.5,80,6,4/7/2017 2:00:30,5,5,300,300,BENIGN\n",
        # all-NaN padding row: no label -> dropped
        ",,,,,,,5,,,\n",
        # Inf in a numeric column -> sanitized to 0, counted as a fix
        "f3,10.0.0.9,10.0.0.5,22,6,4/7/2017 2:01,1,1,Infinity,20,SSH-Patator\n",
        # latin-1 label survives the read
        "f4,10.0.1.7,10.0.0.5,80,6,4/7/2017 2:02,2,2,40,40,Web Attack \x96 XSS\n",
    ]
    path = _csv(tmp, rows)

    report: dict[str, int] = {}
    events = sorted(load(path, benign_keep=1.0, report=report), key=lambda e: e.record_id)
    assert report["rows_seen"] == 6, report
    assert report["rows_dropped_duplicate"] == 1, report
    assert report["rows_dropped_unlabeled"] == 1, report
    assert report["numeric_fixes"] == 1, report
    assert len(events) == 4, [e.record_id for e in events]

    brute = next(e for e in events if e.kind == "auth_failure")
    assert brute.timestamp == datetime(2017, 7, 4, 14, 0), brute.timestamp  # "2:00" is 14:00
    assert brute.entity == "10.0.0.5:22"
    assert "1 flows from 10.0.0.9 to 10.0.0.5:22 in 60 s, mean 12 pkts, 600 payload bytes" == brute.message
    assert brute.record_id == "10.0.0.9-22-10.0.0.5-ssh_patator-20170704T1400"
    web = next(e for e in events if e.kind == "web_attack")
    assert "Web Attack \x96 XSS" not in web.message  # labels never leak into Jev-visible text
    assert all("inf" not in e.message.lower() and "nan" not in e.message.lower() for e in events)

    # record ids are stable across benign sampling (evidence must survive resampling)
    report_a: dict[str, int] = {}
    ids_a = {e.record_id for e in load(path, benign_keep=0.0, report=report_a)}
    ids_b = {e.record_id for e in load(path, benign_keep=1.0, seed=99)}
    assert report_a["benign_dropped"] == 1
    assert {i for i in ids_a if "benign" not in i} <= ids_b or ids_a - {"benign-flow"} == ids_b - {"benign-flow"}
    assert any(i.endswith("-benign-20170704T1400") for i in ids_b)  # benign flow aggregated under its label


def check_hadoop(tmp: Path):
    app = "application_1445182159119_0002"
    archive = tmp / "Hadoop.zip"
    container = (
        "2015-10-19 14:26:28,867 WARN [main] org.apache.hadoop.mapred.YarnChild: "
        "Exception running child : org.apache.hadoop.util.DiskChecker$DiskErrorException: no dir\n"
        "java.io.IOException: no valid local directory\n"
        "\tat org.apache.hadoop.util.DiskChecker.checkDir(DiskChecker.java:1)\n"
        "2015-10-19 14:26:28,977 INFO [main] org.apache.hadoop.mapred.MapTask: Starting flush\n"
        "a line that matches no log format\n"
    )
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr(f"{app}/container_1_0001_01_000001.log", container)
        zf.writestr(
            f"{app}/container_1_0001_01_000002.log",
            "2015-10-19 14:26:29,000 INFO [main] org.apache.hadoop.mapred.MapTask: done\n",
        )
        # A second app attempt restarts container numbers at 000001, so ids must carry the attempt.
        zf.writestr(
            f"{app}/container_1_0001_02_000001.log",
            "2015-10-19 14:32:15,000 INFO [main] org.apache.hadoop.mapred.MapTask: retry\n",
        )

    rows = parse_app(archive, app)
    ids = [r["record_id"] for r in rows]
    assert ids == [
        "hdp-01-000001-00001",
        "hdp-01-000001-00004",
        "hdp-01-000002-00001",
        "hdp-02-000001-00001",
    ], ids
    assert len(set(ids)) == len(ids), "a restart must not merge two containers' ids"
    assert rows[0]["kind"] == "disk_error"
    assert "no valid local directory" in rows[0]["message"], "the stack frame must survive"  # folded in
    assert rows == sorted(rows, key=lambda r: r["timestamp"])

    try:
        parse_app(archive, "application_missing")
    except ValueError as e:
        assert "fetch --dataset hadoop" in str(e), e
    else:
        raise AssertionError("a missing application must raise, not return an empty list")


def check_logfile_jsonl(tmp: Path):
    path = tmp / "checkout-api.jsonl"
    path.write_text(
        '{"timestamp": "2017-07-04T14:00:00", "entity": "redis-cache", "kind": "cache_miss",'
        ' "message": "hit ratio 12%", "record_id": "ca_001", "source": "redis-cache"}\n'
        'not json at all\n'
        '{"timestamp": "2017-07-04T14:01:00", "entity": "checkout-api", "message": "no kind", "record_id": "ca_002"}\n'
        '{"timestamp": "2017-07-04T14:02:00", "entity": "checkout-api", "kind": "error",'
        ' "message": "payments timeout", "record_id": "ca_003"}\n'
        '{"timestamp": "2017-07-04T14:03:00Z", "entity": "checkout-api", "kind": "error",'
        ' "message": "utc-stamped log line", "record_id": "ca_004"}\n',
        encoding="utf-8",
    )
    events, problems = load_all(path, source_name="checkout-api")
    assert len(events) == 3, problems
    assert problems == [
        "line 2: not valid JSON (Expecting value)",
        "line 3: missing field 'kind'",
    ], problems
    assert events[0].source == "redis-cache"  # explicit source field wins
    assert events[1].source == "checkout-api"  # fallback to source_name
    # #24: a `Z` timestamp is read as wall-clock time, never dropped as a bad row.
    assert events[2].timestamp.tzinfo is None and events[2].timestamp.hour == 14


def check_logfile_csv(tmp: Path):
    path = tmp / "deploy.csv"
    path.write_text(
        "ts,entity,kind,message,record_id\n"
        "04/07/2017 13:20,checkout-api,deploy,v1.9.2 ships new eviction policy,d_001\n",
        encoding="utf-8",
    )
    mapping = FieldMap(timestamp="ts", time_format="%d/%m/%Y %H:%M")
    events, problems = load_all(path, mapping, source_name="deploy")
    assert not problems, problems
    assert len(events) == 1
    assert events[0].timestamp == datetime(2017, 7, 4, 13, 20)
    assert events[0].kind == "deploy"

    required = FieldMap().signature()
    assert required == ("timestamp", "entity", "kind", "message", "record_id")


def check_connector_surface(tmp: Path):
    """#59: the config file and the Python API are two surfaces of the same parser, so rows must match."""
    config = read_connector(Path("connectors/app-log.json"))
    result = run_connector(config)
    api_events, api_problems = load_all(
        Path("connectors/samples/app-log.jsonl"),
        config.field_map,
        source_name=config.source_name,
        kind_rules=config.kind_rules,
    )
    fields = lambda e: (e.timestamp, e.source, e.entity, e.kind, e.message, e.record_id)
    assert [fields(e) for e in result.events] == [fields(e) for e in api_events]
    assert result.problems == api_problems == ["line 4: not valid JSON (Expecting value)"], result.problems
    # ordered rules: level ERROR wins, then the message regex, then the default; kind column absent
    assert [e.kind for e in result.events] == ["info", "error", "timeout", "deploy", "info"], result.events
    assert all(e.source == "checkout-api" for e in result.events)

    # without rules the kind column passes through, identical to a plain load
    kinded = tmp / "kinded.jsonl"
    kinded.write_text(
        '{"timestamp": "2017-07-04T14:00:00", "entity": "e", "kind": "cache_miss",'
        ' "message": "m", "record_id": "k1"}\n',
        encoding="utf-8",
    )
    plain_config_path = tmp / "plain.json"
    plain_config_path.write_text(json.dumps({"input": str(kinded), "source": "s"}), encoding="utf-8")
    fallback = run_connector(read_connector(plain_config_path))
    direct, direct_problems = load_all(kinded, source_name="s")
    assert [fields(e) for e in fallback.events] == [fields(e) for e in direct] and not direct_problems
    assert fallback.events[0].kind == "cache_miss"


def check_connector_validation(tmp: Path):
    """#59: --check fails naming the exact config field, never a bare 'bad config'."""
    sample = Path("connectors/samples/app-log.jsonl")

    def config_with(**overrides) -> Path:
        base = {
            "input": str(sample),
            "field_map": {"timestamp": "ts", "entity": "service", "message": "msg", "record_id": "id"},
            "kind_rules": [{"default": "info"}],
        }
        base.update(overrides)
        path = tmp / f"cfg-{len(list(tmp.glob('cfg-*.json')))}.json"
        path.write_text(json.dumps(base), encoding="utf-8")
        return path

    broken_format = read_connector(
        config_with(field_map={"timestamp": "ts", "time_format": "%d/%m/%Y %H:%M", "entity": "service",
                               "message": "msg", "record_id": "id"})
    )
    errors = check_connector(broken_format)
    assert any("field_map.time_format" in e and "does not parse" in e for e in errors), errors

    missing_column = read_connector(
        config_with(field_map={"timestamp": "ts", "entity": "service", "message": "nope", "record_id": "id"},
                    kind_rules=[{"host": "1.2.3.4", "kind": "net"}, {"default": "info"}])
    )
    errors = check_connector(missing_column)
    assert any("field_map.message: no column 'nope'" in e for e in errors), errors
    assert any("kind_rules[0]: no column 'host'" in e for e in errors), errors

    try:
        read_connector(config_with(kind_rules=[{"message": "/timeout[/", "kind": "x"}]))
    except ConnectorError as e:
        assert "kind_rules[0].message: bad regex" in str(e), e
    else:
        raise AssertionError("a bad regex must be a ConnectorError naming the rule")

    # a top-level typo must fail at read time, naming the key (#71)
    for typo in ({"kind_rule": [{"default": "info"}]}, {"sources": "app"}, {"Field_Map": {}}):
        try:
            read_connector(config_with(**typo))
        except ConnectorError as e:
            assert list(typo)[0] in str(e) and "unknown top-level key" in str(e), str(e)
        else:
            raise AssertionError(f"a top-level typo must be rejected: {typo}")
    annotated_path = config_with(_comment="hand-mapped app log")
    annotated = read_connector(annotated_path)
    assert annotated.name == annotated_path.stem, "an annotation key must not change the config"

    # a UTF-8 BOM is a Windows editor artifact, never a config or data error (#59)
    bom_sample = tmp / "bom-sample.jsonl"
    bom_sample.write_text('{ "ts": "2026-11-27T10:00:00", "service": "s", "msg": "m", "id": "b-1" }\n', encoding="utf-8-sig")
    bom_config = tmp / "bom.json"
    bom_config.write_text(
        json.dumps({
            "input": str(bom_sample),
            "source": "bom",
            "field_map": {"timestamp": "ts", "entity": "service", "message": "msg", "record_id": "id"},
            "kind_rules": [{"default": "info"}],
        }),
        encoding="utf-8-sig",
    )
    result = run_connector(read_connector(bom_config))
    assert len(result.events) == 1 and not result.problems, (result.events, result.problems)
    # the plain load surface must agree with the connector surface on the same file
    bom_kinded = tmp / "bom-kinded.jsonl"
    bom_kinded.write_text(
        '{ "timestamp": "2026-11-27T10:00:00", "entity": "e", "kind": "cache_miss",'
        ' "message": "m", "record_id": "b-2" }\n',
        encoding="utf-8-sig",
    )
    plain, plain_problems = load_all(bom_kinded)
    assert len(plain) == 1 and not plain_problems, (plain, plain_problems)

    for bad in (
        {"input": ""},
        {"input": "x", "format": "parquet"},
        {"input": "x", "field_map": {"tiimestamp": "t"}},
        {"input": "x", "kind_rules": [{"kind": "k"}, {"default": "d"}]},
        {"input": "x", "kind_rules": [{"default": "d"}, {"level": "E", "kind": "k"}]},
        {"input": "x", "field_map": {"kind": "k"}, "kind_rules": [{"default": "info"}]},
    ):
        path = tmp / f"bad-{len(list(tmp.glob('bad-*.json')))}.json"
        path.write_text(json.dumps(bad), encoding="utf-8")
        try:
            read_connector(path)
        except ConnectorError:
            pass
        else:
            raise AssertionError(f"a malformed config must raise: {bad}")


def check_convert_cli(tmp: Path):
    """#59: the command writes adapter-readable events.jsonl, reports skips, and exits non-zero on failure."""
    out = tmp / "converted" / "events.jsonl"
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert cli_main(["convert", "--connector", "app-log", "--out", str(out)]) == 0
    assert "skipped line 4: not valid JSON" in err.getvalue(), err.getvalue()
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [r["record_id"] for r in rows] == ["app-001", "app-002", "app-003", "app-004", "app-005"]
    assert rows[2]["kind"] == "timeout" and rows[0]["source"] == "checkout-api"
    back, back_problems = load_all(out)
    assert not back_problems and len(back) == 5, back_problems

    out_capture = io.StringIO()
    with contextlib.redirect_stdout(out_capture), contextlib.redirect_stderr(io.StringIO()):
        assert cli_main(["convert", "--connector", "app-log", "--check"]) == 0
    assert "check ok: app-log" in out_capture.getvalue(), out_capture.getvalue()

    broken = tmp / "broken-ts.json"
    broken.write_text(
        json.dumps({
            "input": str(Path("connectors/samples/app-log.jsonl")),
            "field_map": {"timestamp": "ts", "time_format": "%d/%m/%Y %H:%M", "entity": "service",
                          "message": "msg", "record_id": "id"},
            "kind_rules": [{"default": "info"}],
        }),
        encoding="utf-8",
    )
    err = io.StringIO()
    with contextlib.redirect_stderr(err):
        assert cli_main(["convert", "--connector", str(broken), "--check"]) == 1
    assert "field_map.time_format" in err.getvalue(), err.getvalue()

    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert cli_main(["convert", "--connector", "no-such-connector", "--check"]) == 1
    assert "no connector" in err.getvalue(), err.getvalue()

    # a glob matching no file fails at run_connector, after the pure read - still a clean message
    nomatch = tmp / "nomatch.json"
    nomatch.write_text(
        json.dumps({
            "input": str(tmp / "no-dir" / "*.jsonl"),
            "field_map": {"timestamp": "ts", "entity": "service", "message": "msg", "record_id": "id"},
            "kind_rules": [{"default": "info"}],
        }),
        encoding="utf-8",
    )
    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert cli_main(["convert", "--connector", str(nomatch), "--out", str(tmp / "never.jsonl")]) == 1
    text = err.getvalue()
    assert "convert failed: input: no file matches" in text and "Traceback" not in text, text

    with contextlib.redirect_stderr(io.StringIO()) as err:
        assert cli_main(["convert", "--connector", "app-log"]) == 2
    assert "--out is required" in err.getvalue(), err.getvalue()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as raw:
        tmp = Path(raw)
        check_parse_timestamp()
        check_kind_for_label()
        check_cicids_pipeline(tmp)
        check_hadoop(tmp)
        check_logfile_jsonl(tmp)
        check_logfile_csv(tmp)
        check_connector_surface(tmp)
        check_connector_validation(tmp)
        check_convert_cli(tmp)
    print("adapters: ok")
