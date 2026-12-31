"""Exercise the release boundary without contacting GitHub."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import publish as release
from set_version import number


class PublishTests(unittest.TestCase):
    version = "0.9.8"

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        self.packages = release.package_names(self.version)
        self.assertEqual(len(self.packages), 7)
        for name in self.packages:
            file = self.folder / name
            file.write_bytes(release.MAGIC.get(file.suffix, b"koly" + bytes(508)))

    def test_numeric_versions(self):
        self.assertTrue(release.changed("0.9.9", "0.10.0", "0.9.9"))
        self.assertFalse(release.changed("0.9.9", "0.9.9", "0.9.8"))
        self.assertFalse(release.changed("0.8.9", "0.9.9", "0.10.0"))
        self.assertFalse(release.changed("0.8.9", "0.9.9", "0.9.9"))
        for bad in ("v0.9.8", "0.9.8 (12)", "0.9.8-alpha", "00.9.8", "0.9", "0.9.8\n"):
            with self.assertRaises(ValueError):
                number(bad)

    def test_staging_rejects_partial_and_wrong_files(self):
        file = self.folder / self.packages[0]
        file.write_bytes(b"HTML error page")
        with self.assertRaises(ValueError):
            release.stage(self.folder, self.version)
        file.unlink()
        with self.assertRaises(ValueError):
            release.stage(self.folder, self.version)
        file.symlink_to(self.folder / self.packages[1])
        with self.assertRaises(ValueError):
            release.stage(self.folder, self.version)

    def stage(self):
        def archive(*args):
            Path(args[-2]).write_bytes(b"source")
        with patch.object(release, "run", side_effect=archive):
            release.stage(self.folder, self.version)
        return release.assets(self.folder, self.version)

    def test_rejects_modified_output(self):
        self.stage()
        (self.folder / self.packages[0]).write_bytes(b"changed")
        with self.assertRaises(ValueError):
            release.assets(self.folder, self.version)

    def test_publish_refuses_non_main_or_existing_version(self):
        with patch.dict(os.environ, GITHUB_REPOSITORY=release.REPO, GITHUB_SHA="abc",
                        GITHUB_REF="refs/heads/other", GITHUB_EVENT_NAME="push"), \
                patch.object(release, "run", return_value="abc"), \
                patch.object(release, "latest", return_value=self.version):
            with self.assertRaisesRegex(ValueError, "main"):
                release.guard(self.version)
            os.environ["GITHUB_REF"] = "refs/heads/main"
            with self.assertRaisesRegex(ValueError, "supersedes"):
                release.guard(self.version)

    def test_publish_checks_before_exposing_any_files(self):
        expected = self.stage()
        self.assertEqual(len(expected), 10)
        files = [{"name": n, "size": size, "digest": digest, "state": "uploaded"}
                 for n, (size, digest) in expected.items()]
        draft = dict(name=self.version, tag_name=self.version, target_commitish="abc",
                     draft=True, prerelease=False, assets=files, id=123)
        live = dict(draft, draft=False, html_url="test")
        with patch.object(release, "guard", return_value="abc"), patch.object(release, "run", return_value=""), \
                patch.object(release, "upload") as upload, patch.object(release, "api") as api:
            api.side_effect = [draft, draft, live]
            release.publish(self.folder, self.version)
            self.assertEqual(upload.call_count, 10)
            self.assertIn("draft=false", api.call_args.args)
            files[-1]["digest"] = "wrong"
            api.reset_mock()
            api.side_effect = [draft, draft]
            with self.assertRaisesRegex(ValueError, "assets"):
                release.publish(self.folder, self.version)
            self.assertEqual(api.call_count, 2)
            self.assertNotIn("PATCH", api.call_args.args)
