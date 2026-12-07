"""Exercise the FastAPI routes against an empty, dedicated PostgreSQL database."""
import json
import os

from fastapi.testclient import TestClient
import pytest

from api import app
from pipeline import digest, prepare_demo, publish_batches
from retail import CostInputError, psql


@pytest.mark.skipif(os.environ.get('RETAIL_TEST_DB') != '1', reason='Requires a dedicated test database')
def test_status_and_diagnosis_show_cost_rejection_and_safe_replay(tmp_path, monkeypatch):
    monkeypatch.delenv('RETAIL_OLLAMA_MODEL', raising=False)
    assert psql("SELECT count(*) FROM information_schema.schemata WHERE "
                "schema_name IN ('ops','raw','staging','dwh','mart');") == '0'
    client = TestClient(app)
    prepare_demo(tmp_path)
    assert publish_batches(tmp_path, ['01-sales'])['new_versions'] == 11
    success = client.get('/status').json()

    bad = tmp_path / '02-bad-costs'
    bad.mkdir()
    batch, costs = bad / 'batch.json', bad / 'costs.csv'
    batch.write_text('{}', encoding='utf-8')
    costs.write_text('product_id,unit_cost\n1,19.00\n', encoding='utf-8')
    (bad / 'READY.json').write_text(json.dumps({
        'batch_sha256': digest(batch), 'costs_sha256': digest(costs),
    }), encoding='utf-8')
    with pytest.raises(CostInputError, match='headers'):
        publish_batches(tmp_path, ['01-sales', bad.name])

    response = client.post('/diagnose', json={'question': 'Why are the figures stale?'})
    assert response.status_code == 200
    diagnosis = response.json()
    evidence = diagnosis['evidence']
    assert evidence['latest_attempt']['source_file'] == bad.name
    assert evidence['latest_attempt']['status'] == 'failed'
    assert 'costs: expected exactly' in diagnosis['answer']
    assert evidence['last_successful_run'] == success['last_successful_run']
    assert evidence['latest_source_update'] == success['latest_source_update']
    assert psql('SELECT count(*) FROM ops.runs;') == '2'
    assert psql('SELECT count(*) FROM raw.events;') == '11'
    assert publish_batches(tmp_path, ['01-sales'])['new_versions'] == 0
    replay = client.get('/status').json()
    assert replay['latest_attempt']['status'] == 'success'
    assert replay['latest_source_update'] == success['latest_source_update']
    assert psql('SELECT sum(net_revenue) FROM mart.sales_line;') == '260.00'
