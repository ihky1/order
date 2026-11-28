"""Self-checks for the redaction layer (#58). Run: python tests/test_redact.py"""
import json
import tempfile
from pathlib import Path

from order.custom import run_upload
from order.redact import Redactor
from order.runner import validate_result

SAMPLE = (
    "mail admin@corp.io, host 10.1.2.3, token=abc123, "
    "uuid 123e4567-e89b-12d3-a456-426614174000, app 1445182159119, "
    "at 2017-07-04T14:00:00 port 8080 status 500"
)
CSV = (
    "record_id,timestamp,source,entity,kind,message,noise\n"
    "u-1,2026-01-01T10:00:00,app,api,http_200,baseline ok,false\n"
    "u-2,2026-01-01T10:01:00,app,api,http_200,baseline ok 2,false\n"
    "u-3,2026-01-01T10:02:00,app,api,http_200,baseline ok 3,false\n"
    "u-4,2026-01-01T10:03:00,db,db-1,timeout,timeout from 10.1.2.3 for admin@corp.io,false\n"
    "u-5,2026-01-01T10:03:10,db,db-1,timeout,token=abc123 rejected by db-1,false\n"
    "u-6,2026-01-01T10:03:20,db,db-1,timeout,attempt 1445182159119 timed out,false\n"
    "u-7,2026-01-01T10:04:00,app,api,http_200,recovered,false\n"
)
BLAME = "The v2.4.1 deploy broke checkout"
SECRETS = ("admin@corp.io", "10.1.2.3", "abc123", "1445182159119", "123e4567-e89b-12d3-a456-426614174000")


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
    return json.dumps(
        {
            "hypothesis_id": "timeout:db-1",
            "verdict": "confirmed",
            "confidence": 0.83,
            "rejected": ["obvious-blame"],
            "discriminator": None,
            "chain": [{"claim": "The first timeout names the failing dependency.", "record_id": "u-4"}],
        }
    )


def check_patterns():
    text = Redactor().text(SAMPLE)
    for secret in SECRETS:
        assert secret not in text, f"{secret} survived: {text}"
    assert "<email:1>" in text and "<ip:1>" in text and "<token:1>" in text, text
    assert "<uuid:1>" in text and "<id:1>" in text, text
    # A timestamp, a port and a status code are evidence, not identity: they must survive.
    for kept in ("2017-07-04T14:00:00", "8080", "500"):
        assert kept in text, f"{kept} was redacted: {text}"


def check_stability():
    redactor = Redactor()
    once = redactor.text("10.0.0.5 and 10.0.0.6 and 10.0.0.5")
    assert once == "<ip:1> and <ip:2> and <ip:1>", once
    assert redactor.report() == {"ip": 2}, redactor.report()
    again = redactor.text(once)
    assert again == once, "a placeholder must never be redacted twice"
    assert Redactor().text("10.0.0.5") == "<ip:1>", "numbering restarts per run"


def check_payloads():
    sent = {}

    def jev(payload):
        sent["jev"] = json.dumps(payload)
        return stub_jev(payload)

    def llm(messages, *_):
        sent["llm"] = json.dumps(messages)
        return stub_llm(messages)

    with tempfile.TemporaryDirectory() as raw:
        result = run_upload("incident.csv", CSV, BLAME, cache_dir=Path(raw), redact=True,
                            jev_transport=jev, llm_transport=llm)
    assert set(sent) == {"jev", "llm"}, sent
    for layer, payload in sent.items():
        for secret in SECRETS[:4]:
            assert secret not in payload, f"{secret} reached the {layer} payload"
        assert "<ip:1>" in payload, f"{layer} received no redacted address"

    assert validate_result(result) == [], validate_result(result)
    assert result["citations"][0]["record_id"] == "u-4", "records stay clickable after redaction"
    assert result["verdict"]["root_cause"] == "timeout affecting db-1", result["verdict"]
    report = result["meta"]["redacted"]
    assert report["email"] == 1 and report["ip"] == 1 and report["token"] >= 1, report

    with tempfile.TemporaryDirectory() as raw:
        plain = run_upload("incident.csv", CSV, BLAME, cache_dir=Path(raw),
                           jev_transport=stub_jev, llm_transport=stub_llm)
    assert "redacted" not in plain["meta"], "an unredacted run must not claim to be redacted"


if __name__ == "__main__":
    check_patterns()
    check_stability()
    check_payloads()
    print("redact: ok")
