"""Public Brazil queries, recurring schedules and safe snapshot replacement."""
from argparse import Namespace
from datetime import date
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from main import app
from scripts import pull_reports as pulls
from scripts.report_sources import SOURCES, Source

client = TestClient(app)
ROOT = Path(__file__).parent


def test_brazil_filing_index_and_query():
    assert '/brazil-eca' in client.get('/').text
    assert '/brazil-eca' in client.get('/mandates').text
    page = client.get('/brazil-eca')
    assert page.status_code == 200 and 'sha256-' in page.headers['content-security-policy']
    body = {"table": "brazil_eca_reports", "max_count": 100, "query": {"and": [
        {"operation": "EQ", "field_name": "period", "field_values": ["2026-H1"]}]}}
    response = client.post('/api/explore', json=body).json()
    records = [dict(zip(response['columns'], row)) for row in response['rows']]
    assert len(records) >= 19
    assert len({r['document_id'] for r in records}) == len(records)
    assert all(r['source_url'].startswith('https://sei.anpd.gov.br/') for r in records)
    assert any(r['platform'] == 'Twitch' and 'Aug' in r['coverage'] for r in records)
    assert '0368006' in client.post('/api/explore?format=csv', json=body).text


def test_eca_chart_paging_and_warnings():
    body = {"table": "brazil_eca_metrics", "max_count": 500, "query": {"and": [
        {"operation": "EQ", "field_name": "period", "field_values": ["2026-H1"]}]},
        "sort": [{"field_name": "period", "order": "desc"}]}
    rows = []
    while True:
        page = client.post('/api/explore', json={**body, "offset": len(rows)}).json()
        rows.extend(dict(zip(page["columns"], r)) for r in page['rows'])
        if not page['truncated']:
            break
        assert page['rows']
    snapshot = json.loads((ROOT / 'data/brazil-eca.json').read_text())
    expected = [r for r in snapshot["metrics"] if r["period"] == "2026-H1"]
    assert len(rows) == len(expected) >= 723
    assert {tuple(sorted(r.items())) for r in rows} == {tuple(sorted(r.items())) for r in expected}
    assert any(r['value'] is None and r['response'] for r in rows)
    assert any(r['platform'] == 'Kwai' and r['value'] == 434200 for r in rows)
    assert any(r['platform'] == 'TikTok' and r['value'] == 0 for r in rows)
    warn = client.post('/api/explore', json={"table": "brazil_eca_metrics", "aggregates": [
        {"function": "SUM", "field_name": "value", "alias": "n"}]}).json()
    assert 'overlapping' in warn['warnings'][0]


def test_schedules_catch_up_and_check_filing_windows():
    sources = {s.name: s for s in SOURCES}
    assert len(sources) == len(SOURCES)
    for source in SOURCES:
        assert source.due(None, date(2027, 1, 1))
        assert (ROOT / "data" / (source.name + ".json")).is_file()
    assert not sources['dsa-tdb'].due('2026-12-30', date(2027, 1, 5))
    assert sources['dsa-tdb'].due('2026-12-30', date(2027, 1, 6))
    eca = sources['brazil-eca']
    assert eca.due('2027-02-28', date(2027, 3, 1))
    assert not eca.due('2027-03-01', date(2027, 3, 2))
    assert eca.due('2027-09-01', date(2027, 9, 4))


def test_history_and_dimension_guards():
    original = {"columns": ["period", "value"], "rows": [["a", 0]]}
    added = {"columns": original["columns"], "rows": [["b", 8], ["a", 0]]}
    assert pulls.additions("series", original, added) == 1
    for rows in ([], [["a", 1]], [["a", 0], ["a", 1]], [["a", 0], ["a", 0]], [["a"]]):
        with pytest.raises(ValueError):
            pulls.additions("series", original, {**original, "rows": rows})
    with pytest.raises(ValueError):
        pulls.additions("series", original, {**added, "columns": ["period", "count"]})
    apple = dict(periods=['H1'], countries=['US'], request_types=['device'], rows=[[0, 0, 0, 9]])
    assert pulls.additions('apple-transparency', apple,
                           dict(apple, countries=['GB', 'US'], rows=[[0, 1, 0, 9]])) == 0


def test_collector_failure_isolated_and_no_implicit_deployment(tmp_path):
    snapshot = ROOT / 'data/korea-transparency.json'
    sources = [Source('india-it-rules', 'monthly', '', 7),
               Source('korea-transparency', 'semiannual', '', 28)]
    args = Namespace(state=tmp_path, production=None, only=None, force=False, data_repo=tmp_path)
    with patch.object(pulls, 'SOURCES', sources), \
            patch.object(pulls, 'collect', side_effect=[ValueError('bad data'), snapshot]) as collect, \
            patch.object(pulls, 'publish') as publish:
        assert pulls.run(args) == 1
        assert collect.call_count == 2
        publish.assert_not_called()
    result = json.loads((tmp_path / 'status.json').read_text())
    assert result['india-it-rules']['result'] == 'review'
    assert 'success' not in result['india-it-rules']
    assert result['korea-transparency']['result'] == 'unchanged'


def test_public_report_coverage():
    result = client.get('/api/report-coverage')
    assert result.status_code == 200
    sources = {entry['source']: entry for entry in result.json()['sources']}
    assert set(sources) == {s.name for s in SOURCES}
    eca = sources['brazil-eca']
    assert eca['frequent_check_months'] == [3, 9]
    assert {s['table'] for s in eca['series']} == {'brazil_eca_reports', 'brazil_eca_metrics'}
    assert sources['dsa-tdb']['check_interval_days'] == 7
    assert any(row['platform'] == 'Kakao' for row in sources['korea-transparency']['series'])
