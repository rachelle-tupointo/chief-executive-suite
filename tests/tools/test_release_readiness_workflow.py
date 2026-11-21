"""Backend tests for durable, correlated release workflow completion."""
import hashlib
import json
import pytest
from tools import release_readiness_workflow as workflow


def chief_registry(tmp_path):
    path = tmp_path / "division-chiefs.json"
    path.write_text(json.dumps({"Agency - Testing": {"chief": "testing-chief"}}), encoding="utf-8")
    return path


def start(tmp_path, ack=None, sid="session"):
    return workflow.start(home=tmp_path / "home", session_id=sid, chiefs_path=chief_registry(tmp_path),
        release="v1", evidence_urls=["https://example.test/evidence"], required_checks=["build"],
        dispatch=lambda *_: json.dumps(ack or {"status":"queued", "process_id":"proc-1", "delivery_id":"d1"}))


def output(started, reviewer=True):
    data = {"workflow_id": started["workflow_id"], "checks":[{"id":"build", "performed_by":"builder", "status":"passed", "evidence_urls":["https://example.test/evidence"]}],
        "reviewer":{"id":"reality-checker", "status":"completed", "evidence_urls":["https://example.test/evidence"]}, "recommendation":"ship"}
    if reviewer: data["reviewer_receipt"]={"workflow_id":started["workflow_id"], "reviewer_id":"reality-checker", "status":"completed"}
    return json.dumps(data)


def captured(tmp_path, started, body=None, pid="proc-1", code=0, reason="exited", sid="session"):
    assert workflow.capture_completion(home=tmp_path/"home", session_id=sid, proc_id=pid,
        snapshot={"status":"completion", "exit_code":code, "completion_reason":reason, "output":body or output(started)})


def review_output(started, **overrides):
    review = {"workflow_id": started["workflow_id"],
              "reviewer": {"id": "reality-checker", "status": "completed", "evidence_urls": ["https://example.test/evidence"]},
              "findings": [{"check_id": "build", "claim": "build passed", "status": "passed", "verified": True,
                            "evidence_urls": ["https://example.test/evidence"], "detail": "Inspected evidence."}],
              "recommendation": "ship"}
    review.update(overrides)
    return json.dumps(review)


def finalize(tmp_path, started, **kw):
    kw.setdefault("result", None)
    return workflow.finalize(home=tmp_path/"home", session_id="session", workflow_id=started["workflow_id"], **kw)


def queued_dispatch(payloads):
    def dispatch(target, message):
        payload = json.loads(message)
        payloads.append((target, payload))
        pid = "specialist-proc" if payload.get("type") == "SPECIALIST-REQUEST" else "review-proc"
        return {"status": "queued", "process_id": pid, "delivery_id": pid + "-delivery"}
    return dispatch


def test_queued_review_persists_correlated_ids_and_is_pending(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    payloads=[]
    result=finalize(tmp_path,s,dispatch=queued_dispatch(payloads))
    assert result["status"] == "pending" and result["readiness"] == "pending"
    assert payloads[0][0] == "builder"
    assert payloads[0][1]["type"] == "SPECIALIST-REQUEST"
    assert payloads[0][1]["workflow_id"] == s["workflow_id"]
    assert payloads[0][1]["check_ids"] == ["build"]
    state=workflow._load(workflow._state_path(tmp_path/"home","session"))[s["workflow_id"]]
    assert state["specialist_runs"]["builder"]["process_id"] == "specialist-proc"


def test_independent_review_completion_allows_ready_and_is_idempotent(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    q = finalize(tmp_path,s,dispatch=queued_dispatch([]))
    assert q["specialist_process_ids"] == ["specialist-proc"]
    specialist = {"workflow_id": s["workflow_id"], "checks": [{"id":"build", "performed_by":"builder", "status":"passed", "evidence_urls":["https://example.test/evidence"]}]}
    assert workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="specialist-proc",
        snapshot={"status":"completion", "exit_code":0, "completion_reason":"exited", "output":json.dumps(specialist)})
    finalize(tmp_path,s,dispatch=queued_dispatch([]))
    assert workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="review-proc",
        snapshot={"status":"completion", "exit_code":0, "completion_reason":"exited", "output":review_output(s)})
    result=finalize(tmp_path,s)
    assert result["status"] == "completed" and result["readiness"] == "ready"
    assert result["review"]["receipt_verified"] is True and result["chief"] == "testing-chief"
    again=finalize(tmp_path,s)
    assert again == result


@pytest.mark.parametrize("performer", ["testing-chief", "@TESTING-CHIEF", ""])
def test_chief_report_cannot_replace_a_specialist_receipt(tmp_path, performer):
    started = start(tmp_path)
    report = json.loads(output(started))
    report["checks"][0]["performed_by"] = performer
    captured(tmp_path, started, json.dumps(report))

    calls = []
    finalize(tmp_path, started, dispatch=queued_dispatch(calls))
    assert [target for target, _ in calls] == ["reality-checker"]
    captured(tmp_path, started, body=review_output(started), pid="review-proc")

    result = finalize(tmp_path, started)
    assert result["readiness"] == "inconclusive"
    assert not result["review"]["receipt_verified"]
    assert result["checks"][0]["status"] == "could_not_run"
    assert result["checks"][0]["evidence_urls"] == []


def test_embedded_chief_reviewer_receipt_is_never_trusted(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    result=finalize(tmp_path,s)
    assert result["readiness"] == "inconclusive" and not result["review"]["receipt_verified"]
    assert "Do not ship" in result["recommendation"]


def test_review_missing_evidence_or_wrong_workflow_fails_closed(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    d=queued_dispatch([]); finalize(tmp_path,s,dispatch=d)
    workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="specialist-proc", snapshot={"status":"completion","exit_code":0,"completion_reason":"exited","output":json.dumps({"workflow_id":s["workflow_id"],"checks":[{"id":"build","performed_by":"builder","status":"passed","evidence_urls":["https://example.test/evidence"]}]})})
    finalize(tmp_path,s,dispatch=d)
    invalid=review_output(s, workflow_id="wrong")
    assert workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="review-proc",
        snapshot={"status":"completion", "exit_code":0, "completion_reason":"exited", "output":invalid})
    result=finalize(tmp_path,s)
    assert result["readiness"] == "inconclusive" and not result["review"]["receipt_verified"]


def test_review_unavailable_is_inconclusive_and_recommends_no_ship(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    result=finalize(tmp_path,s,dispatch=lambda *_: {"status":"unavailable", "error":"no route"})
    assert result["readiness"] == "inconclusive" and "Do not ship" in result["recommendation"]


@pytest.mark.parametrize("chief", ["reality-checker", "@REALITY-CHECKER", "Testing Lead"])
def test_testing_chief_cannot_be_reviewer(tmp_path, chief, monkeypatch):
    registry = chief_registry(tmp_path)
    registry.write_text(json.dumps({"Agency - Testing": {"chief": chief}}), encoding="utf-8")
    home = tmp_path / "home"
    if chief == "Testing Lead":
        from tools import bot_mode_dm

        original = bot_mode_dm._resolve_local_name

        def resolve(target, roster, root):
            return "reality-checker" if target == chief else original(target, roster, root)

        monkeypatch.setattr(bot_mode_dm, "_resolve_local_name", resolve)
    started = workflow.start(
        home=home, session_id="session", chiefs_path=registry, release="v1", evidence_urls=[],
        required_checks=["build"],
        dispatch=lambda *_: {"status": "queued", "process_id": "proc-1", "delivery_id": "d1"},
    )
    captured(tmp_path, started)
    calls = []
    pending = finalize(tmp_path, started, dispatch=queued_dispatch(calls))
    assert pending["specialist_process_ids"] == ["specialist-proc"]
    specialist = json.loads(output(started))["checks"]
    captured(tmp_path, started, body=json.dumps({"workflow_id": started["workflow_id"], "checks": specialist}),
             pid="specialist-proc")

    result = finalize(tmp_path, started, dispatch=queued_dispatch(calls))

    assert [target for target, _ in calls] == ["builder"]
    assert result["status"] == "completed"
    assert result["checks"][0]["status"] == "passed"
    assert result["readiness"] == "inconclusive"
    assert result["review"]["self_review"]
    assert not result["review"]["receipt_verified"]
    assert "same profile" in result["error"]
    assert finalize(tmp_path, started) == result
    persisted = workflow._load(workflow._state_path(home, "session"))[started["workflow_id"]]
    assert "review_process_id" not in persisted


def test_reality_checker_cannot_review_own_required_check(tmp_path):
    s=start(tmp_path)
    data=json.loads(output(s)); data["checks"][0]["performed_by"]="reality-checker"
    captured(tmp_path,s,json.dumps(data))
    called=[]
    result=finalize(tmp_path,s,dispatch=lambda *args: called.append(args))
    assert result["readiness"] == "inconclusive" and result["review"]["self_review"]
    assert finalize(tmp_path, s) == result
    assert not called


def test_invalid_correlated_check_shape_persists_inconclusive(tmp_path):
    started = start(tmp_path)
    report = json.loads(output(started))
    report["checks"] = {"build": "passed"}
    captured(tmp_path, started, json.dumps(report))

    result = finalize(tmp_path, started)

    assert result["readiness"] == "inconclusive"
    assert result["checks"][0]["status"] == "could_not_run"
    assert finalize(tmp_path, started) == result


def test_malformed_evidence_url_persists_inconclusive(tmp_path):
    started = start(tmp_path)
    report = json.loads(output(started))
    report["checks"][0]["evidence_urls"] = ["https://["]
    captured(tmp_path, started, json.dumps(report))

    result = finalize(tmp_path, started)

    assert result["status"] == "completed"
    assert result["readiness"] == "inconclusive"
    assert result["checks"][0]["status"] == "could_not_run"
    assert result["checks"][0]["evidence_urls"] == []
    assert finalize(tmp_path, started) == result


def test_queued_real_process_id_and_hash_path(tmp_path):
    s=start(tmp_path, sid="a/b")
    assert s["status"]=="queued" and s["process_id"]=="proc-1"
    assert workflow.capture_completion(home=tmp_path/"home", session_id="a/b", proc_id="proc-1",
        snapshot={"status":"completion", "exit_code":0, "completion_reason":"exited", "output":output(s)})
    result=workflow.finalize(home=tmp_path/"home", session_id="a/b", workflow_id=s["workflow_id"])
    assert result["status"]=="completed" and result["readiness"]=="inconclusive"


def test_unavailable_ack_stays_unavailable(tmp_path):
    s=start(tmp_path, {"status":"unavailable", "error":"no route"})
    assert s["status"]=="unavailable" and "no automatic resend" in s["detail"]
    with pytest.raises(workflow.WorkflowError, match="not queued"): finalize(tmp_path,s)


def test_pending_completion_rejected(tmp_path):
    s=start(tmp_path)
    with pytest.raises(workflow.WorkflowError, match="has not completed"): finalize(tmp_path,s)


def test_wrong_process_id_not_captured(tmp_path):
    s=start(tmp_path)
    assert not workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="other",
        snapshot={"status":"completion", "exit_code":0, "output":output(s)})
    with pytest.raises(workflow.WorkflowError, match="has not completed"): finalize(tmp_path,s)


def test_success_correlated_completion_and_independent_reviewer(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    result=finalize(tmp_path,s)
    assert result["status"]=="completed" and result["release"]=="v1" and result["error"] is None
    assert result["readiness"]=="inconclusive" and not result["review"]["receipt_verified"]


def test_missing_reality_checker_receipt_forces_inconclusive(tmp_path):
    s=start(tmp_path); captured(tmp_path,s,body=output(s,False))
    result=finalize(tmp_path,s)
    assert result["readiness"]=="inconclusive" and result["review"]["status"]=="incomplete"


def test_failed_process_becomes_terminal_inconclusive(tmp_path):
    s=start(tmp_path); captured(tmp_path,s,code=1)
    card=finalize(tmp_path,s)
    assert card["readiness"] == "inconclusive" and card["unresolved_checks"] == ["build"]


@pytest.mark.parametrize("bad_report", ["wrong_workflow", "malformed", "ambiguous"])
def test_invalid_correlated_report_persists_inconclusive_without_evidence(tmp_path, bad_report):
    s = start(tmp_path)
    body = json.loads(output(s))
    if bad_report == "wrong_workflow":
        body["workflow_id"] = "wrong"
        raw = json.dumps(body)
    elif bad_report == "malformed":
        raw = '{"workflow_id": '
    else:
        raw = json.dumps(body) + "\n" + json.dumps(body)
    captured(tmp_path, s, raw)
    dispatched = []
    card = finalize(tmp_path, s, dispatch=lambda *args: dispatched.append(args))
    assert card["status"] == "completed"
    assert card["readiness"] == "inconclusive"
    assert "Do not ship" in card["recommendation"]
    assert card["unresolved_checks"] == ["build"]
    assert all(check["status"] == "could_not_run" and not check["evidence_urls"] for check in card["checks"])
    assert not dispatched
    persisted = workflow._load(workflow._state_path(tmp_path / "home", "session"))[s["workflow_id"]]
    assert persisted["final"] == card
    assert finalize(tmp_path, s) == card


def test_receipt_survives_reload_and_session_isolation(tmp_path):
    s=start(tmp_path,sid="one"); captured(tmp_path,s,sid="one")
    reloaded=workflow._load(workflow._state_path(tmp_path/"home","one"))
    assert reloaded[s["workflow_id"]]["completion_receipt"]["process_id"]=="proc-1"
    with pytest.raises(workflow.WorkflowError, match="No matching release workflow"):
        workflow.finalize(home=tmp_path/"home", session_id="two", workflow_id=s["workflow_id"])


def test_session_path_collision_resistant(tmp_path):
    a=workflow._state_path(tmp_path,"a/b"); b=workflow._state_path(tmp_path,"a_b")
    assert a != b


def test_pending_review_does_not_redispatch_or_finalize(tmp_path):
    s = start(tmp_path); captured(tmp_path, s)
    payloads = []
    dispatch = queued_dispatch(payloads)
    first = finalize(tmp_path, s, dispatch=dispatch)
    again = finalize(tmp_path, s, dispatch=dispatch)
    assert first['specialist_process_ids'] == again['specialist_process_ids'] == ['specialist-proc']
    assert again['status'] == 'pending' and len(payloads) == 1


@pytest.mark.parametrize('findings', [
    [],
    [{'check_id': 'other', 'verified': True, 'evidence_urls': ['https://example.test/evidence']}],
    [{'check_id': 'build', 'verified': True, 'evidence_urls': ['javascript:alert(1)']}],
])
def test_review_requires_evidenced_findings_for_every_required_check(tmp_path, findings):
    s = start(tmp_path); captured(tmp_path, s)
    finalize(tmp_path, s, dispatch=queued_dispatch([]))
    assert workflow.capture_completion(home=tmp_path/'home', session_id='session', proc_id='specialist-proc',
        snapshot={'status':'completion', 'exit_code':0, 'completion_reason':'exited', 'output':json.dumps({"workflow_id":s["workflow_id"],"checks":[{"id":"build","status":"passed","evidence_urls":["https://example.test/evidence"]}]})})
    finalize(tmp_path, s, dispatch=queued_dispatch([]))
    workflow.capture_completion(home=tmp_path/'home', session_id='session', proc_id='review-proc',
        snapshot={'status':'completion', 'exit_code':0, 'completion_reason':'exited', 'output':review_output(s, findings=findings)})
    result = finalize(tmp_path, s)
    assert result['readiness'] == 'inconclusive' and not result['review']['receipt_verified']



def test_forged_performer_without_specialist_receipt_is_not_ready(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    result=finalize(tmp_path,s,dispatch=lambda *_: {"status":"unavailable"})
    assert result["readiness"] == "inconclusive"
    assert result["checks"][0]["status"] == "could_not_run"


def test_reality_checker_contradiction_blocks_ready_and_is_preserved(tmp_path):
    s=start(tmp_path); captured(tmp_path,s)
    dispatch=queued_dispatch([])
    finalize(tmp_path,s,dispatch=dispatch)
    workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="specialist-proc",
        snapshot={"status":"completion","exit_code":0,"completion_reason":"exited","output":json.dumps({"workflow_id":s["workflow_id"],"checks":[{"id":"build","performed_by":"builder","status":"passed","evidence_urls":["https://example.test/evidence"]}]})})
    pending = finalize(tmp_path,s,dispatch=dispatch)
    assert pending["checks"][0]["status"] == "passed"
    bad=review_output(s, findings=[{"check_id":"build","claim":"failed","status":"failed","verified":True,"evidence_urls":["https://example.test/evidence"]}])
    workflow.capture_completion(home=tmp_path/"home", session_id="session", proc_id="review-proc", snapshot={"status":"completion","exit_code":0,"completion_reason":"exited","output":bad})
    result=finalize(tmp_path,s)
    assert result["readiness"] == "not_ready"
    assert "contradicts" in result["review"]["findings"][0]["reason"]


def test_chief_early_exit_persists_terminal_inconclusive_card(tmp_path):
    s=start(tmp_path)
    captured(tmp_path,s,body="private stdout",code=2,reason="signal")
    state=workflow._load(workflow._state_path(tmp_path/"home","session"))[s["workflow_id"]]
    assert state["status"] == "completed" and state["final"]["unresolved_checks"] == ["build"]
    assert "private stdout" not in json.dumps(state["final"])
    assert state["final"]["readiness"] == "inconclusive"
