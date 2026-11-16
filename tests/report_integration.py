"""Coordinate two PostgreSQL sessions to verify financial report consistency."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import retail
from pipeline import prepare_demo, publish_batches, ready_batches, validate_and_report


@unittest.skipUnless(os.environ.get('RETAIL_TEST_DB') == '1', 'Requires a dedicated test DB')
class ReportSnapshotTests(unittest.TestCase):
    def test_concurrent_publication_cannot_change_already_checked_report_totals(self):
        database = retail.psql
        self.assertEqual(database("SELECT count(*) FROM information_schema.schemata "
                                  "WHERE schema_name IN ('ops','raw','staging','dwh','mart');"), '0',
                         'Requires an empty dedicated test database; nothing is reset')
        with tempfile.TemporaryDirectory() as temp:
            inbox, reports = Path(temp)/'inbox', Path(temp)/'reports'
            prepare_demo(inbox)
            publish_batches(inbox, ready_batches(inbox))
            executable = os.environ.get('PSQL') or shutil.which('psql')
            # Hold a test-only gate so the reporter pauses AFTER checks but BEFORE totals.
            gate = subprocess.Popen(
                [executable, '-X', '-w', '-q', '-A', '-t', '-v', 'ON_ERROR_STOP=1'],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, encoding='utf-8',
                env={**os.environ, 'PGCONNECT_TIMEOUT': '5', 'PGCLIENTENCODING': 'UTF8'},
            )

            def pause_report(script):
                return database("SET application_name='retail_report_snapshot_test';\n" + script.replace(
                    'SELECT json_build_object(',
                    '-- report-snapshot-gate\nSELECT pg_advisory_xact_lock(780032);\n'
                    'SELECT json_build_object(', 1))

            with ThreadPoolExecutor(max_workers=1) as executor:
                try:
                    gate.stdin.write("SELECT pg_advisory_lock(780032);\nSELECT 'gate-ready';\n")
                    gate.stdin.flush()
                    self.assertEqual(gate.stdout.readline().strip(), '')
                    self.assertEqual(gate.stdout.readline().strip(), 'gate-ready')
                    with patch('retail.psql', side_effect=pause_report):
                        report = executor.submit(validate_and_report, reports)
                        deadline = time.monotonic() + 10
                        while database("SELECT count(*) FROM pg_stat_activity "
                                      "WHERE wait_event = 'advisory' "
                                      "AND application_name = 'retail_report_snapshot_test';") == '0':
                            if report.done():
                                report.result()
                                self.fail('Reporter did not wait at the test gate')
                            if time.monotonic() >= deadline:
                                self.fail('Reporter did not reach the test gate within 10 seconds')
                            time.sleep(0.05)

                        # A new source version and matching facts commit atomically.
                        # Avoid model DDL here: replacing views would block on reader locks.
                        correction = json.loads((inbox/'03-correction/batch.json').read_text())['sales'][0]
                        correction.update(unit_price='71.00', updated_at='2026-01-06T12:00:00Z')
                        payload = retail.normalize('sales', correction)
                        run_id = retail.literal(str(uuid4()))
                        database(f"""
                            BEGIN;
                            INSERT INTO ops.runs(run_id, source_file, status, finished_at, new_versions)
                            VALUES ({run_id}, 'concurrent-report-fixture', 'success', clock_timestamp(), 1);
                            INSERT INTO raw.events(entity, record_id, updated_at, payload, first_run_id)
                            VALUES ('sales', '2', {retail.literal(payload['updated_at'])},
                                    {retail.literal(json.dumps(payload))}::jsonb, {run_id});
                            UPDATE dwh.fact_sales SET unit_price=71.00, revenue=71.00 WHERE line_id=2;
                            COMMIT;
                        """)
                finally:
                    try:
                        gate.communicate(input='SELECT pg_advisory_unlock(780032);\n', timeout=10)
                    except subprocess.TimeoutExpired:
                        gate.kill()
                        gate.communicate()
                result = report.result(timeout=10)
            self.assertEqual((result['net_revenue'], result['gross_profit']), ('190.00', '98.00'))
            self.assertEqual(json.loads((reports/'latest.json').read_text()), result)
            current = validate_and_report(reports)
            self.assertEqual((current['net_revenue'], current['gross_profit']), ('191.00', '99.00'))


if __name__ == '__main__':
    unittest.main(verbosity=2)
