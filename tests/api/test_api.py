from dataclasses import asdict
from io import BytesIO
import json
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

import agent
from api import app
from monitor import MonitorReport, Run


client = TestClient(app)
QUESTION = {'question': 'Why are the figures stale?'}
TS = '2026-01-07T06:00:00+00:00'
REPORT = MonitorReport(TS, Run('run-2', 'returns.json', 'failed', TS, TS, None, 'costs: invalid CSV'),
                       None, None)


def test_status_returns_the_monitor_report():
    with patch('monitor.read_status', return_value=REPORT):
        response = client.get('/status')
    assert response.status_code == 200
    assert response.json() == asdict(REPORT)


def test_demo_returns_evidence_without_a_model(monkeypatch):
    monkeypatch.delenv('RETAIL_OLLAMA_MODEL', raising=False)
    with patch('monitor.read_status', return_value=REPORT), patch('agent.ollama_message') as model:
        response = client.post('/diagnose', json=QUESTION)
    model.assert_not_called()
    assert response.status_code == 200
    result = response.json()
    assert result['mode'] == 'demo'
    assert 'costs: invalid CSV' in result['answer']
    assert result['evidence'] == asdict(REPORT)


def test_ollama_receives_only_the_allowed_tool_and_its_result(monkeypatch):
    monkeypatch.setenv('RETAIL_OLLAMA_MODEL', 'qwen3')
    tool_call = {'role': 'assistant', 'tool_calls': [
        {'function': {'name': agent.TOOL_NAME, 'arguments': {}}},
    ]}
    messages = [tool_call, {'content': 'The cost CSV was rejected.'}]
    responses = [BytesIO(json.dumps({'message': message}).encode()) for message in messages]
    with patch('monitor.read_status', return_value=REPORT) as read, \
            patch('agent.urlopen', side_effect=responses) as model:
        response = client.post('/diagnose', json=QUESTION)
    read.assert_called_once_with()
    first, second = [call.args[0] for call in model.call_args_list]
    assert first.full_url == second.full_url == 'http://127.0.0.1:11434/api/chat'
    assert json.loads(first.data)['tools'] == [agent.STATUS_TOOL]
    followup = json.loads(second.data)
    assert 'tools' not in followup
    tool_result = followup['messages'][-1]
    assert json.loads(tool_result['content']) == asdict(REPORT)
    assert response.status_code == 200
    assert response.json() == {
        'answer': 'The cost CSV was rejected.', 'mode': 'ollama', 'evidence': asdict(REPORT),
    }


def test_unknown_tool_does_not_access_the_database(monkeypatch):
    monkeypatch.setenv('RETAIL_OLLAMA_MODEL', 'qwen3')
    message = {'tool_calls': [{'function': {'name': 'arbitrary_query', 'arguments': {}}}]}
    with patch('monitor.read_status') as read, patch('agent.ollama_message', return_value=message):
        response = client.post('/diagnose', json=QUESTION)
    read.assert_not_called()
    assert response.status_code == 502


@pytest.mark.parametrize('question', ['', '  ', 'x' * 1001])
def test_invalid_questions_are_rejected(question):
    with patch('monitor.read_status') as read:
        assert client.post('/diagnose', json={'question': question}).status_code == 422
    read.assert_not_called()


def test_database_failure_returns_service_unavailable_without_sql_details(monkeypatch):
    monkeypatch.delenv('RETAIL_OLLAMA_MODEL', raising=False)
    with patch('monitor.read_status', side_effect=RuntimeError('private connection details')):
        for response in [client.get('/status'), client.post('/diagnose', json=QUESTION)]:
            assert response.status_code == 503
            assert response.json() == {'detail': 'ETL status is unavailable.'}
