"""Generate the synthetic-vpn events.jsonl deterministically (no external dataset).

    PYTHONPATH=src python scenarios/synthetic-vpn/generate.py

A CA rotation drops the old intermediate CA from one VPN concentrator's trust store, so
its TLS handshakes fail before any password is checked. The obvious "credential
stuffing" is wrong: the failures are pre-auth certificate errors, the same users log in
on the second concentrator, and the IdP sees no bad passwords.
Committed output, auditable script.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from pathlib import Path

START = datetime(2026, 11, 29, 13, 0)
OUT = Path(__file__).parent / "events.jsonl"

events: list[dict] = []


def add(when: datetime, source: str, entity: str, kind: str, message: str) -> None:
    """Append one event; record_id is the append order, so inserting mid-list renumbers the file."""
    events.append(
        {
            "timestamp": when.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source,
            "entity": entity,
            "kind": kind,
            "message": message,
            "record_id": f"vp-{len(events) + 1:04d}",
        }
    )


def minute(offset: int, second: int = 0) -> datetime:
    """`offset` minutes after the 13:00 window start; wall clock only, no zone conversion."""
    return START + timedelta(minutes=offset, seconds=second)


# --- the rotation, and the handshakes that stop ------------------------------
add(minute(5), "pki", "concentrator-1", "trust_change",
    "intermediate CA corp-issuing-2024 removed from concentrator-1 trust store (rotation to corp-2026)")
add(minute(6), "vpn", "concentrator-1", "tls_error",
    "concentrator-1: TLS handshake failed, unknown CA (client cert signed by corp-issuing-2024)")
add(minute(7), "vpn", "concentrator-1", "tls_error",
    "concentrator-1: 312 handshakes failed in 60 s, all before any credential was sent")

# --- the SOC sees an auth-failure spike (the obvious story) ------------------
add(minute(10), "soc", "vpn", "alert",
    "SOC alert: VPN authentication failures 1 482 in 5 min, above the credential-stuffing threshold")
add(minute(12), "vpn", "concentrator-1", "auth_failure",
    "concentrator-1: 1 482 login attempts logged as failed (no password prompt reached)")

# --- the discriminator: same user, other concentrator, password fine --------
add(minute(15), "helpdesk", "u-4471", "ticket",
    "12 calls: 'certificate error' on VPN; users say their password works on the webmail")
add(minute(20), "vpn", "concentrator-2", "auth_ok",
    "concentrator-2: u-4471 authenticated with password + TOTP (same credentials that fail on -1)")
add(minute(24), "vpn", "concentrator-2", "auth_ok",
    "concentrator-2: u-5102, u-3318, u-7720 authenticated; concentrator-2 still trusts corp-issuing-2024")

add(minute(35), "vpn", "concentrator-1", "tls_error",
    "concentrator-1: 4 138 handshakes failed in 10 min, still unknown CA")
add(minute(40), "idp", "idp", "auth_ok",
    "IdP: 0 bad-password events in the last hour; every failure arrived without a password")
add(minute(50), "soc", "vpn", "alert",
    "SOC triage: no successful logins from unusual geographies, no locking of targeted accounts")
add(minute(55), "soc", "u-3318", "account_locked",
    "u-3318 locked by the SOC auto-response after 20 'failed' logins (all certificate errors)")

add(minute(60), "helpdesk", "u-4471", "ticket",
    "second wave of calls, 41 users: same certificate error, all on the concentrator-1 profile")
add(minute(75), "vpn", "concentrator-1", "tls_error",
    "concentrator-1: 9 204 failed handshakes since 13:05")

# --- the fix, and the same users connecting --------------------------------
add(minute(120), "pki", "concentrator-1", "trust_change",
    "corp-issuing-2024 re-added to concentrator-1 trust store (both CAs trusted during rotation)")
add(minute(125), "vpn", "concentrator-1", "auth_ok",
    "concentrator-1: 300 sessions established in 60 s, certificate chain accepted")
add(minute(130), "soc", "vpn", "alert",
    "SOC alert closed: failures stop at 15:05, no credential reset performed")
add(minute(140), "helpdesk", "u-4471", "ticket",
    "callbacks resolved; nobody had to reset a password")

# --- background: logins that work all afternoon on the other concentrator ---
for i in range(24):
    add(minute(8 + i * 9, 20), "vpn", "concentrator-2", "auth_ok",
        f"concentrator-2: routine login u-{2000 + i} with password + TOTP")

OUT.write_text("".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events))
print(f"wrote {len(events)} events to {OUT}")
