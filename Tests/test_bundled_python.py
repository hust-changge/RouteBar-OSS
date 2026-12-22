"""Offline checks for the bundled interpreter. Never contact a release server."""
import hashlib
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "Tools"))
import bundle_python as runtime


class PythonBundleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_digest_corruption_and_symlink(self):
        src = self.root / "source"
        src.write_bytes(b"payload")
        alias = self.root / "alias"
        alias.symlink_to(src)
        with patch.object(runtime, "SHA256", hashlib.sha256(b"payload").hexdigest()):
            self.assertTrue(runtime.verified(src))
            self.assertFalse(runtime.verified(alias))
            src.write_bytes(b"changed")
            self.assertFalse(runtime.verified(src))

    def test_refuse_unrelated_destination(self):
        existing = self.root / "Python"
        existing.mkdir()
        keep = existing / "keep"
        keep.write_bytes(b"not a build")
        with patch.object(runtime.shutil, "which", return_value="/usr/bin/zstd"), \
             patch.object(runtime, "download", side_effect=AssertionError("network")), \
             self.assertRaises(SystemExit):
            runtime.bundle(existing)
        self.assertEqual(keep.read_bytes(), b"not a build")

    def test_failed_move_restores_previous_build(self):
        dest = self.root / "Python"
        dest.mkdir()
        receipt = dest / "NOTICE.txt"
        receipt.write_text(runtime.NOTICE)

        def extract(_, scratch):
            copy = scratch / "new"
            copy.mkdir()
            (copy / "NOTICE.txt").write_text("new")
            return copy

        with patch.object(runtime.shutil, "which", return_value="/usr/bin/zstd"), \
             patch.object(runtime, "download", return_value=None), \
             patch.object(runtime, "extract", side_effect=extract), \
             patch.object(runtime, "smoke_test", side_effect=[None, RuntimeError("invalid")]), \
             self.assertRaises(RuntimeError):
            runtime.bundle(dest)
        self.assertEqual(receipt.read_text(), runtime.NOTICE)

    def test_relocate_without_build_environment(self):
        source = PROJECT / "build/RouteBar.app/Contents/Resources/Python"
        if not (source / "bin/python3").is_file():
            self.skipTest("Build the app first to test the actual bundled interpreter")
        moved = self.root / "移动 路径.app/Contents/Resources/Python"
        shutil.copytree(source, moved)
        self.assertTrue((moved / "licenses/LICENSE.cpython.txt").is_file())
        runtime.smoke_test(moved)
        self.assertFalse(any(moved.rglob("*.pyc")))
