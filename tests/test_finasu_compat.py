"""Offline checks for the FinaSU 2.2 standalone feature fallback."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/finasu_compat/disable_path_hide.py"
SOURCE = """\
#ifdef CONFIG_KSU_SUSFS_SUS_PATH
extern bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino);
extern bool susfs_is_inode_sus_path(struct inode *inode);
#endif
#if defined(__aarch64__)
#if TEST
active_arm64_branch
#else
susfs_is_fuse_dirent_sus_path(sb, ino);
#endif
#else
int ksu_path_hide_handle(struct ksu_path_hide_cmd *cmd)
{
    if (cmd->op == KSU_PATH_HIDE_OP_STATUS) {
        cmd->supported = 0;
        return 0;
    }
    return -EOPNOTSUPP;
}
int __init ksu_path_hide_init(void) { return 0; }
void __exit ksu_path_hide_exit(void) {}
#endif
"""


class FinaSUCompatTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.kernel = Path(tmp.name)
        self.kbuild = self.kernel / "Kbuild"
        self.kbuild.write_text("kernelsu-objs += feature/path_hide.o\n")
        self.source = self.kernel / "feature/path_hide.c"
        self.source.parent.mkdir()

    def apply(self, succeeds=True):
        p = subprocess.run([sys.executable, str(SCRIPT), str(self.kernel)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode == 0, succeeds, p.stderr + p.stdout)
        if not succeeds:
            self.assertIn("::error::", p.stderr)

    def test_legacy_release_without_feature(self):
        self.kbuild.write_text("kernelsu-objs += core/init.o\n")
        self.apply()
        self.assertFalse(self.source.exists())

    def test_missing_source_for_declared_object(self):
        self.apply(succeeds=False)

    def test_idempotent_and_keeps_susfs(self):
        self.source.write_text(SOURCE)
        susfs = self.kernel / "extension/susfs.c"
        susfs.parent.mkdir()
        susfs.write_text("/* inline backend */\n")
        self.apply()
        once = self.source.read_text()
        self.assertNotIn("extern bool susfs_is_", once)
        self.assertIn("#if 0", once)
        self.apply()
        self.assertEqual(self.source.read_text(), once)
        self.assertEqual(susfs.read_text(), "/* inline backend */\n")

    @unittest.skipUnless(shutil.which("cpp"), "needs the C preprocessor")
    def test_arm64_preprocesses_only_unsupported_branch(self):
        self.source.write_text(SOURCE)
        self.apply()
        output = subprocess.check_output(
            ["cpp", "-P", "-D__aarch64__", "-DCONFIG_KSU_SUSFS_SUS_PATH", str(self.source)],
            text=True,
        )
        self.assertNotIn("susfs_is_", output)
        self.assertNotIn("active_arm64_branch", output)
        for marker in ("cmd->supported = 0;", "return -EOPNOTSUPP;",
                       "ksu_path_hide_init(", "ksu_path_hide_exit("):
            self.assertIn(marker, output)

    def test_drift_fails_before_writing(self):
        for token in ("#if defined(__aarch64__)", "cmd->supported = 0;",
                      "ksu_path_hide_handle(", "ksu_path_hide_init(", "ksu_path_hide_exit(",
                      "return -EOPNOTSUPP;", "extern bool"):
            with self.subTest(token=token):
                changed = SOURCE.replace(token, "changed")
                self.source.write_text(changed)
                self.apply(succeeds=False)
                self.assertEqual(self.source.read_text(), changed)
