"""Behavior contracts for evidence-backed release handoffs."""
import json

import pytest

from tools.release_readiness import (
    build_release_request,
    validate_release_result,
)


@pytest.fixture
def chiefs_file(tmp_path):
    path = tmp_path / "division-chiefs.json"
    path.write_text(json.dumps({"Agency - Testing": {"chief": "reality-checker"}}))
    return path


@pytest.fixture
def request_data(chiefs_file):
    return build_release_request(
        "v2.4.0",
        ["https://example.test/build/42"],
        ["unit-tests", "security-scan"],
        chiefs_path=chiefs_file,
        workflow_id="wf-release-test",
    )


def result_for(checks, *, reviewer=None, recommendation="Ship"):
    return {
        "checks": checks,
        "reviewer": reviewer or {
            "id": "reality-checker",
            "status": "completed",
            "evidence_urls": ["https://example.test/review/1"],
        },
        "performers": {"reality-checker": "reviewer", "engineer": "specialist"},
        "recommendation": recommendation,
    }


def passing_checks():
    return [
        {"id": check, "status": "passed", "performed_by": "api-tester", "evidence_urls": [f"https://example.test/{check}"], "detail": "verified"}
        for check in ("unit-tests", "security-scan")
    ]


def test_builds_routed_unique_division_request(chiefs_file):
    one = build_release_request("v1", [], ["tests"], chiefs_path=chiefs_file)
    two = build_release_request("v1", [], ["tests"], chiefs_path=chiefs_file)
    assert one["type"] == "DIVISION-REQUEST"
    assert one["division"] == "Agency - Testing"
    assert one["chief"] == "reality-checker"
    assert one["workflow_id"] != two["workflow_id"]
    assert "independently" in one["instructions"]


def test_all_checks_pass_with_independent_review_is_ready(request_data):
    report = validate_release_result(request_data, result_for(passing_checks()))
    assert report["readiness"] == "ready"
    assert report["missing_checks"] == []
    assert report["failed_checks"] == []


def test_failed_evidenced_check_is_not_ready(request_data):
    checks = passing_checks()
    checks[1]["status"] = "failed"
    report = validate_release_result(request_data, result_for(checks))
    assert report["readiness"] == "not_ready"
    assert report["failed_checks"] == ["security-scan"]


def test_missing_required_check_is_inconclusive(request_data):
    report = validate_release_result(request_data, result_for(passing_checks()[:1]))
    assert report["readiness"] == "inconclusive"
    assert report["missing_checks"] == ["security-scan"]


def test_pass_without_evidence_downgrades_to_could_not_run(request_data):
    checks = passing_checks()
    checks[0]["evidence_urls"] = []
    report = validate_release_result(request_data, result_for(checks))
    assert report["checks"][0]["status"] == "could_not_run"
    assert report["readiness"] == "inconclusive"


def test_invalid_evidence_url_does_not_support_pass(request_data):
    checks = passing_checks()
    checks[0]["evidence_urls"] = ["javascript:alert(1)"]
    report = validate_release_result(request_data, result_for(checks))
    assert report["checks"][0]["status"] == "could_not_run"


def test_self_review_prevents_ready(request_data):
    checks = passing_checks()
    for check in checks:
        check["performed_by"] = "reality-checker"
    report = validate_release_result(request_data, result_for(checks))
    assert report["readiness"] == "inconclusive"
    assert report["review"]["self_review"] is True
    assert report["review"]["status"] == "incomplete"


def test_unknown_check_performer_prevents_ready(request_data):
    checks = passing_checks()
    del checks[0]["performed_by"]
    report = validate_release_result(request_data, result_for(checks))
    assert report["readiness"] == "inconclusive"
    assert report["review"]["status"] == "incomplete"


def test_wrong_reviewer_cannot_replace_reality_checker(request_data):
    result = result_for(passing_checks())
    result["reviewer"]["id"] = "unrelated-agent"
    report = validate_release_result(request_data, result)
    assert report["readiness"] == "inconclusive"


def test_missing_independent_reviewer_prevents_ready(request_data):
    result = result_for(passing_checks())
    result["reviewer"] = None
    report = validate_release_result(request_data, result)
    assert report["readiness"] == "inconclusive"
    assert report["review"]["status"] == "incomplete"
