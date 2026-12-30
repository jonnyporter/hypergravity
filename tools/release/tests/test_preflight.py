"""Run with server/.venv/bin/python -B -m unittest discover -s tools/release/tests."""

import hashlib
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import preflight


class PreflightTests(unittest.TestCase):
    def test_rejects_wrong_feed_and_invalid_notes(self):
        settings = preflight.news()
        with tempfile.TemporaryDirectory() as tmp, patch.object(preflight, "HERE", Path(tmp)):
            for change in [{"url": "https://example.org/updates.json"}, {"previous": False},
                           {"previous": -1}, {"important": 0}, {"notes": {"en": "Hello"}},
                           {"notes": {"en": ["a" * 201]}}, {"notes": {"en": ["a\nb"]}}]:
                (Path(tmp) / "news.json").write_text(json.dumps(settings | change))
                with self.subTest(change=change), self.assertRaises(ValueError):
                    preflight.news()

    def test_checks_the_complete_manifest_and_file_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            lines = []
            for name in ("Hypergravity-0.1.0.zip", "Hypergravity-0.1.0.dmg", "notes.json", "updates.json"):
                (folder / name).write_text(name)
                lines.append(f"{hashlib.sha256(name.encode()).hexdigest()}  {name}\n")
            sums = folder / "SHA256SUMS"
            sums.write_text("".join(lines[:-1]))
            with self.assertRaises(ValueError):
                preflight.checksums(folder, "0.1.0")
            sums.write_text("".join(lines))
            preflight.checksums(folder, "0.1.0")
            (folder / "notes.json").write_text("changed")
            with self.assertRaises(ValueError):
                preflight.checksums(folder, "0.1.0")

    def test_failed_source_checks_stop_before_signing_or_assets(self):
        for phase in ("signing", "assets"):
            with (
                patch.object(sys, "argv", ["preflight", "0.1.0", "--" + phase]),
                patch.object(preflight, "source"),
                patch.object(preflight, "run"),
                patch.object(preflight, "output", return_value=" M README.md"),
                patch.object(preflight, phase) as action,
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as errors,
            ):
                self.assertEqual(preflight.main(), 1)
                self.assertIn("Clean checkout", errors.getvalue())
                action.assert_not_called()
