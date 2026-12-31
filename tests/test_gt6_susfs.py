"""Exercise the GT6 patch step with inert additions and both observed guard layouts."""

import hashlib
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from scripts.susfs_compat import apply_gt6_susfs as guard


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/susfs_compat/apply_susfs.sh"
OLD = "\tif (uid < 10000) {\n\t\treturn false;\n\t}\n"
NEW = "\tif (uid < 10000)\n\t\treturn false;\n\n\t// vendor guard\n\tif (!current->seccomp.mode)\n\t\treturn false;\n"
MAPPING = '\tif (!inode->i_mapping) {\n\t\tSUSFS_LOGE("inode->i_mapping is NULL\\n");\n'
SOURCE = """bool susfs_is_inode_sus_path(struct inode *inode)
{
	uid_t uid = current_uid().val %% 100000;
	struct fuse_inode *fi = NULL;

%s
""" + MAPPING + """		return false;
	}

	if (inode->i_sb->s_magic == FUSE_SUPER_MAGIC) {
		return true;
	}
	return false;
}
"""
EXTRA = "".join(f"\t\t/* fixture {i} */\n" for i in range(12))
PATCH = """diff --git a/fs/susfs.c b/fs/susfs.c
index a33a809..405e416 100644
--- a/fs/susfs.c
+++ b/fs/susfs.c
@@ -372,4 +372,16 @@ bool susfs_is_inode_sus_path(struct inode *inode)
 {
""" + " \tstruct fuse_inode *fi = NULL;\n" + "".join("+" + s for s in EXTRA.splitlines(True)) + (
    " \tif (!susfs_is_current_proc_umounted_app()) {\n \t\treturn false;\n"
) + """diff --git a/other b/other
--- a/other
+++ b/other
@@ -1 +1 @@
-old
+new
"""


class GT6SusfsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "common"
        self.root.mkdir()
        (self.root / "fs").mkdir()
        (self.root / "common").mkdir()
        self.path = self.root / "fs/susfs.c"
        self.other = self.root / "other"
        self.patch = self.root / "common/hide_adb_jdwp_sockets.patch"
        self.patch.write_text(PATCH)
        self.other.write_text("old\n")

    def stage(self, **changes):
        source = SCRIPT.read_text()
        line = source.index("apply_gt6_susfs.py")
        step = source[source.rindex("\nif ", 0, line):source.index("\nfi\n", line) + 4]
        env = dict(os.environ, GITHUB_WORKSPACE=str(ROOT), KERNEL_PATCHES_FOLDER=str(self.root),
                   GITHUB_ENV=str(self.root / "env"),
                   OP_MODEL="OP-ACE-3-PRO-6.1.141", OP_OS_VERSION="C16", OP_SOC="pineapple",
                   TKERNEL_VER="6.1.141")
        env.update(changes)
        return subprocess.run(["bash", "-euo", "pipefail", "-c", step], cwd=self.root,
                              env=env, capture_output=True, text=True, timeout=10)

    def apply_fixture(self):
        # Use harmless markers in place of the external insertion.
        with mock.patch.object(guard, "INSERTION_SHA256", hashlib.sha256(EXTRA.encode()).hexdigest()):
            guard.apply(self.patch, self.root)

    def test_stage_publishes_digest_of_result_only_for_gt6(self):
        # Stand in for the reviewed upstream addition, then execute the real
        # shell handoff and compare what the build will read from GITHUB_ENV.
        workspace = self.root / "checkout"
        helper = workspace / "scripts/susfs_compat/apply_gt6_susfs.py"
        helper.parent.mkdir(parents=True)
        helper.write_text("from pathlib import Path\nPath('fs/susfs.c').write_bytes(b'checked')\n")
        self.path.write_text("initial")
        result = self.stage(GITHUB_WORKSPACE=str(workspace))
        self.assertEqual(result.returncode, 0, result.stderr)
        digest = hashlib.sha256(b"checked").hexdigest()
        self.assertEqual((self.root / "env").read_text(), f"GT6_SUSFS_SHA256={digest}\n")

    def test_real_gate_rejects_unreviewed_insertion(self):
        self.path.write_text(SOURCE % NEW)
        result = self.stage()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unreviewed SUSFS insertion", result.stderr)
        self.assertEqual(self.path.read_text(), SOURCE % NEW)
        self.assertEqual(self.other.read_text(), "old\n")

    def test_guard_and_existing_insertion_point_preserved(self):
        for guards in (OLD, NEW):
            with self.subTest(guards=guards):
                base = SOURCE % guards
                self.path.write_text(base)
                self.other.write_text("old\n")
                self.apply_fixture()
                self.assertEqual(self.other.read_text(), "new\n")
                expected = base.replace(MAPPING, MAPPING + EXTRA)
                self.assertEqual(self.path.read_text(), expected)
                with self.assertRaises(ValueError):
                    self.apply_fixture()
                self.assertEqual(self.path.read_text(), expected)
                self.assertEqual(self.patch.read_text(), PATCH)

    def test_broken_output_and_unknown_layouts_fail_before_other_edits(self):
        base = SOURCE % NEW
        for source in (base.replace("mode)\n", "mode)\n" + EXTRA), base + base,
                       base.replace("seccomp.mode", "unknown"), base.replace(MAPPING, ""),
                       base.replace(MAPPING, "//" + MAPPING), "//" + base):
            self.path.write_text(source)
            with self.assertRaises(ValueError):
                self.apply_fixture()
            self.assertEqual(self.path.read_text(), source)
            self.assertEqual(self.other.read_text(), "old\n")

    def test_preprocessor_drift_and_early_returns_are_rejected(self):
        base = SOURCE % NEW
        for changed in (base.replace("100000;", "1000;"),
                        base.replace("struct fuse_inode", "return false;\n\tstruct fuse_inode"),
                        base.replace("// vendor guard", "// vendor guard \\"),
                        base.replace("if (inode->i_sb", "return false;\n\tif (inode->i_sb"),
                        base.replace("if (!current", "if (current")):
            with self.subTest(source=changed):
                self.path.write_text(changed)
                with self.assertRaises(ValueError):
                    self.apply_fixture()
                self.assertEqual(self.path.read_text(), changed)
                self.assertEqual(self.other.read_text(), "old\n")

    def test_exact_model_cannot_fall_through_to_a_fuzzy_patch(self):
        self.patch.write_text(PATCH[PATCH.index("diff --git a/other"):])
        for change in (dict(OP_SOC="other"), dict(TKERNEL_VER="6.1.118"),
                       dict(OP_SOC=""), dict(TKERNEL_VER="")):
            result = self.stage(**change)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Unexpected GT6", result.stderr)
            self.assertEqual(self.other.read_text(), "old\n")
            self.assertFalse((self.root / "env").exists())

    def test_nested_checkout_applies_the_patch_to_the_kernel_tree(self):
        subprocess.run(["git", "init", "-q", self.root.parent], check=True)
        self.path.write_text(SOURCE % NEW)
        self.apply_fixture()
        self.assertEqual(self.path.read_text(), (SOURCE % NEW).replace(MAPPING, MAPPING + EXTRA))
        self.assertEqual(self.other.read_text(), "new\n")

    def test_patch_drift_and_other_hunk_failure_do_not_partially_apply(self):
        base = SOURCE % NEW
        self.path.write_text(base)
        for patch in (PATCH.replace("+\t\t/* fixture 1 */", "-changed"),
                      PATCH.replace("-old", "-unexpected"), PATCH.replace("fixture 1 ", "changed 1 "),
                      PATCH + PATCH):
            self.patch.write_text(patch)
            with self.assertRaises(ValueError):
                self.apply_fixture()
            self.assertEqual(self.path.read_text(), base)
            self.assertEqual(self.other.read_text(), "old\n")

    def test_other_targets_keep_their_original_command(self):
        self.patch.write_text(PATCH[PATCH.index("diff --git a/other"):])
        for change in (dict(OP_MODEL="another"), dict(OP_OS_VERSION="C15"),
                       dict(OP_MODEL="OP-ACE-3-PRO-6.1.118", TKERNEL_VER="6.1.118")):
            self.other.write_text("old\n")
            self.assertEqual(self.stage(**change).returncode, 0)
            self.assertEqual(self.other.read_text(), "new\n")
            self.assertFalse((self.root / "env").exists())
