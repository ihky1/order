# Jev (TypeSafe System One API) — verified example

Verified against the live API on 2026-11-28 (model `jev-1.14.0`).

`POST https://api.typesafe.ai/v1/systemone` with `Authorization: Bearer $TYPESAFE_API_KEY`.

## Request

```json
{
  "model": "jev-latest",
  "state": {
    "window": "2026-11-20 failure window, checkout cannot reach the payment gateway",
    "events": [
      {"timestamp": "2026-11-20T13:58:00Z", "source": "monitoring", "entity": "payments-gateway", "message": "TLS certificate expired at 13:58 UTC; automated renewal did not run"},
      {"timestamp": "2026-11-20T14:00:01Z", "source": "netflow", "entity": "checkout-1", "message": "handshake to payments-gateway.internal:443 rejected: certificate has expired"},
      {"timestamp": "2026-11-20T14:00:05Z", "source": "app_logs", "entity": "checkout-1", "message": "SSLError certificate verify failed (certificate has expired) calling /v2/charge"},
      {"timestamp": "2026-11-20T14:04:00Z", "source": "monitoring", "entity": "checkout-edge", "message": "5xx rate 12% on /checkout/complete"},
      {"timestamp": "2026-11-20T14:08:00Z", "source": "monitoring", "entity": "checkout-3", "message": "disk usage 81% on /var/log (warning threshold 80%)"}
    ],
    "obvious_explanation": "The deploy of checkout-service v2.4.1 at 13:52 broke checkout."
  },
  "questions": {
    "best_explanation": {
      "type": "choice",
      "criteria": {
        "tls_cert_expired": "The payment gateway TLS certificate expired, so TLS handshakes fail.",
        "bad_deploy": "The checkout-service v2.4.1 deploy introduced a payment bug.",
        "disk_full": "Disk filling up on checkout-3 breaks payments."
      }
    },
    "fits_anything": {
      "type": "noul",
      "instructions": "Answer yes only if at least one candidate accounts for the main failure events in the window.",
      "question": "Does any candidate explanation account for the events in the window?"
    },
    "explains_all": {
      "type": "noul",
      "instructions": "Answer yes only if the deploy alone would account for every event in the window, including the TLS and disk events.",
      "question": "Would the deploy of checkout-service v2.4.1 alone account for every event in the window?"
    }
  }
}
```

## Response

```json
{
  "model": "jev-1.14.0",
  "answers": {
    "best_explanation": {
      "type": "choice",
      "choice": "tls_cert_expired",
      "confidence": 1.0,
      "probabilities": {"tls_cert_expired": 1.0, "bad_deploy": 0.0, "disk_full": 0.0}
    },
    "fits_anything": {"type": "noul", "noul": 0.54},
    "explains_all": {"type": "noul", "noul": 0.02}
  },
  "usage": {"input_tokens": 829, "output_tokens": 88}
}
```

## API contract notes

- Body: `{model, state, questions}`. All questions are answered in one request.
- `choice`: the **keys of `criteria` are the alternatives**; values are one-line descriptions.
  Answer: `{choice, confidence, probabilities}` (probabilities keyed by criteria name).
- `noul`: needs `question` + `instructions` (a plain string). Answer: `{noul: p_yes}`.
  Reading: > 0.7 yes, < 0.3 no, in between = undecided.
- Errors: FastAPI-style validation detail; HTTP 400 for semantic issues (e.g. a `noul`
  without `criteria` or `instructions`), HTTP 422 for schema violations.
- Sanity check on the example: the model ranked the true cause at p=1.0, the deploy
  distractor at 0.0, and `explains_all` = 0.02 (the obvious explanation does not cover
  the TLS/disk events) — exactly the behaviour the anti-bias layer expects.
