import hashlib
import json

import pytest
from fastapi import HTTPException

from hermes_cli.web_routers.release_review import read_workflow_status


def test_reads_only_correlated_card_fields_without_mutating_state(tmp_path):
    session_id, workflow_id = "session-1", "workflow-1"
    folder = tmp_path / "release-readiness" / hashlib.sha256(session_id.encode()).hexdigest()
    folder.mkdir(parents=True)
    path = folder / "workflows.json"
    original = {workflow_id: {"stdout": "secret", "final": {"status": "completed", "readiness": "inconclusive",
        "detail": "early failure detail", "error": None,
        "checks": [{"id": "tests", "status": "could_not_run", "detail": "failed early", "evidence_urls": ["secret"]}]}}}
    path.write_text(json.dumps(original), encoding="utf-8")
    actual = read_workflow_status(tmp_path, session_id, workflow_id)
    assert actual == {"status": "completed", "workflow_id": workflow_id, "readiness": "inconclusive",
                      "checks": [{"id": "tests", "status": "could_not_run", "detail": "failed early", "evidence_urls": []}],
                      "missing_checks": [], "unresolved_checks": [], "failed_checks": [],
                      "error": None, "detail": "early failure detail"}
    assert json.loads(path.read_text(encoding="utf-8")) == original


def test_pending_and_wrong_session_or_workflow(tmp_path):
    session_id, workflow_id = "s", "w"
    folder = tmp_path / "release-readiness" / hashlib.sha256(session_id.encode()).hexdigest()
    folder.mkdir(parents=True)
    (folder / "workflows.json").write_text(json.dumps({workflow_id: {"status": "queued"}}), encoding="utf-8")
    assert read_workflow_status(tmp_path, session_id, workflow_id) == {"status": "pending", "workflow_id": workflow_id}
    with pytest.raises(HTTPException) as exc:
        read_workflow_status(tmp_path, "other", workflow_id)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException):
        read_workflow_status(tmp_path, session_id, "missing")
