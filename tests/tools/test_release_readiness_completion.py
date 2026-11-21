"""Completion progression and parser regressions; no model or transport is faked as live evidence."""
import json
import threading
from types import SimpleNamespace

import pytest
from tools import bot_mode_dm as dm
from tools import release_readiness_workflow as workflow


def test_cli_warnings_do_not_hide_correlated_report():
    report = {"workflow_id": "release-real", "checks": []}
    assert workflow._correlated_report('warning before\n' + json.dumps(report) + '\nwarning after', 'release-real') == report


def test_conflicting_correlated_reports_are_rejected():
    raw = '\n'.join(json.dumps({"workflow_id": "release-real", "value": x}) for x in (1, 2))
    with pytest.raises(workflow.WorkflowError):
        workflow._correlated_report(raw, 'release-real')


def test_wrong_workflow_output_is_not_a_receipt():
    with pytest.raises(workflow.WorkflowError):
        workflow._correlated_report('{"workflow_id":"other"}', 'release-real')


def test_completion_advances_workflow_once_with_original_identity(monkeypatch, tmp_path):
    from tools.process_registry import process_registry
    event = threading.Event()
    event.set()
    proc = SimpleNamespace(_completion_event=event)
    done = threading.Event()
    calls = []
    monkeypatch.setattr(process_registry, 'get', lambda _: proc)
    monkeypatch.setattr(process_registry, '_exit_snapshot', lambda *args: {'status': 'completion', 'exit_code': 0, 'completion_reason': 'exited', 'output': '{}'})
    monkeypatch.setattr(workflow, 'capture_completion', lambda **kw: calls.append(('capture', kw)) or True)
    def finalize(**kwargs):
        calls.append(('finalize', kwargs))
        done.set()
        return {'status': 'completed'}
    monkeypatch.setattr(workflow, 'finalize', finalize)
    agent = SimpleNamespace(session_id='original-chat')
    assert dm._capture_release_completion('actual-process', str(tmp_path), 'original-chat', workflow_id='release-real', agent=agent)
    assert done.wait(5)
    assert dm._capture_release_completion('actual-process', str(tmp_path), 'original-chat', workflow_id='release-real', agent=agent)
    assert [name for name, _ in calls] == ['capture', 'finalize']
    assert calls[1][1]['workflow_id'] == 'release-real'
    assert calls[1][1]['session_id'] == 'original-chat'
    assert callable(calls[1][1]['dispatch'])
