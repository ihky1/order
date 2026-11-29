"""Self-checks for the bring-your-own-incident lane (#50, #69). Run: python tests/test_custom.py"""
import tempfile
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from order.custom import (
    IncidentError,
    RunError,
    build_scenario,
    incident_url,
    parse_events,
    parse_incident,
    run_upload,
)
from order.runner import validate_result

CSV = (
    "record_id,timestamp,source,entity,kind,message,noise\n"
    "u-1,2026-01-01T10:00:00,app,api,http_200,baseline ok,false\n"
    "u-2,2026-01-01T10:01:00,app,api,http_200,baseline ok 2,false\n"
    "u-3,2026-01-01T10:02:00,app,api,http_200,baseline ok 3,false\n"
    "u-4,2026-01-01T10:03:00,db,db-1,timeout,connection timeout 1,false\n"
    "u-5,2026-01-01T10:03:10,db,db-1,timeout,connection timeout 2,false\n"
    "u-6,2026-01-01T10:03:20,db,db-1,timeout,connection timeout 3,false\n"
    "u-7,2026-01-01T10:04:00,app,api,http_200,recovered,false\n"
)
BLAME = "The v2.4.1 deploy broke checkout"


def stub_jev(payload):
    criteria = payload["questions"]["best_explanation"]["criteria"]
    probabilities = {key: (0.9 if "timeout" in key else 0.04) for key in criteria}
    return 200, {
        "model": "test-jev",
        "answers": {
            "best_explanation": {
                "type": "choice",
                "choice": next(key for key in criteria if "timeout" in key),
                "confidence": 0.9,
                "probabilities": probabilities,
            },
            "fits_anything": {"type": "noul", "noul": 0.72},
            "explains_all": {"type": "noul", "noul": 0.03},
        },
    }


def stub_llm(messages, *_):
    return json_dumps_verdict()


def json_dumps_verdict():
    import json

    return json.dumps(
        {
            "hypothesis_id": "timeout:db-1",
            "verdict": "confirmed",
            "confidence": 0.83,
            "rejected": ["obvious-blame"],
            "discriminator": None,
            "chain": [
                {"claim": "The timeouts start with the burst.", "record_id": "u-4",
                 "effect_at": "2026-01-01T10:03:20"},
                # #76: one row outside the timeout kind; timeouts alone would be circular.
                {"claim": "Traffic still reached the API while calls timed out.", "record_id": "u-3",
                 "effect_at": "2026-01-01T10:03:20"},
            ],
        }
    )


def check_parse_ok():
    events = parse_events("incident.csv", CSV)
    assert [e.record_id for e in events] == [f"u-{i}" for i in range(1, 8)], events
    assert events[0].timestamp.isoformat() == "2026-01-01T10:00:00"


def check_parse_errors():
    broken = CSV.replace("u-5,2026-01-01T10:03:10", "u-5,not-a-timestamp")
    try:
        parse_events("incident.csv", broken)
    except RunError as e:
        assert "1 broken row(s)" in str(e) and "line 6" in str(e) and "incident.csv" in str(e), str(e)
    else:
        raise AssertionError("a broken row must fail the upload with its line number, not skip it")

    try:
        parse_events("incident.txt", CSV)
    except RunError as e:
        assert "unsupported" in str(e), str(e)
    else:
        raise AssertionError("a non csv/jsonl upload must be named as unsupported")

    header_only = "record_id,timestamp,source,entity,kind,message,noise\n"
    try:
        parse_events("incident.csv", header_only)
    except RunError as e:
        assert "no events found" in str(e), str(e)
    else:
        raise AssertionError("an empty upload must fail, never reach the pipeline")

    dupes = CSV + "u-1,2026-01-01T10:05:00,app,api,http_200,duplicate id,false\n"
    try:
        parse_events("incident.csv", dupes)
    except RunError as e:
        assert "duplicate record ids" in str(e), str(e)
    else:
        raise AssertionError("duplicate ids would let one citation answer for two events")

    oversized = CSV + "".join(
        f"x-{i},2026-01-01T10:00:00,app,api,http_200,filler,false\n" for i in range(5200)
    )
    try:
        parse_events("incident.csv", oversized)
    except RunError as e:
        assert "over the" in str(e) and "row limit" in str(e), str(e)
    else:
        raise AssertionError("the row cap must hold")


def check_build_scenario():
    events = parse_events("incident.csv", CSV)
    scenario = build_scenario(events, BLAME, "incident.csv")
    assert scenario.id.startswith("upload-incident-"), scenario.id
    assert scenario.obvious_explanation == BLAME
    assert scenario.domain_label == "your data"
    assert len(scenario.candidates) == 1, "the blame line is the only seed; bursts come from generate()"
    blame = scenario.candidates[0]
    assert blame.role == "distractor" and blame.kinds == (), blame
    assert scenario.start.isoformat() == "2026-01-01T10:00:00"
    assert scenario.end.isoformat() == "2026-01-01T10:04:00"


def check_run_upload():
    with tempfile.TemporaryDirectory() as raw:
        result = run_upload(
            "incident.csv", CSV, BLAME,
            cache_dir=Path(raw), jev_transport=stub_jev, llm_transport=stub_llm,
        )
    assert validate_result(result) == [], validate_result(result)
    assert result["scenario"]["domain_label"] == "your data"
    assert result["scenario"]["illustrative"] is False
    assert result["meta"]["offline"] is False, "user data has no recorded caches to replay"
    assert result["obvious"]["cause"] == BLAME, result["obvious"]
    assert result["obvious"]["verdict"] == "rejected"
    roles = {c["id"]: c["role"] for c in result["candidates"]}
    assert roles["obvious-blame"] == "distractor", roles
    assert "timeout:db-1" in roles and roles["timeout:db-1"] == "candidate", roles
    assert result["verdict"]["root_cause"] == "timeout affecting db-1", result["verdict"]
    blame_row = next(c for c in result["candidates"] if c["id"] == "obvious-blame")
    assert blame_row["supporting_event_ids"] == [], "no support may be invented for the blame line"
    assert blame_row["explains_all"] > 0, "the distractor row carries Jev's window-level explains_all"
    assert result["noul"] == {"fits_anything": 0.72, "explains_all": 0.03}
    assert result["citations"][0]["record_id"] == "u-4"
    assert result["citations"][0]["record_id"] in result["events"], "citations must open the user's rows"


def check_blame_required():
    try:
        run_upload("incident.csv", CSV, "   ", jev_transport=stub_jev, llm_transport=stub_llm)
    except RunError as e:
        assert "blame line is required" in str(e), str(e)
    else:
        raise AssertionError("an empty blame line must fail before any model call")


def check_parse_incident():
    incident = parse_incident(
        {
            "service": "checkout",
            "window_start": "2026-11-28T14:00",
            "window_end": "2026-11-28T14:30",
            "blame": "provider outage",
        }
    )
    assert incident == {
        "service": "checkout",
        "window_start": "2026-11-28T14:00:00",
        "window_end": "2026-11-28T14:30:00",
        "blame": "provider outage",
    }, incident

    query = dict(parse_qsl(urlsplit(incident_url(incident)).query))
    assert query == {
        "api": "1",
        "service": "checkout",
        "from": "2026-11-28T14:00:00",
        "to": "2026-11-28T14:30:00",
        "blame": "provider outage",
    }, query

    optional = parse_incident(
        {"service": "checkout", "window_start": "2026-11-28T14:00", "window_end": "2026-11-28T14:30"}
    )
    assert optional["blame"] == "", "a webhook may know the window but not the human story"

    cases = [
        ({"window_start": "2026-11-28T14:00", "window_end": "2026-11-28T14:30"}, "service"),
        ({"service": " ", "window_start": "2026-11-28T14:00", "window_end": "2026-11-28T14:30"}, "service"),
        ({"service": "checkout", "window_start": "yesterday", "window_end": "2026-11-28T14:30"}, "window_start"),
        ({"service": "checkout", "window_start": "2026-11-28T14:00", "window_end": "2026-11-28T13:00"}, "window_end"),
        ({"service": "checkout", "window_start": "2026-11-28T14:00+02:00", "window_end": "2026-11-28T14:30"}, "window_start"),
    ]
    for payload, field in cases:
        try:
            parse_incident(payload)
        except IncidentError as e:
            assert e.field == field, (payload, e.field, str(e))
        else:
            raise AssertionError(f"{payload} must be rejected on {field}, not silently accepted")


def check_upload_window():
    with tempfile.TemporaryDirectory() as raw:
        result = run_upload(
            "incident.csv", CSV, BLAME,
            cache_dir=Path(raw), jev_transport=stub_jev, llm_transport=stub_llm,
            service="checkout",
            window_start="2026-01-01T10:02:00",
            window_end="2026-01-01T10:03:30",
        )
    assert sorted(row["record_id"] for row in result["window"]) == ["u-3", "u-4", "u-5", "u-6"], result["window"]
    assert result["scenario"]["label"] == "Your incident — checkout", result["scenario"]
    assert result["verdict"]["root_cause"] == "timeout affecting db-1", result["verdict"]

    try:
        run_upload(
            "incident.csv", CSV, BLAME,
            window_start="2026-01-01T09:00", window_end="2026-01-01T09:30",
            jev_transport=stub_jev, llm_transport=stub_llm,
        )
    except IncidentError as e:
        assert e.field == "window_start" and "no events" in str(e), (e.field, str(e))
    else:
        raise AssertionError("a window with no events must fail, not analyze emptiness")

    try:
        run_upload(
            "incident.csv", CSV, BLAME,
            window_start="2026-01-01T10:03:00", window_end="2026-01-01T10:02:00",
            jev_transport=stub_jev, llm_transport=stub_llm,
        )
    except IncidentError as e:
        assert e.field == "window_end", e.field
    else:
        raise AssertionError("a reversed upload window must be named, not run")


if __name__ == "__main__":
    check_parse_ok()
    check_parse_errors()
    check_build_scenario()
    check_run_upload()
    check_blame_required()
    check_parse_incident()
    check_upload_window()
    print("custom: ok")
