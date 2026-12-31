"""Exercise the GT6 scheduler patch with local source excerpts and real Git."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/oneplus_compat/apply_kernel_fixes.py"
PATCH = SCRIPT.with_name("ace3-pro-scx-lifetime.patch")
DEVICE = json.loads((ROOT / "configs/c16/OnePlus-Ace3-Pro-6.1.141.json").read_text())


class ScxLifetimeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # The unpacked kernel lives under the workflow checkout, outside its index.
        subprocess.run(["git", "init", "-q", tmp.name], check=True)
        self.kernel = Path(tmp.name) / "common"
        self.scheduler = self.kernel / "kernel/sched"
        self.scheduler.mkdir(parents=True)
        self.makefile = self.kernel / "Makefile"
        self.makefile.write_text("VERSION = 6\nPATCHLEVEL = 1\nSUBLEVEL = 141\n")

    def apply(self, model=DEVICE["model"], os_version=DEVICE["os_version"], soc=DEVICE["soc"]):
        env = dict(os.environ, OP_MODEL=model, OP_OS_VERSION=os_version)
        return subprocess.run([sys.executable, str(SCRIPT), str(self.kernel), soc],
                              env=env, capture_output=True, text=True, timeout=10)

    def write_preimages(self):
        # Construct only the preimage lines of each hunk, without vendor downloads.
        patch = PATCH.read_text()
        for name in ("core.c", "ext.c", "ext.h"):
            section = patch.split(f"+++ b/kernel/sched/{name}\n", 1)[1].split("diff --git ", 1)[0]
            lines = [line[1:] for line in section.splitlines(True) if line.startswith((" ", "-"))]
            (self.scheduler / name).write_text("".join(lines))

    def test_apply_and_reapply(self):
        self.write_preimages()
        first = self.apply()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertIn("applied Ace 3 Pro SCX lifetime fix", first.stdout)
        self.assertIn("ret = scx_pre_fork(p);", (self.scheduler / "core.c").read_text())
        ext = (self.scheduler / "ext.c").read_text()
        self.assertIn("kfree(p->scx);", ext)
        self.assertEqual(ext.count("scx_free_task_entity(p);"), 2)
        self.assertIn("refcount_inc_not_zero(&p->usage)", ext)
        self.assertIn("int scx_pre_fork(", (self.scheduler / "ext.h").read_text())

        again = self.apply(os_version="A16")
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertIn("SCX lifetime fix already applied", again.stdout)

    def test_partial_fix_is_never_treated_as_applied(self):
        self.write_preimages()
        header = self.scheduler / "ext.h"
        before = header.read_bytes()
        self.assertEqual(self.apply().returncode, 0)
        header.write_bytes(before)
        mixed = {p.name: p.read_bytes() for p in self.scheduler.iterdir()}
        result = self.apply()
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("already applied", result.stdout)
        self.assertEqual({p.name: p.read_bytes() for p in self.scheduler.iterdir()}, mixed)

    def test_missing_sources_fail_on_target(self):
        for os_version in ("C16", "A16"):
            with self.subTest(os_version=os_version):
                result = self.apply(os_version=os_version)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("kernel/sched/", result.stderr)

    def test_wrong_soc_or_kernel_rejected_before_patching(self):
        for soc, sublevel in (("other", 141), ("pineapple", 118), ("pineapple", None)):
            with self.subTest(soc=soc, sublevel=sublevel):
                if sublevel is None:
                    self.makefile.unlink()
                else:
                    self.makefile.write_text(f"VERSION = 6\nPATCHLEVEL = 1\nSUBLEVEL = {sublevel}\n")
                result = self.apply(soc=soc)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Unexpected Ace 3 Pro", result.stderr)

    def test_other_devices_untouched(self):
        for inputs in (dict(model="OP-ACE-3-PRO-6.1.118"), dict(model="OP-ACE-5-6.1.141"),
                       dict(os_version="C15"), dict(os_version="C17")):
            with self.subTest(**inputs):
                result = self.apply(**inputs)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("SCX lifetime fix", result.stdout)
