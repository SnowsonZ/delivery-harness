"""The old-test gate must prepare the configured interpreter without altering judges."""
from __future__ import annotations

import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from engine.checks import base_tests


@unittest.skipUnless(os.name == "posix", "POSIX runtime launcher")
class BaseTestsRuntimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Fixture")
        self.git("config", "user.email", "fixture@example.test")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, text=True).strip()

    def write(self, path, text):
        dest = self.repo / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8")

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        return self.git("rev-parse", "HEAD")

    def baseline(self, runtime=".runtime/bin/python"):
        self.write(".harness/config/checks.toml", f'[runtime]\npython = "{runtime}"\n')
        self.write("app.py", "VALUE = 7\n")
        self.write("tests/test_app.py", '''import subprocess
import sys
import unittest
from pathlib import Path
from app import VALUE

class TestRuntime(unittest.TestCase):
    def test_runtime(self):
        executable = Path.cwd() / ".runtime/bin/python"
        self.assertEqual(subprocess.check_output([executable, "-c", "import sys; print(sys.executable)"],
                                                text=True).strip(), sys.executable)
        self.assertEqual(VALUE, 7)
''')
        return self.commit()

    def test_missing_runtime_provisioned_from_base_not_head(self):
        base = self.baseline()
        self.write(".harness/config/checks.toml", '[runtime]\npython = "tests/test_app.py"\n')
        head = self.commit()
        self.assertEqual(base_tests.run(base, head, self.repo), (True, True, "OK"))
        self.assertFalse((self.repo / ".runtime").exists())
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_runtime_does_not_mask_product_regression(self):
        base = self.baseline()
        self.write("app.py", "VALUE = 8\n")
        head = self.commit()
        self.assertEqual(base_tests.run(base, head, self.repo), (False, True, "FAILED (failures=1)"))

    def test_symlink_ancestor_is_rejected_without_external_write(self):
        base = self.baseline()
        outside = self.root / "outside"
        outside.mkdir()
        (self.repo / ".runtime").symlink_to(outside, target_is_directory=True)
        head = self.commit()
        with self.assertRaisesRegex(RuntimeError, "运行时.*符号链接"):
            base_tests.run(base, head, self.repo)
        self.assertEqual(list(outside.iterdir()), [])
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_escape_path_is_rejected(self):
        base = self.baseline("../escaped-python")
        with self.assertRaisesRegex(RuntimeError, "运行时.*相对路径"):
            base_tests.run(base, base, self.repo)

    def test_deleted_tracked_runtime_is_not_recreated(self):
        self.baseline()
        self.write(".runtime/bin/python", f"#!/bin/sh\nexec {shlex.quote(sys.executable)} \"$@\"\n")
        target = self.repo / ".runtime/bin/python"
        target.chmod(0o755)
        base = self.commit()
        self.assertEqual(base_tests.run(base, base, self.repo), (True, True, "OK"))
        target.unlink()
        head = self.commit()
        self.assertEqual(base_tests.run(base, head, self.repo), (False, True, "FAILED (errors=1)"))

    def test_existing_head_runtime_is_not_overwritten(self):
        base = self.baseline()
        self.write(".runtime/bin/python", "#!/bin/sh\necho wrong\n")
        target = self.repo / ".runtime/bin/python"
        target.chmod(0o755)
        head = self.commit()
        self.assertEqual(base_tests.run(base, head, self.repo), (False, True, "FAILED (failures=1)"))

    def test_absolute_path_is_rejected(self):
        base = self.baseline(str(self.root / "absolute-python"))
        with self.assertRaisesRegex(RuntimeError, "运行时.*相对路径"):
            base_tests.run(base, base, self.repo)
        self.assertFalse((self.root / "absolute-python").exists())

    def test_final_symlink_is_rejected_without_external_write(self):
        base = self.baseline()
        outside = self.root / "not-created"
        target = self.repo / ".runtime/bin/python"
        target.parent.mkdir(parents=True)
        target.symlink_to(outside)
        head = self.commit()
        with self.assertRaisesRegex(RuntimeError, "运行时.*符号链接"):
            base_tests.run(base, head, self.repo)
        self.assertFalse(outside.exists())

    def test_deleted_uninitialized_gitlink_ancestor_is_not_recreated(self):
        self.baseline()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},.runtime")
        self.git("commit", "-qm", "track an unavailable submodule")
        base = self.git("rev-parse", "HEAD")
        self.assertTrue(self.git("ls-tree", base, "--", ".runtime").startswith("160000 commit "))
        self.git("update-index", "--force-remove", ".runtime")
        self.git("commit", "-qm", "delete the submodule")
        head = self.git("rev-parse", "HEAD")
        self.assertEqual(base_tests.run(base, head, self.repo), (False, True, "FAILED (errors=1)"))
