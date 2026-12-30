import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from report import TASKS, SEED, table, format_table
from evidence import paired, reply_table, final_channel


class ReportTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.samples = self.folder / 'samples.jsonl'
        self.rows = [dict(backend='vulkan', n=5, task=task, repeat=i, seed=SEED,
                          temp=float(task == 'prose'), input_sha256=task, cached=0,
                          prompt_tokens=8192 if task == 'code' else 30720,
                          pp=i * 100, tg=i * 20, exact_edit=i == 1, ttft_ms=120 * i,
                          accepted=i, drafted=2 if i == 1 else 10, peak_with_load=i * 1024**3)
                     for task in TASKS for i in (1, 2)]

    def write(self, rows):
        self.samples.write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')

    def test_paired(self):
        self.write(self.rows)
        self.assertIn('150.0 | 150.0 | 30.0 | 30.0 | 30.0 | 1 of 2 | 180.0 | 2.00 | 25.0% (12 of 48)',
                      table(self.folder))

    def test_partial_or_excluded(self):
        self.write(self.rows[:-1])
        self.assertIn('7 of 8 runs', table(self.folder))
        self.write(self.rows)
        (self.folder / 'excluded.jsonl').write_text('{"backend":"vulkan","n":5}')
        self.assertIn('| vulkan | 5 | Excluded', table(self.folder))

    def test_evidence_uses_the_first_valid_whole_configuration(self):
        folders = [self.folder / str(i) for i in range(5)]
        for f, rows in zip(folders, (self.rows[:4], self.rows[4:], self.rows, self.rows, self.rows)):
            f.mkdir()
            (f / 'samples.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        (folders[2] / 'excluded.jsonl').write_text('{"backend":"vulkan","n":5}')
        self.assertEqual(paired(folders[:3]), [])
        picked = paired(reversed(folders))
        self.assertEqual([f for f, r in picked], [folders[3]] * 8)
        self.assertEqual(format_table([r for _, r in picked]), table(folders[3]))

    def test_unaddressed_generation_is_never_counted_as_a_reply(self):
        self.assertFalse(final_channel('only generated tokens'))
        self.assertFalse(final_channel('to=user<|message|> '))
        self.assertTrue(final_channel('to=user<|message|>Hello'))

    def test_short_trials_require_two_final_replies_per_task(self):
        short = [dict(row, final_channel=True, at_cap=False) for row in self.rows
                 if row['task'] in ('code', 'prose')]
        self.assertIn('30.0 | 30.0 | 4/4', reply_table(short))
        short[0]['final_channel'] = False
        short[-1]['at_cap'] = True
        self.assertIn('Incomplete | Incomplete | 2/4', reply_table(short))
        with self.assertRaisesRegex(ValueError, 'only folders'):
            paired([self.folder], short=True)

    def test_reject_mixed_prompts(self):
        self.rows[0]['input_sha256'] = 'different'
        self.write(self.rows)
        with self.assertRaisesRegex(ValueError, 'prompt IDs'):
            table(self.folder)


if __name__ == '__main__':
    unittest.main()
