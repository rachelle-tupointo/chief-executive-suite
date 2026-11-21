"""Exercise the advertised message_agent entrypoint, not just helper functions."""
import json
from types import SimpleNamespace

from tools import bot_mode_dm as dm
from tools import release_readiness_workflow as workflow


def authorized_agent(tmp_path, monkeypatch):
    agent = SimpleNamespace(session_id="release-chat", _session_db=SimpleNamespace(db_path=str(tmp_path / "state.db")))
    monkeypatch.setattr(dm, "message_agent_authorized", lambda _: True)
    return agent


def test_start_returns_backend_dict_without_losing_queued_ack(tmp_path, monkeypatch):
    agent = authorized_agent(tmp_path, monkeypatch)
    seen = {}
    def start(**kwargs):
        seen.update(kwargs)
        return {"status": "queued", "workflow_id": "wf", "chief": "reality-checker"}
    monkeypatch.setattr(workflow, "start", start)
    result = json.loads(dm.message_agent_tool(agent=agent, release_review={"action": "start", "release": "v1", "evidence_urls": [], "required_checks": ["build"]}))
    assert result["release_review"]["status"] == "queued"
    assert seen["session_id"] == "release-chat"
    assert callable(seen["dispatch"])


def test_finalize_reaches_authoritative_workflow(tmp_path, monkeypatch):
    agent = authorized_agent(tmp_path, monkeypatch)
    seen = {}
    def finalize(**kwargs):
        seen.update(kwargs)
        return {"status": "inconclusive", "workflow_id": "wf", "readiness": "inconclusive"}
    monkeypatch.setattr(workflow, "finalize", finalize)
    result = json.loads(dm.message_agent_tool(agent=agent, release_review={"action": "finalize", "workflow_id": "wf", "result": {}}))
    assert result["release_review"]["readiness"] == "inconclusive"
    assert seen["workflow_id"] == "wf"


def test_existing_schema_does_not_modify_neighbour_tool(monkeypatch):
    schema = dm.message_agent_tool_schema()
    schema["function"]["parameters"]["properties"].pop("release_review")
    other = {"type": "function", "function": {"name": "unrelated", "parameters": {"properties": {}}}}
    agent = SimpleNamespace(tools=[schema, other], valid_tool_names=set())
    assert dm.ensure_message_agent_tool(agent)
    assert "release_review" in schema["function"]["parameters"]["properties"]
    assert "release_review" not in other["function"]["parameters"]["properties"]
