"""Session-scoped release readiness workflow around Bot Mode's async DM transport."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Mapping
from functools import wraps
import threading

from tools import release_readiness

_state_locks: dict[str, threading.RLock] = {}
_state_locks_guard = threading.Lock()


def _serialized_session(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        key = str(_state_path(kwargs["home"], kwargs["session_id"]).resolve())
        with _state_locks_guard:
            lock = _state_locks.setdefault(key, threading.RLock())
        with lock:
            return fn(*args, **kwargs)
    return wrapped


def _correlated_report(raw: str, workflow_id: str) -> Mapping[str, Any]:
    # CLI progress and warnings surround stdout. Decode complete JSON objects,
    # never a substring guessed from a claim; reject conflicting correlated reports.
    decoder = json.JSONDecoder()
    candidates = []
    for match in re.finditer(r"(?m)^\s*\{", raw):
        try:
            value, _ = decoder.raw_decode(raw[match.start():].lstrip())
        except ValueError:
            continue
        if isinstance(value, Mapping):
            value = value.get("reply") or value.get("output") or value
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except ValueError:
                continue
        if isinstance(value, Mapping):
            value = value.get("release_review") or value
        if isinstance(value, Mapping) and value.get("workflow_id") == workflow_id:
            candidates.append(value)
    if len(candidates) != 1:
        raise WorkflowError("Exactly one correlated JSON report is required in actual process output")
    return candidates[0]


def _has_evidence(value: Any) -> bool:
    try:
        return bool(release_readiness._http_urls(value, "evidence_urls"))
    except (ValueError, TypeError):
        return False


class WorkflowError(ValueError):
    pass


def _state_path(home: str | os.PathLike, session_id: str) -> Path:
    if not isinstance(session_id, str) or not session_id:
        raise WorkflowError("A session id is required for release workflow state")
    safe = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    root = Path(home) / "release-readiness" / safe
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root / "workflows.json"


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}


def _save(path: Path, state: dict[str, Any]) -> None:
    fd, tmp = tempfile.mkstemp(prefix="workflow-", dir=path.parent, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(state, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _terminal_chief_failure(item: dict[str, Any], workflow_id: str, receipt: Mapping[str, Any]) -> dict[str, Any]:
    required = list(item.get("required_checks", []))
    card = {"status": "completed", "workflow_id": workflow_id, "chief": item.get("chief"),
            "release": item.get("release"), "readiness": "inconclusive",
            "checks": [{"id": cid, "status": "could_not_run", "performed_by": "", "evidence_urls": [], "detail": "Chief process exited before verification."} for cid in required],
            "review": {"status": "incomplete", "receipt_verified": False}, "missing_checks": [],
            "unresolved_checks": required, "recommendation": "Do not ship; Chief process exited before producing a successful release report.",
            "error": None, "detail": f"Chief process ended with exit_code={receipt.get('exit_code')} and completion_reason={receipt.get('completion_reason')}; stdout retained only in the process receipt."}
    item.update(status="completed", final=card)
    return card


@_serialized_session
def capture_completion(*, home: str | os.PathLike, session_id: str, proc_id: str,
                       snapshot: Mapping[str, Any]) -> bool:
    """Persist a real process completion snapshot against its exact workflow process id."""
    if not isinstance(snapshot, Mapping) or snapshot.get("status") not in {"completion", "exited"}:
        return False
    path = _state_path(home, session_id)
    state = _load(path)
    found = False
    for item in state.values():
        if not isinstance(item, dict) or item.get("status") != "queued":
            continue
        target = None
        if item.get("process_id") == proc_id:
            target = "completion_receipt"
        elif item.get("review_process_id") == proc_id and item.get("review_status") == "queued":
            target = "review_completion_receipt"
        else:
            target = next((f"specialist_completion_receipt:{name}" for name, spec in item.get("specialist_runs", {}).items()
                           if spec.get("process_id") == proc_id and spec.get("status") == "queued"), None)
        if target is None:
            continue
        item[target] = {
            "process_id": proc_id, "exit_code": snapshot.get("exit_code"),
            "completion_reason": snapshot.get("completion_reason"), "output": str(snapshot.get("output") or ""),
        }
        found = True
        if target == "completion_receipt" and (snapshot.get("exit_code") != 0 or snapshot.get("completion_reason", "exited") != "exited"):
            workflow_id = next((wid for wid, candidate in state.items() if candidate is item), "")
            _terminal_chief_failure(item, workflow_id, item[target])
    if found:
        _save(path, state)
    return found


@_serialized_session
def start(*, home: str | os.PathLike, session_id: str, chiefs_path: str | os.PathLike,
          release: str, evidence_urls: list[str], required_checks: list[str], dispatch) -> dict[str, Any]:
    request = release_readiness.build_release_request(
        release, evidence_urls, required_checks, chiefs_path=chiefs_path,
    )
    payload = {"action": "start", "release": release, "workflow_id": request["workflow_id"],
               "evidence_urls": evidence_urls, "required_checks": required_checks}
    raw = dispatch(request["chief"], json.dumps(request, ensure_ascii=False))
    if isinstance(raw, Mapping):
        ack = dict(raw)
    else:
        try:
            ack = json.loads(raw)
        except (ValueError, TypeError):
            ack = {"error": "Transport returned an invalid acknowledgement"}
    item = {**payload, "chief": request["chief"], "status": "queued" if ack.get("status") == "queued" else "unavailable",
            "delivery_id": ack.get("delivery_id"), "process_id": ack.get("process_id"), "ack": ack,
            "evidence_urls": list(evidence_urls), "required_checks": list(required_checks)}
    path = _state_path(home, session_id)
    state = _load(path)
    state[request["workflow_id"]] = item
    _save(path, state)
    return {"status": item["status"], "chief": item["chief"], "workflow_id": request["workflow_id"],
            "delivery_id": item["delivery_id"], "process_id": item["process_id"], "specialist_process_ids": [],
            "readiness": "pending", "checks": [], "review": None, "missing_checks": [], "unresolved_checks": [],
            "recommendation": "pending", "detail": "Queued hand-off; this is not a delivery receipt." if item["status"] == "queued" else "Chief hand-off unavailable; no automatic resend."}


@_serialized_session
def finalize(*, home: str | os.PathLike, session_id: str, workflow_id: str,
             result: Mapping[str, Any] | None = None, delivery_id: str | None = None,
             delivered_message: str | None = None, reviewer_receipt: Mapping[str, Any] | None = None,
             dispatch=None) -> dict[str, Any]:
    # `result` is retained for the existing entry-point call shape, but is ignored: only
    # the completion snapshot correlated to the recorded process id is authoritative.
    path = _state_path(home, session_id)
    state = _load(path)
    item = state.get(workflow_id)
    if not isinstance(item, dict):
        raise WorkflowError("No matching release workflow exists in this session")
    if item.get("status") == "completed":
        if isinstance(item.get("final"), Mapping):
            return dict(item["final"])
        raise WorkflowError("Completed release workflow has no persisted final result")
    if item.get("status") != "queued":
        raise WorkflowError("Release hand-off was not queued")
    proc_id = item.get("process_id")
    if not proc_id:
        raise WorkflowError("No correlated delivery process id was recorded")
    receipt = item.get("completion_receipt")
    if not isinstance(receipt, Mapping):
        from tools.process_registry import process_registry
        proc = process_registry.get(proc_id)
        if proc is None or not getattr(proc, "exited", False):
            raise WorkflowError("Chief delivery process has not completed")
        snapshot = process_registry._exit_snapshot(proc, "exited")
        receipt = {"process_id": proc_id, "exit_code": snapshot.get("exit_code"),
                   "completion_reason": snapshot.get("completion_reason"), "output": snapshot.get("output", "")}
        item["completion_receipt"] = dict(receipt)
        _save(path, state)
    if receipt.get("process_id") != proc_id:
        raise WorkflowError("Completion receipt process id does not match this workflow")
    if receipt.get("exit_code") != 0 or receipt.get("completion_reason", "exited") != "exited":
        card = _terminal_chief_failure(item, workflow_id, receipt)
        _save(path, state)
        return card
    raw = str(receipt.get("output") or "").strip()
    request = {"workflow_id": workflow_id, "required_checks": item["required_checks"]}
    try:
        result = _correlated_report(raw, workflow_id)
        normalized = release_readiness.validate_release_result(request, result)
    except (WorkflowError, release_readiness.ReleaseReadinessError):
        card = _terminal_chief_failure(item, workflow_id, {**receipt, "completion_reason": "invalid_correlated_report"})
        _save(path, state)
        return card
    checker_id = "reality-checker"
    from tools.bot_mode_dm import _resolve_local_name
    from tools.bot_mode_probe import _hermes_root, _roster

    root = _hermes_root(Path(home))
    roster = [name for name, _ in _roster(root)]

    def profile_id(name: str) -> str:
        target = name.strip().lstrip("@")
        return _resolve_local_name(target, roster, root) or target.casefold()

    chief_id = profile_id(item["chief"])
    reviewer_profile_id = profile_id(checker_id)
    performers = {profile_id(check["performed_by"]) for check in normalized["checks"]}

    # Chief coordinates the work. Only a separate specialist receipt can substantiate a check.
    specialists = item.setdefault("specialist_runs", {})
    grouped = {}
    for check in normalized["checks"]:
        if check["status"] not in {"passed", "failed"}:
            continue
        performer = profile_id(check["performed_by"])
        if not performer or performer == chief_id:
            check.update(status="could_not_run", evidence_urls=[],
                         detail="No separate Testing specialist execution receipt for this check.")
        elif performer != reviewer_profile_id:
            grouped.setdefault(performer, []).append(check["id"])
    for name, check_ids in grouped.items():
        spec = specialists.get(name)
        if spec is None:
            ack = {}
            if dispatch is not None:
                try:
                    response = dispatch(name, json.dumps({"type": "SPECIALIST-REQUEST", "workflow_id": workflow_id,
                        "specialist": name, "release": item["release"], "check_ids": check_ids,
                        "evidence_urls": item["evidence_urls"], "chief_report": result,
                        "authorized_scope": "Read-only assigned release checks using supplied evidence and relevant tests. No deployment, publication, spending, destructive changes or permission changes.",
                        "instructions": "Actually perform assigned checks. Return JSON workflow_id, checks [{id,performed_by,status,evidence_urls,detail}]. Set performed_by to your exact named profile; include evidence only for checks actually executed."}, ensure_ascii=False))
                    ack = dict(response) if isinstance(response, Mapping) else json.loads(response)
                except Exception:
                    ack = {}
            available = ack.get("status") == "queued" and ack.get("process_id") and ack.get("delivery_id")
            spec = specialists[name] = {"status": "queued" if available else "unavailable", "check_ids": check_ids,
                "process_id": ack.get("process_id"), "delivery_id": ack.get("delivery_id"), "ack": ack}
            if spec.get("status") != "queued":
                for check in normalized["checks"]:
                    if check.get("id") in check_ids:
                        check.update(status="could_not_run", evidence_urls=[], detail=f"Specialist {name} unavailable; execution not verified.")
        if spec.get("status") != "queued":
            for check in normalized["checks"]:
                if check.get("id") in check_ids:
                    check.update(status="could_not_run", evidence_urls=[], detail=f"Specialist {name} unavailable; execution not verified.")
        receipt = item.get(f"specialist_completion_receipt:{name}")
        if spec.get("status") == "queued" and not isinstance(receipt, Mapping):
            from tools.process_registry import process_registry
            proc = process_registry.get(spec["process_id"])
            if proc is not None and getattr(proc, "exited", False):
                snap = process_registry._exit_snapshot(proc, "exited")
                receipt = {"process_id": spec["process_id"], "exit_code": snap.get("exit_code"),
                    "completion_reason": snap.get("completion_reason"), "output": snap.get("output", "")}
                item[f"specialist_completion_receipt:{name}"] = receipt
                spec["completion_receipt"] = receipt
        if spec.get("status") == "queued" and isinstance(receipt, Mapping):
            specialist_result = None
            if receipt.get("process_id") == spec.get("process_id") and receipt.get("exit_code") == 0 and receipt.get("completion_reason", "exited") == "exited":
                try: specialist_result = _correlated_report(str(receipt.get("output") or ""), workflow_id)
                except (ValueError, TypeError): pass
            reports = specialist_result.get("checks") if isinstance(specialist_result, Mapping) else None
            returned = {c["id"]: c for c in reports if isinstance(c, Mapping) and isinstance(c.get("id"), str)} if isinstance(reports, list) else {}
            for check in normalized["checks"]:
                if check.get("id") in check_ids:
                    report = returned.get(check["id"])
                    if (not report or report.get("id") != check.get("id") or report.get("performed_by") != name
                            or report.get("status") != check.get("status")
                            or not _has_evidence(report.get("evidence_urls", []))):
                        check.update(status="could_not_run", evidence_urls=[], detail=f"Specialist {name} did not return matching execution evidence.")
                    else:
                        check["evidence_urls"] = list(report["evidence_urls"])
                        check["execution_process_id"] = spec["process_id"]
    pending_specialists = [spec["process_id"] for name, spec in specialists.items() if spec.get("status") == "queued"
                           and not isinstance(item.get(f"specialist_completion_receipt:{name}"), Mapping)]
    if pending_specialists:
        _save(path, state)
        return {"status": "pending", "workflow_id": workflow_id, "chief": item["chief"], "release": item["release"],
                "readiness": "pending", "checks": normalized["checks"], "specialist_process_ids": pending_specialists,
                "missing_checks": normalized["missing_checks"], "unresolved_checks": normalized["unresolved_checks"],
                "recommendation": "Pending specialist completion receipts; do not ship."}

    # Persist execution downgrades in every subsequent validation; never restore a
    # Chief assertion over an unavailable or mismatching specialist receipt.
    result = {**result, "checks": normalized["checks"]}
    normalized = release_readiness.validate_release_result(request, result)

    if chief_id == reviewer_profile_id or reviewer_profile_id in performers:
        item["review_status"] = "inconclusive"
        if chief_id == reviewer_profile_id:
            item["review_error"] = "Testing chief and Reality Checker resolve to the same profile. Assign distinct profiles and restart the review."
        else:
            item["review_error"] = "Reality Checker performed a required check; independent review is not possible. Reassign that check to a specialist and restart the review."
        card = {"status": "completed", "workflow_id": workflow_id, "chief": item["chief"],
                "release": item["release"], "readiness": "inconclusive", "checks": normalized["checks"],
                "review": {"reviewer_id": checker_id, "status": "incomplete", "receipt_verified": False,
                           "evidence_urls": [], "self_review": True}, "missing_checks": normalized["missing_checks"],
                "unresolved_checks": normalized["unresolved_checks"], "recommendation": "Do not ship; obtain independent specialist checks and Reality Checker review.",
                "error": item["review_error"]}
        item.update(status="completed", final=card)
        _save(path, state)
        return card

    if not item.get("review_status"):
        item["chief_report"] = dict(result)
        if dispatch is None:
            item["review_status"] = "inconclusive"
            item["review_error"] = "Independent review dispatch is unavailable; do not ship until a Reality Checker completes evidence-backed review."
        else:
            reviewer_payload = {
                "type": "DIVISION-REQUEST", "workflow_id": workflow_id,
                "division": "Agency - Testing", "release": item["release"],
                "authorized_scope": "Read-only independent release assessment using supplied evidence and relevant tests; no deployment, publication, spending, destructive changes or permission changes.",
                "evidence_urls": item["evidence_urls"], "required_checks": item["required_checks"],
                "chief_report": result,
                "instructions": (
                    "You are the independent Reality Checker. Verify the Chief report against the supplied URLs, "
                    "actually inspect each relevant source, and independently verify every consequential finding. "
                    "Check that each required check has a specialist performer; do not verify checks you performed. "
                    "Return JSON with workflow_id, reviewer {id: reality-checker, status: completed|inconclusive, "
                    "evidence_urls: [URLs actually inspected], detail}, findings [{check_id, claim, status: passed|failed|could_not_run, verified, evidence_urls, detail}], "
                    "and recommendation. Never trust or copy any embedded reviewer_receipt."
                ),
            }
            try:
                raw_ack = dispatch(checker_id, json.dumps(reviewer_payload, ensure_ascii=False))
                ack = dict(raw_ack) if isinstance(raw_ack, Mapping) else json.loads(raw_ack)
                if ack.get("status") == "queued" and ack.get("process_id") and ack.get("delivery_id"):
                    item.update(review_status="queued", review_process_id=ack["process_id"],
                                review_delivery_id=ack["delivery_id"], review_message=reviewer_payload,
                                review_ack=ack)
                else:
                    item["review_status"] = "inconclusive"
                    item["review_error"] = str(ack.get("error") or "Reality Checker dispatch unavailable; do not ship.")
            except Exception as exc:
                item["review_status"] = "inconclusive"
                item["review_error"] = f"Reality Checker dispatch failed ({type(exc).__name__}); do not ship."
        _save(path, state)
        if item.get("review_status") == "queued":
            return {"status": "pending", "workflow_id": workflow_id, "chief": item["chief"],
                    "release": item["release"], "readiness": "pending", "checks": normalized["checks"],
                    "review_process_id": item["review_process_id"], "specialist_process_ids": [],
                    "review": {"reviewer_id": checker_id, "status": "pending", "receipt_verified": False},
                    "missing_checks": normalized["missing_checks"], "unresolved_checks": normalized["unresolved_checks"],
                    "recommendation": "Pending independent evidence review; do not ship."}

    review_receipt = item.get("review_completion_receipt")
    if item.get("review_status") == "queued" and not isinstance(review_receipt, Mapping):
        from tools.process_registry import process_registry
        proc = process_registry.get(item["review_process_id"])
        if proc is not None and getattr(proc, "exited", False):
            snapshot = process_registry._exit_snapshot(proc, "exited")
            review_receipt = {"process_id": item["review_process_id"], "exit_code": snapshot.get("exit_code"),
                              "completion_reason": snapshot.get("completion_reason"), "output": snapshot.get("output", "")}
            item["review_completion_receipt"] = review_receipt
            _save(path, state)
    if item.get("review_status") == "queued" and not isinstance(review_receipt, Mapping):
        return {"status": "pending", "workflow_id": workflow_id, "chief": item["chief"],
                "release": item["release"], "readiness": "pending", "checks": normalized["checks"],
                "review_process_id": item["review_process_id"], "specialist_process_ids": [],
                "review": {"reviewer_id": checker_id, "status": "pending", "receipt_verified": False},
                "recommendation": "Pending independent evidence review; do not ship."}
    review_result = None
    if isinstance(review_receipt, Mapping):
        if (review_receipt.get("process_id") == item.get("review_process_id") and review_receipt.get("exit_code") == 0
                and review_receipt.get("completion_reason", "exited") == "exited"):
            try:
                review_result = _correlated_report(str(review_receipt.get("output") or ""), workflow_id)
            except (ValueError, TypeError):
                review_result = None
    verified = False
    if isinstance(review_result, Mapping) and review_result.get("workflow_id") == workflow_id:
        review = review_result.get("reviewer")
        raw_findings = review_result.get("findings")
        findings = raw_findings if isinstance(raw_findings, list) else []
        check_status = {c.get("id"): c.get("status") for c in normalized["checks"]}
        contradictory = [f for f in findings if isinstance(f, Mapping) and isinstance(f.get("check_id"), str) and f["check_id"] in check_status
                         and f.get("status") != check_status[f.get("check_id")]]
        all_findings_evidenced = bool(findings) and all(
            isinstance(f, Mapping) and f.get("verified") is True
            and isinstance(f.get("check_id"), str) and isinstance(f.get("status"), str)
            and f["status"] in {"passed", "failed", "could_not_run"}
            and _has_evidence(f.get("evidence_urls", []))
            for f in findings
        ) and set(item["required_checks"]).issubset({f.get("check_id") for f in findings if isinstance(f, Mapping)})
        review_urls = review.get("evidence_urls") if isinstance(review, Mapping) else None
        verified = (isinstance(review, Mapping) and review.get("id") == checker_id
                    and review.get("status") == "completed" and _has_evidence(review_urls)
                    and all_findings_evidenced and not contradictory and chief_id != reviewer_profile_id and reviewer_profile_id not in performers)
        if verified:
            result = {**result, "reviewer": dict(review), "performers": result.get("performers", {})}
            normalized = release_readiness.validate_release_result(request, result)
            # The reviewing specialist supplies evidence, not Chief's recommendation.
            if normalized["readiness"] != "ready":
                normalized["recommendation"] = "Do not ship; required checks failed or remain unresolved."
            elif not normalized["recommendation"].strip():
                normalized["recommendation"] = "All required checks and independent review passed. Chief must make the final release decision."
    if isinstance(review_result, Mapping) and isinstance(review_result.get("findings"), list):
        status_map = {c.get("id"): c.get("status") for c in normalized["checks"]}
        normalized["review"]["findings"] = [dict(f, reason="Reality Checker finding contradicts normalized Chief check status")
            if f.get("check_id") in status_map and f.get("status") != status_map[f.get("check_id")] else dict(f)
            for f in review_result["findings"] if isinstance(f, Mapping) and isinstance(f.get("check_id"), str)]
        if any(f.get("status") == "failed" for f in normalized["review"]["findings"]):
            normalized["readiness"] = "not_ready"
    if not verified:
        normalized["readiness"] = "not_ready" if normalized["readiness"] == "not_ready" else "inconclusive"
        normalized["review"]["status"] = "incomplete"
        normalized["review"]["receipt_verified"] = False
        normalized["recommendation"] = "Do not ship; independent Reality Checker receipt is missing, invalid, or lacks completed evidence-backed review. " + str(item.get("review_error") or "Review completion may still be pending or unavailable.")
    else:
        normalized["review"]["receipt_verified"] = True
    normalized["chief"] = item["chief"]
    normalized["workflow_id"] = workflow_id
    normalized["status"] = "completed"
    normalized["release"] = item["release"]
    normalized["error"] = None
    item["final"] = normalized
    item["status"] = "completed"
    item["review_status"] = "completed" if verified else item.get("review_status", "inconclusive")
    _save(path, state)
    return normalized
