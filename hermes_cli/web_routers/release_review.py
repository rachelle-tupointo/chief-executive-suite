"""Read-only, profile-scoped status for the chat's release-review card."""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from hermes_cli.web_deps import late
from hermes_cli.web_routers._common import http_failure, scoped_to_thread

router = APIRouter()
_config_profile_scope = late("_config_profile_scope", "hermes_cli.web_server_profiles")


def read_workflow_status(home: Path, session_id: str, workflow_id: str) -> dict:
    """Read and project a single workflow; never create or modify its durable state file."""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", session_id) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", workflow_id):
        raise HTTPException(status_code=404, detail="Workflow not found")
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()
    state_path = home / "release-readiness" / digest / "workflows.json"
    try:
        with state_path.open("r", encoding="utf-8") as stream:
            state = json.load(stream)
    except (OSError, ValueError):
        raise HTTPException(status_code=404, detail="Workflow not found") from None
    # Durable state schema: map keyed by workflow id (accept a wrapper for forward compatibility).
    entries = state.get("workflows", state) if isinstance(state, dict) else {}
    item = entries.get(workflow_id) if isinstance(entries, dict) else None
    if not isinstance(item, dict):
        raise HTTPException(status_code=404, detail="Workflow not found")
    final = item.get("final")
    if not isinstance(final, dict):
        return {"status": "pending", "workflow_id": workflow_id}
    result = final.get("release_review", final)
    if not isinstance(result, dict):
        raise HTTPException(status_code=404, detail="Workflow not found")
    checks = []
    for check in result.get("checks", []):
        if isinstance(check, dict):
            checks.append({k: check[k] for k in ("id", "status", "detail") if isinstance(check.get(k), str)})
    response = {k: result[k] for k in ("status", "readiness", "release", "chief", "error", "detail", "recommendation") if isinstance(result.get(k), str) or (k == "error" and result.get(k) is None)}
    def links(value):
        from tools.release_readiness import _http_urls
        try:
            return _http_urls(value, "evidence_urls")
        except (ValueError, TypeError):
            return []
    for source, check in zip((c for c in result.get("checks", []) if isinstance(c, dict)), checks):
        check["evidence_urls"] = links(source.get("evidence_urls", []))
        if isinstance(source.get("performed_by"), str):
            check["performed_by"] = source["performed_by"]
    for key in ("missing_checks", "unresolved_checks", "failed_checks"):
        response[key] = [v for v in result.get(key, []) if isinstance(v, str)]
    review = result.get("review")
    if isinstance(review, dict):
        response["review"] = {k: review[k] for k in ("reviewer_id", "status", "receipt_verified") if k in review}
        response["review"]["evidence_urls"] = links(review.get("evidence_urls", []))
        response["review"]["findings"] = [{k: f[k] for k in ("check_id", "status", "verified", "detail", "reason") if k in f}
            | {"evidence_urls": links(f.get("evidence_urls", []))}
            for f in review.get("findings", []) if isinstance(f, dict)]
    response.update(status="completed", workflow_id=workflow_id, checks=checks)
    return response


@router.get("/api/release-review/{workflow_id}")
async def get_release_review_status(
    workflow_id: str,
    session_id: str = Query(..., min_length=1, max_length=200),
    profile: Optional[str] = None,
):
    """Return card-safe status for one workflow correlated to one session/profile."""
    with http_failure("GET /api/release-review/{workflow_id} failed", 500, "Failed to read workflow status"):
        def read():
            from hermes_constants import get_hermes_home
            with _config_profile_scope(profile):
                return read_workflow_status(Path(get_hermes_home()), session_id, workflow_id)
        return await scoped_to_thread(profile, read)
