"""Build and evaluate evidence-backed release handoffs without external dependencies.

Public API:
    build_release_request(release, evidence_urls, required_checks, *, workflow_id=None)
    validate_release_result(request, result)

The builder reads the installed division-chief registry at
``~/.hermes/division-chiefs.json`` (or an explicitly supplied path) to resolve
Agency - Testing. Evaluation never treats an unsupported claim as evidence.
"""
from __future__ import annotations

from datetime import datetime, timezone, UTC
import json
from pathlib import Path
import uuid
from urllib.parse import urlparse
from typing import Any, Iterable, Mapping


class ReleaseReadinessError(ValueError):
    """Raised when a release handoff request is malformed or cannot be routed."""


def _http_urls(values: Iterable[str], field: str) -> list[str]:
    if isinstance(values, (str, bytes)):
        raise ReleaseReadinessError(f"{field} must be a list of HTTP(S) URLs")
    output: list[str] = []
    for value in values:
        if not isinstance(value, str):
            raise ReleaseReadinessError(f"{field} entries must be URLs")
        try:
            parsed = urlparse(value)
        except ValueError as exc:
            raise ReleaseReadinessError(f"Invalid evidence URL: {value!r}") from exc
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ReleaseReadinessError(f"Invalid evidence URL: {value!r}")
        output.append(value)
    return output


def resolve_testing_chief(chiefs_path: str | Path) -> str:
    """Return the chief id for the ``Agency - Testing`` registry division."""
    try:
        data = json.loads(Path(chiefs_path).read_text(encoding="utf-8"))
        chief = data["Agency - Testing"]["chief"]
    except (OSError, json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ReleaseReadinessError("Could not resolve Agency - Testing chief") from exc
    if not isinstance(chief, str) or not chief.strip():
        raise ReleaseReadinessError("Agency - Testing chief must be a non-empty id")
    return chief


def build_release_request(
    release: str,
    evidence_urls: Iterable[str],
    required_checks: Iterable[str],
    *,
    chiefs_path: str | Path,
    workflow_id: str | None = None,
) -> dict[str, Any]:
    """Create a uniquely identified DIVISION-REQUEST handoff for a release.

    The returned message routes through the actual Agency - Testing chief;
    instructions require specialist checks, independent Reality Checker review,
    and a final Chief recommendation. ``workflow_id`` is injectable for tests.
    """
    if not isinstance(release, str) or not release.strip():
        raise ReleaseReadinessError("release must be a non-empty string")
    evidence = _http_urls(evidence_urls, "evidence_urls")
    if isinstance(required_checks, (str, bytes)):
        raise ReleaseReadinessError("required_checks must be a list of check ids")
    checks = list(required_checks)
    if not checks or any(not isinstance(item, str) or not item.strip() for item in checks):
        raise ReleaseReadinessError("required_checks must contain non-empty check ids")
    if len(set(checks)) != len(checks):
        raise ReleaseReadinessError("required_checks must be unique")
    chief = resolve_testing_chief(chiefs_path)
    identifier = workflow_id or f"release-{uuid.uuid4().hex}"
    if not isinstance(identifier, str) or not identifier.strip():
        raise ReleaseReadinessError("workflow_id must be a non-empty string")
    return {
        "type": "DIVISION-REQUEST",
        "workflow_id": identifier,
        "division": "Agency - Testing",
        "chief": chief,
        "release": release,
        "evidence_urls": evidence,
        "required_checks": checks,
        "authorized_scope": "Read-only release assessment using supplied evidence and relevant tests; no deployment, publication, spending, destructive changes or permission changes.",
        "participation": "Relevant Testing specialists, then independent Reality Checker review; report unavailable specialists explicitly.",
        "instructions": (
            "Assign relevant specialists to perform every required check and cite only "
            "evidence they actually inspected. The Reality Checker must independently "
            "review consequential findings and must not verify a check they performed. "
            "The Chief must provide the final recommendation. Return structured JSON with the exact workflow_id from this request: "
            "checks [{id, performed_by, status: passed|failed|could_not_run, evidence_urls: [...], "
            "detail}], reviewer {id, status, evidence_urls: [...], detail}, and "
            "recommendation. Never fabricate evidence."
        ),
    }


def validate_release_result(
    request: Mapping[str, Any], result: Mapping[str, Any]
) -> dict[str, Any]:
    """Validate reported checks and independent review; return normalized readiness.

    ``passed``/``failed`` checks without valid evidence become
    ``could_not_run``. Missing required checks and incomplete/self-review prevent
    readiness. A failed evidenced check yields ``not_ready``; otherwise gaps or
    unavailable independent review yield ``inconclusive``; only fully evidenced,
    independently reviewed passing checks yield ``ready``.
    """
    required = request.get("required_checks", [])
    if not isinstance(required, list) or not all(isinstance(i, str) for i in required):
        raise ReleaseReadinessError("request.required_checks must be a list of ids")
    raw_checks = result.get("checks", [])
    if not isinstance(raw_checks, list):
        raise ReleaseReadinessError("result.checks must be a list")
    normalized: dict[str, dict[str, Any]] = {}
    for raw in raw_checks:
        if not isinstance(raw, Mapping) or not isinstance(raw.get("id"), str):
            continue
        check_id = raw["id"]
        if check_id not in required:
            continue
        if check_id in normalized:
            raise ReleaseReadinessError(f"Duplicate check id: {check_id}")
        status = raw.get("status")
        evidence_value = raw.get("evidence_urls", [])
        try:
            evidence = _http_urls(evidence_value, f"checks[{check_id}].evidence_urls")
        except (ReleaseReadinessError, TypeError):
            evidence = []
        if not isinstance(status, str) or status not in {"passed", "failed", "could_not_run"}:
            status = "could_not_run"
        if status in {"passed", "failed"} and not evidence:
            status = "could_not_run"
        normalized[check_id] = {
            "id": check_id,
            "status": status,
            "evidence_urls": evidence,
            "detail": str(raw.get("detail", "")),
            "performed_by": str(raw.get("performed_by", "")),
        }
    missing = [check for check in required if check not in normalized]
    failed = [check["id"] for check in normalized.values() if check["status"] == "failed"]
    unresolved = [check["id"] for check in normalized.values() if check["status"] == "could_not_run"]

    review = result.get("reviewer")
    reviewer_id = review.get("id") if isinstance(review, Mapping) else None
    review_status = review.get("status") if isinstance(review, Mapping) else None
    review_urls: list[str] = []
    if isinstance(review, Mapping):
        try:
            review_urls = _http_urls(review.get("evidence_urls", []), "reviewer.evidence_urls")
        except (ReleaseReadinessError, TypeError):
            review_urls = []
    performers = result.get("performers", {})
    performed_by = {
        item.get("id"): item.get("performed_by")
        for item in raw_checks
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    self_review = bool(reviewer_id and any(performed_by.get(cid) == reviewer_id for cid in required))
    independent_review = (
        reviewer_id == "reality-checker"
        and all(performed_by.get(cid) for cid in required)
        and not self_review
        and review_status == "completed"
        and bool(review_urls)
        and isinstance(performers, Mapping)
    )
    if failed:
        readiness = "not_ready"
    elif missing or unresolved or not independent_review:
        readiness = "inconclusive"
    else:
        readiness = "ready"
    return {
        "readiness": readiness,
        "checks": [normalized[key] for key in required if key in normalized],
        "missing_checks": missing,
        "unresolved_checks": unresolved,
        "failed_checks": failed,
        "review": {
            "reviewer_id": reviewer_id,
            "status": "completed" if independent_review else "incomplete",
            "evidence_urls": review_urls,
            "self_review": self_review,
        },
        "recommendation": str(result.get("recommendation", "")),
        "validated_at": datetime.now(UTC).isoformat(),
    }
