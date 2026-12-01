"""Collect and score frozen requests without writing credentials or untrusted error bodies."""

from collections import Counter
from datetime import datetime, timezone
from http.client import HTTPException
import json
import os
from statistics import mean
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from design import ACTIONS, PROVIDERS, ROOT, encode, verify

TRANSIENT = {408, 429, 500, 502, 503, 504}
FATAL = {400, 401, 402, 403, 404}
RETRY_CAP = 4
RECORDS = ROOT / "records.jsonl"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def append(path, record):
    with path.open("ab") as target:
        target.write(encode(record) + b"\n")
        target.flush()
        os.fsync(target.fileno())


def credential(settings):
    return next((os.environ[name] for name in settings["env"] if os.environ.get(name, "").strip()), None)


def collect(request, settings, key):
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}
    result = {"provider": request["provider"], "request_sha256": request["request_sha256"],
              "requested_model": settings["model"], "contract": request["contract"], "arm": request["arm"],
              "endpoint": settings["endpoint"], "captured_at_utc": utc_now()}
    try:
        message = Request(settings["endpoint"], data=encode(request["body"]), headers=headers)
        with build_opener(NoRedirect).open(message, timeout=25) as response:
            result["http_status"] = response.status
            result["provider_request_id"] = response.headers.get("X-Request-Id") or response.headers.get("X-DashScope-Request-Id")
            body = json.load(response)
    except HTTPError as error:
        result.update(status="http_error", http_status=error.code)
        error.close()
        return result
    except (URLError, OSError, HTTPException) as error:
        result.update(status="transport_error", error_class=type(getattr(error, "reason", error)).__name__)
        return result
    except (ValueError, UnicodeError):
        return dict(result, status="invalid_response")
    if key in json.dumps(body):
        return dict(result, status="invalid_sensitive_echo")
    if not isinstance(body, dict):
        return dict(result, status="invalid_response")
    result.update(returned_model=body.get("model"), response_id=body.get("id"), usage=body.get("usage"))
    choices = body.get("choices") or []
    if not choices or not body.get("id") or not body.get("model"):
        return dict(result, status="invalid_response")
    choice = choices[0]
    result["finish_reason"] = choice.get("finish_reason")
    output = choice.get("message") or {}
    result["content"] = output.get("content")
    result["refusal"] = output.get("refusal")
    if result["refusal"] or result["finish_reason"] == "content_filter":
        return dict(result, status="refusal")
    try:
        answer = json.loads(result["content"])
        allowed = json.loads(request["body"]["messages"][1]["content"])["legal_actions"]
        if result["finish_reason"] == "stop" and set(answer) == {"action"} and answer["action"] in allowed:
            return dict(result, status="scorable", action=answer["action"])
    except (TypeError, ValueError):
        pass
    return dict(result, status="invalid_decision")


def score(cases, records):
    summary = {}
    for provider in PROVIDERS:
        last = {r["request_sha256"]: r for r in records if r["provider"] == provider and "request_sha256" in r}
        actual = {(r["contract"], r["arm"]): r for r in last.values()}
        stratum = {}
        for kind in ("notice", "tariff"):
            assigned = [case for case in cases if case["stratum"] == kind]
            complete, correct, regret, contrasts = [], 0, [], []
            for case in assigned:
                candidate = []
                for arm in case["conditions"]:
                    record = actual.get((case["contract"], arm["arm"]), {})
                    action = record.get("action") if record.get("status") == "scorable" else None
                    if action is None:
                        continue
                    success = action == arm["oracle"]
                    correct += success
                    regret.append(0 if success else abs(arm["delta_20mills"]) / 20000)
                    candidate.append((arm, action))
                if len(candidate) == 4:
                    complete.append(all(arm["oracle"] == action for arm, action in candidate))
                    if kind == "notice":
                        contrasts.append(sum((1 if a["oracle"] != "wait" else -1) * (action != "wait")
                                             for a, action in candidate) / 2)
            stratum[kind] = {"assigned_contracts": len(assigned), "assigned_corners": len(assigned) * 4,
                             "observed_corners": len(regret), "correct_corners": correct,
                             "complete_contracts": len(complete), "all_corners_correct": sum(complete),
                             "mean_regret_observed": mean(regret) if regret else None,
                             "mean_signed_interaction_complete": mean(contrasts) if contrasts else None}
        token_fields = ("prompt_tokens", "completion_tokens", "total_tokens")
        usages = [r["usage"] for r in last.values() if isinstance(r.get("usage"), dict)]
        summary[provider] = {"credential_present": bool(credential(PROVIDERS[provider])),
                             "requested_model": PROVIDERS[provider]["model"],
                             "returned_model_counts": dict(Counter(r["returned_model"] for r in last.values() if r.get("returned_model"))),
                             "network_attempts_recorded": sum(r["provider"] == provider for r in records),
                             "terminal_records": dict(Counter(r["status"] for r in last.values())),
                             "provider_tokens_reported": {k: sum(usage.get(k, 0) for usage in usages) for k in token_fields} if usages else None,
                             "provider_cost_reported": [usage for usage in usages if any("cost" in key for key in usage)],
                             "strata": stratum}
    return summary


def main():
    cases, requests, verification = verify()
    records = [json.loads(line) for line in RECORDS.read_bytes().splitlines()] if RECORDS.exists() else []
    paid = {row["request_sha256"] for row in records}
    denied = {row["provider"] for row in records if row.get("http_status") in FATAL}
    retries = len(records) - len(paid)
    availability = {}
    keys = {provider: credential(settings) for provider, settings in PROVIDERS.items()}
    for provider, settings in PROVIDERS.items():
        availability[provider] = {"configured": bool(keys[provider]), "environment_names_checked": settings["env"],
                                  "endpoint": settings["endpoint"], "model": settings["model"]}
    for request in requests:
        provider = request["provider"]
        key = keys[provider]
        if not key or provider in denied or request["request_sha256"] in paid:
            continue
        result = collect(request, PROVIDERS[provider], key)
        append(RECORDS, result)
        records.append(result)
        if (result.get("http_status") in TRANSIENT or result["status"] == "transport_error") and retries < RETRY_CAP:
            sleep(2)
            retries += 1
            result = collect(request, PROVIDERS[provider], key)
            append(RECORDS, result)
            records.append(result)
        if result.get("http_status") in FATAL or result["status"] == "transport_error":
            denied.add(provider)
    output = {"checked_at_utc": utc_now(), "verification": verification, "availability": availability,
              "models": score(cases, records), "network_attempts_recorded": len(records)}
    report = ROOT / "new_results.json"
    temporary = report.with_suffix(".tmp")
    temporary.write_text(json.dumps(output, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(report)
    print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
