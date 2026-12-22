"""Synthetic privacy checks. No account, network or local configuration required."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "Tools"))
import scan_public as check


class PublicFiles(unittest.TestCase):
    def test_markers(self):
        for value in [
            "/Users/" + "private-demo/Documents",
            "%2FUsers%2F" + "private-demo",
            "https://" + "proxy.example.org/client/subscribe?token=sample",
            "https://" + "member:sample@" + "proxy.example.org",
            "ss://" + "c2FtcGxl",
            "member@" + "mail.example.org",
            "server" + ": upstream.example.org",
            "password" + ": sample",
            '{"username"' + ': "member"}',
            "ip=" + ".".join(["93", "184", "216", "34"]),
        ]:
            self.assertTrue(check.check_line(value))
        for value in [
            "/Users/YOUR_NAME/Documents", "http://127.0.0.1:8000", "192.0.2.42",
            "https://demo.example/client/subscribe?token=test", "server: upstream.invalid",
        ]:
            self.assertIsNone(check.check_line(value))

    def test_file_types_and_images(self):
        for name in ["build/output.py", "Backups/snapshot.txt", "foo.json", ".env", "RouteBar.app",
                     "exit/config.yaml", "docs/images/unreviewed.png", ".github/workflows/unknown.yml"]:
            self.assertFalse(check.allowed(Path(name)))
        self.assertTrue(check.allowed(Path(".github/workflows/security.yml")))
        self.assertTrue(check.inspect(Path("docs/images/apps.png"), b"altered"))

    def test_index_worktree_and_redaction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
            env.update(GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
            isolated = patch.dict(os.environ, env, clear=True)
            isolated.start()
            self.addCleanup(isolated.stop)

            def git(*args):
                subprocess.run(["git", *args], check=True, cwd=root, capture_output=True)

            def scan():
                log = StringIO()
                with redirect_stderr(log), redirect_stdout(log):
                    result = check.scan(root)
                self.assertNotIn("private-demo", log.getvalue())
                return result

            git("init", "--quiet")
            path = root / "private-demo.md"
            path.write_text("/Users/" + "private-demo/work")
            self.assertEqual(scan(), 1)  # untracked
            git("add", path.name)
            path.write_text("demo")
            self.assertEqual(scan(), 1)  # still staged
            git("add", path.name)
            self.assertEqual(scan(), 0)
            path.unlink()
            path.symlink_to("missing")
            self.assertEqual(scan(), 2)
