"""Small fixtures for the benchmark importer. No MLX or local service required."""
import contextlib
import csv
import io
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collate


class ImportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        for order, modes in collate.ORDERS.items():
            for mode in modes:
                self.write(order + mode, mode)

    def write(self, name, mode):
        records = []
        with (self.folder / (name + '.csv')).open('w', newline='') as f:
            out = csv.writer(f)
            out.writerow(collate.DATA)
            for rep in range(4):
                for key, count in collate.INPUTS.items():
                    if rep:
                        out.writerow([collate.SERVICES[mode], key, rep, count, 128, 1234, 100, 'length', 'a'*64])
                    if mode != 'lms':
                        metal = 0 if mode == 'direct' else 5
                        tree = 3 if mode == 'assist' else 0
                        records.append(f'verified {metal} {tree} {len(records):064x}')
        if records:
            (self.folder / (name + '.log')).write_text('\n'.join(records))

    def read(self):
        with contextlib.redirect_stderr(io.StringIO()):
            return collate.collect(self.folder)

    def test_skip_only_warmups_and_keep_raw_hashes(self):
        rows = self.read()
        self.assertEqual(len(rows), 120)
        self.assertEqual(rows[0]['output_ids_sha256'], f'{4:064x}')
        self.assertEqual(rows[-1]['output_ids_sha256'], f'{15:064x}')
        self.assertNotIn('output_ids_sha256', rows[12])
        self.assertEqual(rows[-1]['app'], 'Perigee lookup')
        self.assertEqual(rows[0]['order'], 'a')
        self.assertEqual(rows[-1]['order'], 'd')

    def test_missing_round(self):
        path = self.folder / 'alms.csv'
        path.write_text('\n'.join(path.read_text().splitlines()[:-1]))
        with self.assertRaises(ValueError):
            self.read()

    def test_inconsistent_input_length(self):
        path = self.folder / 'bdirect.csv'
        path.write_text(path.read_text().replace(',49,128,', ',50,128,', 1))
        with self.assertRaises(ValueError):
            self.read()

    def test_wrong_verification_mode(self):
        path = self.folder / 'clookup.log'
        path.write_text(path.read_text().replace('verified 5 0', 'verified 5 2'))
        with self.assertRaises(ValueError):
            self.read()

    def test_wrong_application(self):
        self.write('blms', 'direct')
        with self.assertRaises(ValueError):
            self.read()


if __name__ == '__main__':
    unittest.main()
