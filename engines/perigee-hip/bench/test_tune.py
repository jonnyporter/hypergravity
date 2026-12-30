"""Local request and counter fixtures only."""
import unittest
from unittest.mock import patch

from tune import slot_action, trials, verify_restore


class Tests(unittest.TestCase):
    def test_isolation(self):
        cases = list(trials(['slots', 'lookup', 'cutoff'], 10, [0, .5]))
        self.assertEqual([n for _, n, _ in cases], [10, 0, 0, 10, 10])
        self.assertEqual(cases[2][-1], {'lookup': True})
        self.assertEqual(cases[-1][-1], {'p_min': .5})
        with self.assertRaises(ValueError):
            list(trials(['cutoff'], 0, [.8]))

    def test_slot_api(self):
        with patch('tune.post', return_value={'id_slot': 0, 'filename': 'one.bin'}) as mock:
            slot_action('local', 'save', 'one.bin')
            mock.assert_called_once_with('local', '/slots/0?action=save', {'filename': 'one.bin'})
            slot_action('local', 'erase', 'one.bin')
            mock.assert_called_with('local', '/slots/0?action=erase', {})
            with self.assertRaises(ValueError):
                slot_action('local', 'restore', '../invalid.bin')

    def test_saved_erased_and_restored_counters(self):
        rows = [{'n_saved': 8250, 'n_written': 1024}, {'n_erased': 8250},
                {'n_restored': 8250, 'n_read': 1024}]
        verify_restore(*rows, 1024)
        for row in rows:
            for key in row:
                row[key] -= 1
                with self.assertRaises(ValueError):
                    verify_restore(*rows, 1024)
                row[key] += 1
