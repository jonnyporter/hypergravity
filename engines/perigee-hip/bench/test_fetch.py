"""Exercise interruptions and byte ranges entirely offline."""
from contextlib import redirect_stdout
import hashlib
import io
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import fetch


class FetchTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.name = 'test.gguf'
        self.data = bytes(range(256)) * 12288 + b'last'
        self.parts = self.root / (self.name + '.part')
        self.checkpoints = self.root / (self.name + '.ranges')
        self.calls = []
        self.files = {self.name: (len(self.data), hashlib.sha256(self.data).hexdigest())}
        self.enterContext(patch.multiple(fetch, ROOT=self.root, BLOCK=1048576, FILES=self.files))
        self.enterContext(patch('fetch.urllib.request.urlopen', side_effect=self.respond))
        self.enterContext(redirect_stdout(io.StringIO()))

    def respond(self, request, timeout):
        start, stop = map(int, request.headers['Range'][6:].split('-'))
        self.calls.append((start, stop))
        response = io.BytesIO(self.data[start:stop + 1])
        response.status = 206
        response.headers = {'Content-Range': f'bytes {start}-{stop}/{len(self.data)}'}
        return response

    def test_resume_incomplete_parallel_ranges(self):
        self.parts.write_bytes(self.data[:700000] + bytes(1048576 - 700000) +
                               self.data[1048576:2097152] + self.data[2097152:2400000])
        self.checkpoints.write_text('0\n1048576\n')
        fetch.main(workers=2)
        self.assertEqual((self.root / self.name).read_bytes(), self.data)
        self.assertFalse(self.parts.exists())
        self.assertEqual(len(self.calls), 3)
        self.assertGreater(min(i for i, _ in self.calls), 0)
        self.assertFalse(any(i == 1048576 for i, _ in self.calls))

    def test_never_publish_a_bad_checksum(self):
        self.files[self.name] = len(self.data), '0' * 64
        with self.assertRaisesRegex(ValueError, 'Invalid file'):
            fetch.main(workers=2)
        self.assertFalse((self.root / self.name).exists())
        self.assertTrue(self.parts.exists())

    def test_stop_before_network_and_resume(self):
        fetch.main(until=0)
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / self.name).exists())
        fetch.main()
        self.assertEqual((self.root / self.name).read_bytes(), self.data)
        fetch.main()
        self.assertEqual(len(self.calls), 4)

    def test_finished_draft_is_verified_even_if_target_pauses(self):
        draft = b'complete test draft'
        self.files['draft.gguf'] = len(draft), hashlib.sha256(draft).hexdigest()
        calls = []
        def partial(name, start, end, until):
            calls.append(name)
            if name == 'draft.gguf':
                (self.root / (name + '.part')).write_bytes(draft)
                return True
            return False
        with patch('fetch.transfer', side_effect=partial):
            fetch.main(workers=1, draft_first=True)
        self.assertEqual(calls[0], 'draft.gguf')
        self.assertEqual((self.root / 'draft.gguf').read_bytes(), draft)
        self.assertFalse((self.root / self.name).exists())

    def test_failed_range_preserves_other_checkpoints(self):
        transfer = fetch.transfer
        def one_bad(name, start, end, until):
            if start == fetch.BLOCK:
                raise TimeoutError('offline')
            return transfer(name, start, end, until)
        with patch('fetch.transfer', side_effect=one_bad):
            with self.assertRaisesRegex(RuntimeError, 'ranges failed'):
                fetch.main(workers=2)
        self.assertEqual(list(fetch.pending(self.name)), [(fetch.BLOCK, fetch.BLOCK, fetch.BLOCK * 2)])
        self.calls.clear()
        fetch.main(workers=1)
        self.assertEqual(self.calls, [(fetch.BLOCK, fetch.BLOCK * 2 - 1)])
        self.assertEqual((self.root / self.name).read_bytes(), self.data)

    def test_ignore_incorrect_range(self):
        def whole_file(*args, **kwargs):
            response = io.BytesIO(self.data)
            response.status = 200
            return response
        self.parts.touch()
        with patch('fetch.urllib.request.urlopen', side_effect=whole_file), patch('fetch.time.sleep'):
            with self.assertRaisesRegex(ValueError, 'Incorrect byte range'):
                fetch.transfer(self.name, 0, 50, float('inf'))
        self.assertEqual(self.parts.stat().st_size, 0)


if __name__ == '__main__':
    unittest.main()
