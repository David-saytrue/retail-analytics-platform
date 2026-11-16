import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline import batch_files, digest, prepare_demo, publish_batches, ready_batches, validate_and_report


class InboxTests(unittest.TestCase):
    def test_failed_report_preserves_previous_file_and_cleans_temporary_files(self):
        totals = json.dumps({'net_revenue': '190.00', 'gross_profit': '98.00', 'orders': 2})
        with tempfile.TemporaryDirectory() as temp:
            reports = Path(temp)
            previous = b'{"status": "previous"}\n'
            (reports/'latest.json').write_bytes(previous)
            with patch('retail.psql', side_effect=RuntimeError('DQ failed')):
                with self.assertRaisesRegex(RuntimeError, 'DQ failed'):
                    validate_and_report(reports)
            self.assertEqual((reports/'latest.json').read_bytes(), previous)
            with patch('retail.psql', return_value=totals), \
                    patch('pipeline.json.dump', side_effect=OSError('disk full')):
                with self.assertRaisesRegex(OSError, 'disk full'):
                    validate_and_report(reports)
            self.assertEqual((reports/'latest.json').read_bytes(), previous)
            self.assertEqual(sorted(path.name for path in reports.iterdir()), ['latest.json'])
            with patch('retail.psql', return_value=totals), \
                    patch('pipeline.os.replace', side_effect=OSError('replace failed')):
                with self.assertRaisesRegex(OSError, 'replace failed'):
                    validate_and_report(reports)
            self.assertEqual((reports/'latest.json').read_bytes(), previous)
            self.assertEqual(sorted(path.name for path in reports.iterdir()), ['latest.json'])

    def test_incomplete_package_is_not_discovered_and_demo_is_repeatable(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            (inbox/'incomplete').mkdir()
            (inbox/'incomplete/batch.json').write_text('{}')
            self.assertEqual(ready_batches(inbox), [])
            prepare_demo(inbox)
            before = {str(f.relative_to(inbox)): f.read_bytes() for f in inbox.rglob('*') if f.is_file()}
            prepare_demo(inbox)
            self.assertEqual(before, {str(f.relative_to(inbox)): f.read_bytes() for f in inbox.rglob('*') if f.is_file()})
            self.assertEqual(ready_batches(inbox), ['01-sales', '02-return', '03-correction'])

    def test_corrupt_later_package_prevents_any_database_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            prepare_demo(inbox)
            (inbox/'03-correction/batch.json').write_text('{}')
            with patch('retail.load') as load:
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    publish_batches(inbox, ready_batches(inbox))
                load.assert_not_called()

    def test_publication_uses_verified_snapshots_if_original_files_change(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            prepare_demo(inbox)
            expected = [(inbox/name/'batch.json').read_bytes() for name in ready_batches(inbox)]
            published = []
            snapshots = []

            def load_snapshot(batch, costs):
                published.append(batch.read_bytes())
                snapshots.append(batch)
                if len(published) == 1:
                    # Simulate a producer overwriting a later file during publication.
                    (inbox/'02-return/batch.json').write_text('{}', encoding='utf-8')
                return json.dumps({'new_versions': 0})

            with patch('retail.load', side_effect=load_snapshot):
                self.assertEqual(publish_batches(inbox, ready_batches(inbox)),
                                 {'batches': 3, 'new_versions': 0})
            self.assertEqual(published, expected)
            self.assertTrue(all(not path.exists() for path in snapshots))

    def test_change_during_snapshot_copy_prevents_database_publication(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            prepare_demo(inbox)

            def change_after_verification(root, name):
                result = batch_files(root, name)
                if root == inbox:
                    result[0].write_text('{}', encoding='utf-8')
                return result

            with patch('pipeline.batch_files', side_effect=change_after_verification), \
                    patch('retail.load') as load:
                with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
                    publish_batches(inbox, ready_batches(inbox))
                load.assert_not_called()

    def test_duplicate_manifest_keys_and_unexpected_demo_costs_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            prepare_demo(inbox)
            marker = inbox/'02-return/READY.json'
            manifest = json.loads(marker.read_text(encoding='utf-8'))
            marker.write_text('{"batch_sha256": "ignored",' +
                              json.dumps(manifest)[1:], encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'Duplicate JSON key'):
                batch_files(inbox, '02-return')
            marker.write_text(json.dumps(manifest), encoding='utf-8')
            costs = inbox/'02-return/costs.csv'
            costs.write_bytes((inbox/'01-sales/costs.csv').read_bytes())
            manifest['costs_sha256'] = digest(costs)
            marker.write_text(json.dumps(manifest), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'existing demo package differs'):
                prepare_demo(inbox)
            self.assertTrue(costs.exists())

    def test_path_traversal_and_changed_demo_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            inbox = Path(temp)
            prepare_demo(inbox)
            for name in ['../outside', '/tmp/outside', '..', 'a/b']:
                with self.subTest(name=name), self.assertRaises(ValueError):
                    batch_files(inbox, name)
            file = inbox/'01-sales/batch.json'
            file.write_text(json.dumps({'customers': []}))
            with self.assertRaises(ValueError):
                prepare_demo(inbox)
            self.assertEqual(json.loads(file.read_text()), {'customers': []})


if __name__ == '__main__':
    unittest.main()
