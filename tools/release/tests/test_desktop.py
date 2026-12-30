"""Check the desktop distribution without model weights or a platform installer."""

import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import desktop


class DesktopTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.version = desktop.app_version()
        self.input = self.root / "input"
        self.input.mkdir()
        self.assets = self.root / "assets"
        self.assets.mkdir()
        self.metadata = self.root / "metadata"
        self.stack.enter_context(patch.object(desktop, "DIRECTORY", self.metadata))

    def manifest(self, check=False):
        with contextlib.redirect_stdout(io.StringIO()):
            desktop.manifest(self.assets, self.version, check)

    def make_packages(self):
        for group in desktop.names(self.version).values():
            for name in group.values():
                (self.assets / name).write_bytes(name.encode())

    def test_release_names_and_metadata(self):
        self.make_packages()
        self.manifest()
        self.manifest(check=True)
        entries = json.loads((self.assets / "downloads.json").read_bytes())["downloads"]
        self.assertEqual(len(entries), 6)
        self.assertEqual(len({d["name"] for d in entries}), 6)
        for item in entries:
            name = item["name"]
            self.assertNotRegex(name, r"[() ]")
            self.assertTrue(name.startswith(f"Hypergravity-{self.version}-{item['platform']}-x86_64"))
            self.assertEqual(item["github_path"], f"releases/download/{self.version}/{name}")
            self.assertEqual(item["sha256"], desktop.digest(self.assets / name))
            self.assertEqual(item["size_bytes"], len(name))
            line = f'{item["sha256"]}  {name}\n'
            checksums = (self.assets / f'SHA256SUMS-{item["platform"]}.txt').read_text()
            self.assertIn(line, checksums)
        (self.assets / entries[0]["name"]).write_bytes(b"new bytes")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.manifest(check=True)

    def test_missing_or_stale_files_leave_tracked_data_untouched(self):
        self.make_packages()
        file = self.assets / desktop.names(self.version)["linux"]["rpm"]
        file.write_bytes(b"")
        with self.assertRaisesRegex(ValueError, "Missing"):
            self.manifest()
        file.write_bytes(b"rpm")
        (self.assets / "downloads.json").write_bytes(b"previous")
        with self.assertRaisesRegex(ValueError, "Stale"):
            self.manifest()
        self.assertFalse(self.metadata.exists())
        self.assertEqual((self.assets / "downloads.json").read_bytes(), b"previous")

    def test_portable_zip_matches_the_folder_and_cannot_replace_a_download(self):
        (self.input / "Hypergravity.exe").write_bytes(b"program")
        (self.input / "bin").mkdir()
        (self.input / "bin/hyg.cmd").write_bytes(b"client")
        contents = desktop.checksum_text(desktop.files(self.input))
        (self.input / "SHA256SUMS.txt").write_bytes(contents.encode())
        archive = self.assets / "first.zip"
        desktop.zip_portable(self.input, archive, self.version)
        with zipfile.ZipFile(archive) as z:
            self.assertIsNone(z.testzip())
            self.assertEqual(z.read(f"Hypergravity-{self.version}/bin/hyg.cmd"), b"client")
        with self.assertRaises(FileExistsError):
            desktop.zip_portable(self.input, archive, self.version)
        (self.input / "bin/hyg.cmd").write_bytes(b"different")
        with self.assertRaisesRegex(ValueError, "changed"):
            desktop.zip_portable(self.input, self.assets / "second.zip", self.version)

    def test_reject_local_data_and_allow_only_the_ca_bundle(self):
        for name in (".env", ".env.local", "cert.pfx", "model.gguf", "secret.key", "debug.pdb", "remote.pem", "sessions.db"):
            file = self.input / name
            file.write_bytes(b"test")
            with self.subTest(name=name), self.assertRaises(ValueError):
                desktop.files(self.input)
            file.unlink()
        file = self.input / "server/Lib/site-packages/certifi/cacert.pem"
        file.parent.mkdir(parents=True)
        file.write_bytes(b"-----BEGIN CERTIFICATE-----\n-----END CERTIFICATE-----\n")
        self.assertEqual(len(desktop.files(self.input)), 1)
        file.write_bytes(file.read_bytes() + b"-----BEGIN OTHER MATERIAL-----\n")
        with self.assertRaisesRegex(ValueError, "CA bundle"):
            desktop.files(self.input)

    def test_preserve_existing_copy(self):
        src, dest = self.input / "payload", self.assets / "payload"
        src.write_bytes(b"one")
        desktop.copy_new(src, dest)
        desktop.copy_new(src, dest)
        src.write_bytes(b"two")
        with self.assertRaises(ValueError):
            desktop.copy_new(src, dest)
        self.assertEqual(dest.read_bytes(), b"one")
