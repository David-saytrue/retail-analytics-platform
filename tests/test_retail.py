import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from retail import events, generate, load, money, normalize


class InputTests(unittest.TestCase):
    def test_duplicate_json_keys_are_rejected_before_database_access(self):
        invalid_batches = [
            '{"customers": [], "customers": []}',
            '{"customers": [{"id": 1, "id": 2, "city": "Tbilisi", '
            '"updated_at": "2026-01-01T12:00:00Z"}]}',
        ]
        with tempfile.TemporaryDirectory() as temp:
            batch = Path(temp)/'batch.json'
            for content in invalid_batches:
                batch.write_text(content, encoding='utf-8')
                with self.subTest(content=content), patch('retail.psql') as database:
                    with self.assertRaisesRegex(ValueError, 'Duplicate JSON key'):
                        load(batch)
                    database.assert_not_called()

    def test_cost_csv_requires_exact_unique_headers_and_complete_rows(self):
        header = 'product_id,effective_from,unit_cost,updated_at'
        row = '1,2025-01-01,60.00,2026-01-01T12:00:00Z'
        invalid_files = [
            '',
            'product_id,effective_from,unit_cost\n',
            header + ',unit_cost\n' + row + ',99.00\n',
            header + '\n1,2025-01-01,60.00\n',
            header + '\n' + row + ',extra\n',
            header + '\n' + row.replace('1,2025', '1_0,2025') + '\n',
        ]
        with tempfile.TemporaryDirectory() as temp:
            batch, costs = Path(temp)/'batch.json', Path(temp)/'costs.csv'
            batch.write_text('{}', encoding='utf-8')
            for content in invalid_files:
                costs.write_text(content, encoding='utf-8')
                with self.subTest(content=content), patch('retail.psql') as database:
                    with self.assertRaisesRegex(ValueError, 'costs'):
                        events(batch, costs)
                    database.assert_not_called()
            costs.write_text(header + '\n' + row + '\n', encoding='utf-8')
            self.assertEqual(events(batch, costs)[0]['payload']['unit_cost'], '60.00')
            # Column order is irrelevant; an explicitly empty cost update is valid.
            costs.write_text('unit_cost,updated_at,effective_from,product_id\n'
                             '60.00,2026-01-01T12:00:00Z,2025-01-01,1\n', encoding='utf-8')
            self.assertEqual(events(batch, costs)[0]['record_id'], '1:2025-01-01')
            costs.write_text(header + '\n', encoding='utf-8')
            self.assertEqual(events(batch, costs), [])

    def test_money_rejects_lossy_values(self):
        for value in ['NaN', 'Infinity', '-1.00', '0.001', '1000000000000', 1.1]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                money(value)
        self.assertEqual(money('19.9'), '19.90')

    def test_timestamp_requires_timezone(self):
        with self.assertRaises(ValueError):
            normalize('customers', {'id': 1, 'city': 'Tbilisi', 'updated_at': '2026-01-01T00:00:00'})
        with self.assertRaises(ValueError):
            normalize('customers', {'id': True, 'city': 'Tbilisi', 'updated_at': '2026-01-01T00:00:00Z'})

    def test_deterministic_generator_and_conflicting_versions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            generate(root / 'a', 100, 42)
            generate(root / 'b', 100, 42)
            self.assertEqual((root/'a/day1.json').read_bytes(), (root/'b/day1.json').read_bytes())
            batch = root/'a/day1.json'
            self.assertEqual(len(events(batch, root/'a/costs.csv')), 111)
            content = json.loads(batch.read_text())
            content['customers'].append({**content['customers'][0], 'city': 'Kutaisi'})
            batch.write_text(json.dumps(content))
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                events(batch, None)


if __name__ == '__main__':
    unittest.main()
