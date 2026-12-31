"""Offline tests for the build gate, using fixture configs and thin archives."""
import gzip
import hashlib
import itertools
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CHECK = ROOT / "scripts/verify_kernel_config.py"
COMMON = """CONFIG_DEVTMPFS=y
CONFIG_KSU=y
CONFIG_KSU_SUSFS=y
CONFIG_KSU_HOOK_SUSFS_INLINE=y
CONFIG_KSU_SUSFS_SUS_PATH=y
CONFIG_SCHED_CLASS_EXT=y
"""
LSM = "landlock,lockdown,yama,integrity,selinux,smack,bpf"
BBG_LSM = LSM.replace("selinux", "selinux,baseband_guard")
BASE = COMMON + f"""CONFIG_SYSFS=y
CONFIG_MULTIUSER=y
CONFIG_SECURITY=y
CONFIG_SECURITY_PATH=y
CONFIG_SECURITY_LANDLOCK=y
CONFIG_SECURITY_SELINUX=y
CONFIG_SECURITY_NETWORK=y
CONFIG_AUDIT=y
CONFIG_NET=y
CONFIG_INET=y
CONFIG_NETWORK_SECMARK=y
CONFIG_LSM="{LSM}"
"""
BBG = BASE.replace(LSM, BBG_LSM) + "CONFIG_BBG=y\n"
NM = "CONFIG_NOMOUNT=y\n"
RE = "CONFIG_REKERNEL=y\nCONFIG_REKERNEL_NETWORK=y\n"


def image(text):
    return b"fixture-Image-IKCFG_ST" + gzip.compress(text.encode()) + b"IKCFG_ED"


class KernelConfigTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.config = self.out / ".config"
        self.auto = self.out / "include/config/auto.conf"
        self.auto.parent.mkdir(parents=True)
        self.boot = self.out / "Image"
        self.susfs = self.out / "fs/susfs.c"
        self.susfs.parent.mkdir()
        self.susfs.write_bytes(b"reviewed source")
        self.digest = hashlib.sha256(self.susfs.read_bytes()).hexdigest()

    def check(self, text, *, nm=False, re=False, post=False, error=None, prepare=False,
              variant="FinaSU", model="OP-ACE-3-PRO-6.1.141", os_version="C16",
              soc="pineapple", version="6.1.141", gki="android14-6.1", source_gki="android14-6.1",
              bbg=False, order=None):
        self.config.write_text(text)
        cmd = [sys.executable, str(CHECK), str(self.out), "--ksu", variant,
               "--nomount", str(nm).lower(), "--rekernel", str(re).lower(),
               "--model", model, "--os-version", os_version, "--soc", soc,
               "--kernel-version", version, "--gki", gki, "--source-gki", source_gki,
               "--bbg", str(bbg).lower(), "--susfs-sha256", self.digest]
        if prepare:
            cmd.append("--prepare-landlock")
        else:
            cmd += ["--expected-lsm", order or (BBG_LSM if bbg else LSM)]
        if post:
            cmd += ["--image", str(self.boot)]
        result = subprocess.run(cmd, cwd=self.out, capture_output=True, text=True, timeout=10)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("::error::", result.stderr)
            self.assertIn(error, result.stderr)
        return result.stdout.strip()

    def fs_archive(self, member="susfs.o"):
        (self.out / "fs" / member).write_bytes(b"fixture")
        (self.out / "fs/built-in.a").unlink(missing_ok=True)
        subprocess.run(["ar", "rcST", "fs/built-in.a", "fs/" + member], cwd=self.out, check=True)

    def security_archive(self, bbg=False, omit=None):
        self.fs_archive()
        members = ["selinux/hooks.o", "landlock/setup.o", "landlock/syscalls.o",
                   "landlock/object.o", "landlock/ruleset.o", "landlock/cred.o",
                   "landlock/ptrace.o", "landlock/fs.o"]
        if bbg:
            members += ["baseband-guard/baseband_guard.o", "baseband-guard/tracing/tracing.o",
                        "baseband-guard/blkdev_helper.o"]
        for name in members:
            obj = self.out / "security" / name
            obj.parent.mkdir(parents=True, exist_ok=True)
            obj.write_bytes(b"fixture")
        archive = self.out / "security/built-in.a"
        archive.unlink(missing_ok=True)
        subprocess.run(["ar", "rcST", "security/built-in.a",
                        *("security/" + n for n in members if n != omit)], cwd=self.out, check=True)

    def test_all_requested_states_and_reversals(self):
        for nm, re in itertools.product((False, True), repeat=2):
            text = BASE + NM * nm + RE * re
            self.check(text, nm=nm, re=re)
            self.check(text, nm=not nm, re=re, error="CONFIG_NOMOUNT")
            self.check(text, nm=nm, re=not re, error="CONFIG_REKERNEL")

    def test_explicit_off_and_missing_allowed(self):
        self.check(BASE + "# CONFIG_NOMOUNT is not set\nCONFIG_REKERNEL=n\n")

    def test_modules_rejected_in_both_directions(self):
        for name in ("NOMOUNT", "REKERNEL", "REKERNEL_NETWORK"):
            for enabled in (False, True):
                self.check(BASE + f"CONFIG_{name}=m\n", nm=enabled, re=enabled, error=name)

    def test_missing_network_suboption(self):
        self.check(BASE + "CONFIG_REKERNEL=y\n", re=True, error="CONFIG_REKERNEL_NETWORK")

    def test_ambiguous_duplicate_rejected(self):
        self.check(BASE + NM + "# CONFIG_NOMOUNT is not set\n", error="duplicate")

    def test_only_target_needs_scx(self):
        text = BASE.replace("CONFIG_SCHED_CLASS_EXT=y\n", "")
        for os_version in ("C16", "A16"):
            with self.subTest(os_version=os_version):
                self.check(text, os_version=os_version, error="SCHED_CLASS_EXT")
        for os_version in ("A15", "C15", "C17"):
            self.check(text, os_version=os_version)
        self.check(text, model="OP-ACE-3-PRO-6.1.118")
        self.check(text, model="OP-ACE-5-6.1.141")

    def test_scx_required_in_embedded_config(self):
        text = BASE + "CONFIG_IKCONFIG=y\n"
        self.auto.write_text(text)
        self.boot.write_bytes(image(text.replace("CONFIG_SCHED_CLASS_EXT=y\n", "")))
        self.check(text, post=True, error="Image: CONFIG_SCHED_CLASS_EXT")

    def test_finasu_and_boot_guards(self):
        for name in ("KSU", "KSU_SUSFS", "KSU_HOOK_SUSFS_INLINE", "KSU_SUSFS_SUS_PATH", "DEVTMPFS"):
            text = BASE.replace(f"CONFIG_{name}=y\n", "")
            self.check(text, error=name)
            if name == "KSU_HOOK_SUSFS_INLINE":
                for variant in ("SukiSU-Nova", "BakaSU"):
                    self.check(text, variant=variant)

    def test_post_build_syncconfig_drift(self):
        self.auto.write_text(BASE + NM)
        self.check(BASE, post=True, error="auto.conf: CONFIG_NOMOUNT")

    def test_ikconfig_drift_cannot_skip_image_check(self):
        self.auto.write_text(BASE + "CONFIG_IKCONFIG=y\n")
        self.check(BASE, post=True, error="CONFIG_IKCONFIG")

    def test_embedded_drift_and_damaged_image(self):
        self.security_archive()
        text = BASE + "CONFIG_IKCONFIG=y\n"
        self.auto.write_text(text)
        self.boot.write_bytes(image(text))
        self.check(text, post=True)
        self.boot.write_bytes(image(text + RE))
        self.check(text, post=True, error="Image: CONFIG_REKERNEL")
        for bad in (b"", image(text) * 2, image(text)[:-12], b"IKCFG_STbadIKCFG_ED"):
            self.boot.write_bytes(bad)
            self.check(text, post=True, error="configuration check failed")

    @unittest.skipUnless(shutil.which("ar"), "requires ar")
    def test_thin_archives_and_unrelated_objects(self):
        self.security_archive()
        text = BASE + NM + RE
        self.auto.write_text(text)
        self.boot.write_bytes(b"without IKCONFIG")
        for folder, obj in (("fs/nomount", "nomount.o"), ("drivers/rekernel", "rekernel_main.o")):
            path = self.out / folder
            path.mkdir(parents=True)
            archive = path / "built-in.a"
            for member in ("other.o", obj):
                (path / member).write_bytes(b"test")
                subprocess.run(["ar", "rcST", archive, path / member], check=True)
                if member == "other.o":
                    self.check(text, post=True, nm=True, re=True, error=folder)
        self.check(text, post=True, nm=True, re=True)

    def install_config_tool(self):
        # Stand in only for the external kernel tree's scripts/config.
        tool = self.out / "scripts/config"
        tool.parent.mkdir()
        tool.write_text(r"""#!/bin/bash
set -eu
[[ $1 == --file && $3 == -e && $4 == SECURITY_LANDLOCK ]]
sed -i -E '/^(# )?CONFIG_SECURITY_LANDLOCK[ =]/d' "$2"
echo CONFIG_SECURITY_LANDLOCK=y >> "$2"
if (( $# > 4 )); then
    [[ $# == 7 && $5 == --set-str && $6 == LSM ]]
    sed -i '/^CONFIG_LSM=/d' "$2"
    echo "CONFIG_LSM=\"$7\"" >> "$2"
fi
""")
        tool.chmod(0o755)

    def test_landlock_prepare_idempotent_preserves_vendor_order(self):
        self.install_config_tool()
        for bbg, base, order in ((False, BASE, LSM), (True, BBG, BBG_LSM)):
            for original in (order, order.removeprefix("landlock,"),
                             order.replace("landlock,lockdown", "vendor,lockdown,landlock")):
                expected = order if "landlock" not in original else original
                text = base.replace(order, original).replace("CONFIG_SECURITY_LANDLOCK=y",
                                                             "# CONFIG_SECURITY_LANDLOCK is not set")
                with self.subTest(bbg=bbg, original=original):
                    for _ in range(2):
                        self.assertEqual(self.check(text, bbg=bbg, prepare=True), expected)
                        text = self.config.read_text()
                        self.assertEqual(text.count("CONFIG_SECURITY_LANDLOCK=y"), 1)
                        self.assertEqual(text.count("CONFIG_LSM="), 1)
                        self.check(text, bbg=bbg, order=expected)

    def test_landlock_scope_excludes_other_devices_and_legacy_rom(self):
        for changed in (dict(model="OP-ACE-5-6.1.141", soc="kalama"), dict(os_version="C15"),
                        dict(os_version="A16"), dict(model="OP-ACE-3-PRO-6.1.118", version="6.1.118"),
                        dict(model="OP-ACE-5-6.6.66", gki="android15-6.6")):
            with self.subTest(**changed):
                self.assertEqual(self.check(COMMON, prepare=True, **changed), "")
                self.assertEqual(self.config.read_text(), COMMON)
                self.auto.write_text(COMMON)
                self.boot.write_bytes(b"without IKCONFIG")
                self.check(COMMON, post=True, **changed)

    def test_gt6_wrong_source_stops_before_injection(self):
        for drift in (dict(soc="kalama"), dict(version="6.1.118"), dict(gki="android15-6.6"),
                      dict(source_gki="android15-6.1")):
            with self.subTest(**drift):
                self.check(COMMON, prepare=True, error="Unexpected GT6", **drift)
                self.assertEqual(self.config.read_text(), COMMON)

    def test_olddefconfig_must_keep_landlock_and_dependencies(self):
        for name in ("SYSFS", "MULTIUSER", "SECURITY", "SECURITY_LANDLOCK", "SECURITY_PATH",
                     "SECURITY_SELINUX", "SECURITY_NETWORK", "NET", "INET", "AUDIT", "NETWORK_SECMARK"):
            self.check(BASE.replace(f"CONFIG_{name}=y", f"# CONFIG_{name} is not set"), error=name)
        self.check(BASE + "CONFIG_ARCH_EPHEMERAL_INODES=y\n", error="ARCH_EPHEMERAL_INODES")
        self.check(BASE + "CONFIG_SECURITY_LANDLOCK=y\n", error="duplicate")
        self.check(BBG, error="CONFIG_BBG")
        self.check(BBG.replace("CONFIG_BBG=y", "CONFIG_BBG=m"), bbg=True, error="CONFIG_BBG")

    def test_lsm_exact_names_quoting_order_and_duplicates(self):
        for value in ('"landlock,selinux', 'landlock,selinux"', '""', "'landlock,selinux'",
                      "landlock,,selinux", "landlock, selinux", "landlock,selinux,",
                      "landlock,selinux,landlock", "landlock,selinux,bpf,bpf",
                      "nolandlock,selinux", "landlock,selinux2", "selinux"):
            with self.subTest(value=value):
                self.check(BASE.replace(f'"{LSM}"', value), order=value.strip('"'), error="CONFIG_LSM")
        self.check(BASE + f'CONFIG_LSM="{LSM}"\n', error="duplicate CONFIG_LSM")
        self.check(BASE.replace(",yama", ""), error="CONFIG_LSM changed")
        self.check(BASE.replace("yama,integrity", "integrity,yama"), error="CONFIG_LSM changed")
        for value in (LSM, LSM + ",baseband_guard_old", "landlock,baseband_guard,selinux"):
            text = BBG.replace(BBG_LSM, value)
            for prepare in (False, True):
                self.check(text, bbg=True, order=value, prepare=prepare, error="baseband_guard")

    def test_final_configs_match_with_or_without_bbg(self):
        for bbg, base in ((False, BASE), (True, BBG)):
            text = base + "CONFIG_IKCONFIG=y\n"
            self.security_archive(bbg)
            self.auto.write_text(text.replace('"', ""))
            self.boot.write_bytes(image(text))
            self.check(text, post=True, bbg=bbg)
            for old, new in (("LANDLOCK=y", "LANDLOCK=m"), (",yama", ""), ("landlock,", ""),
                             ("CONFIG_IKCONFIG=y", ""), ("KSU_HOOK_SUSFS_INLINE=y", "")):
                drift = text.replace(old, new)
                for stage in ("final .config", "auto.conf", "Image"):
                    with self.subTest(stage=stage, old=old, bbg=bbg):
                        self.auto.write_text((drift if stage == "auto.conf" else text).replace('"', ""))
                        self.boot.write_bytes(image(drift if stage == "Image" else text))
                        error = "CONFIG_IKCONFIG" if old == "CONFIG_IKCONFIG=y" else stage
                        self.check(drift if stage == "final .config" else text,
                                   post=True, bbg=bbg, error=error)

    def test_old_image_with_embedded_config_cannot_skip_inspection(self):
        self.auto.write_text(BASE)
        self.boot.write_bytes(image(BASE + "CONFIG_IKCONFIG=y\n"))
        self.check(BASE, post=True, error="CONFIG_IKCONFIG")

    def test_security_archive_rejects_stale_or_empty_objects(self):
        self.auto.write_text(BBG)
        self.boot.write_bytes(b"without IKCONFIG")
        for member in ("landlock/syscalls.o", "baseband-guard/tracing/tracing.o", "selinux/hooks.o"):
            self.security_archive(True, omit=member)
            self.assertTrue((self.out / "security" / member).exists())
            self.check(BBG, bbg=True, post=True, error=member)
        self.security_archive(True)
        self.auto.write_text(BASE)
        self.check(BASE, post=True, error="unexpected BBG")
        self.security_archive(False)
        self.check(BASE, post=True)
        (self.out / "security/landlock/setup.o").write_bytes(b"")
        self.check(BASE, post=True, error="landlock/setup.o")

    def test_gt6_requires_verified_source_at_both_stages(self):
        self.auto.write_text(BASE)
        self.boot.write_bytes(b"no IKCONFIG")
        self.susfs.write_bytes(b"overwritten by another step")
        for post in (False, True):
            self.check(BASE, post=post, error="fs/susfs.c changed")
        self.digest = ""
        self.check(BASE, error="missing GT6 SUSFS patch digest")
        self.check(BASE, model="another")
        self.check(BASE, os_version="C15")

    def test_gt6_requires_susfs_member_not_just_a_stale_file(self):
        self.security_archive()
        self.auto.write_text(BASE)
        self.boot.write_bytes(b"no IKCONFIG")
        self.fs_archive("unrelated.o")
        self.assertTrue((self.out / "fs/susfs.o").is_file())
        self.check(BASE, post=True, error="fs/built-in.a: missing or empty susfs.o")
        self.fs_archive()
        (self.out / "fs/susfs.o").write_bytes(b"")
        self.check(BASE, post=True, error="fs/built-in.a: missing or empty susfs.o")
        self.fs_archive()
        self.check(BASE, post=True)

    def test_shared_action_only_exports_verified_image(self):
        self.install_config_tool()
        (self.out / "scripts" / CHECK.name).symlink_to(CHECK)
        self.security_archive(True)
        action = (ROOT / ".github/actions/build-kernel/action.yml").read_text()
        step = (ROOT / "scripts/build/compile_kernel.sh").read_text()
        self.assertIn('scripts/build/compile_kernel.sh"', action)
        self.assertLess(step.index('configure_kernel.sh" final'), step.index('config_check=('))
        self.assertLess(step.index('olddefconfig'), step.index("validate_manager_config.sh"))
        # Execute the actual two gates, including pipefail through tee.
        # Model olddefconfig and Kbuild with controlled fixture outputs.
        prepare = step[step.index("config_check=("):step.index("\nverify_config\n") + len("\nverify_config\n")]
        finish = step[step.index('verify_config --image "$IMG"'):step.index("IMG_SIZE=$(stat")]
        shell = r"""set -euo pipefail
kbuild=(make)
make() {
    [[ $* == *olddefconfig ]]
    if [[ $drift == early ]]; then sed -i '/SECURITY_LANDLOCK/d' .config; fi
}
""" + prepare + """
if [[ $drift == susfs ]]; then echo changed > fs/susfs.c; fi
if [[ $drift == lost_ikconfig ]]; then
    sed -i '/CONFIG_IKCONFIG/d' .config include/config/auto.conf
    echo without-IKCONFIG > Image
fi
IMG=Image
""" + finish
        output = self.out / "output"
        for drift in ("gki", "early", "late", "lost_ikconfig", "susfs", "none"):
            self.susfs.write_bytes(b"reviewed source")
            text = BBG + "CONFIG_IKCONFIG=y\n"
            self.config.write_text(text.replace("CONFIG_SECURITY_LANDLOCK=y\n", ""))
            self.auto.write_text(text.replace('"', ""))
            self.boot.write_bytes(image(text.replace(",yama", "") if drift == "late" else text))
            env = dict(os.environ, OUT=".", GITHUB_WORKSPACE=str(self.out), GITHUB_OUTPUT=str(output),
                       COMMON_KERNEL_FOLDER=str(self.out), OP_MODEL="OP-ACE-3-PRO-6.1.141",
                       OP_OS_VERSION="C16", OP_SOC="pineapple", TKERNEL_VER="6.1.141",
                       OP_ANDROID_VERSION="android14", OP_KERNEL_VERSION="6.1", OP_BBG="true",
                       ANDROID_VER="android15" if drift == "gki" else "android14", KERNEL_VER="6.1",
                       GT6_SUSFS_SHA256=self.digest,
                       BUILD_INPUT_KSU_TYPE="FinaSU", BUILD_INPUT_USE_NOMOUNT="false",
                       BUILD_INPUT_USE_REKERNEL="false", drift=drift)
            result = subprocess.run(["bash", "-c", shell], cwd=self.out, env=env,
                                    capture_output=True, text=True, timeout=10)
            if drift == "none":
                self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
                digest = hashlib.sha256(self.boot.read_bytes()).hexdigest()
                self.assertEqual(output.read_text().splitlines(),
                                 [f"verified_image={self.boot}", f"verified_sha256={digest}"])
            else:
                self.assertNotEqual(result.returncode, 0)
                if drift == "gki":
                    self.assertIn("Unexpected GT6 GKI", result.stderr)
                elif drift == "susfs":
                    self.assertIn("final .config: fs/susfs.c changed", result.stdout)
                elif drift == "lost_ikconfig":
                    self.assertIn("final .config: CONFIG_IKCONFIG expected y", result.stdout)
                else:
                    self.assertIn("olddefconfig:" if drift == "early" else "Image:", result.stdout)
                self.assertFalse(output.exists())
        stats = action.split("id: collect_stats", 1)[1].split("id: create_zip", 1)[0]
        self.assertIn("VERIFIED_IMAGE: ${{ steps.build_kernel_step.outputs.verified_image }}", stats)
        self.assertIn("VERIFIED_SHA256: ${{ steps.build_kernel_step.outputs.verified_sha256 }}", stats)
        package = action.split("id: create_zip", 1)[1].split("run:", 1)[0]
        self.assertIn("IMAGE_PATH: ${{ steps.build_kernel_step.outputs.verified_image }}", package)
        self.assertIn("IMAGE_SHA256: ${{ steps.collect_stats.outputs.image_sha256 }}", package)

    def test_final_driver_settings_override_vendor_defaults(self):
        action = (ROOT / ".github/actions/build-kernel/action.yml").read_text()
        for name in ("nomount", "rekernel"):
            step = action.split(f"inputs.use_{name} == 'true'", 1)[1].split("    - name:", 1)[0]
            self.assertIn(f'integrate_optional_driver.sh" {name}', step)
        tool = self.out / "scripts/config"
        tool.parent.mkdir()
        tool.write_text(r"""#!/bin/bash
set -eu
[[ $1 == --file ]]
file=$2
shift 2
while (( $# )); do
    sed -i -E "/^(# )?CONFIG_$2[ =]/d" "$file"
    case "$1" in
        -e) echo "CONFIG_$2=y" >> "$file" ;;
        -d) echo "# CONFIG_$2 is not set" >> "$file" ;;
        *) exit 1 ;;
    esac
    shift 2
done
""")
        tool.chmod(0o755)
        for nm, re in itertools.product((False, True), repeat=2):
            self.config.write_text(BASE + NM * (not nm) + RE * (not re))
            env = dict(os.environ, OUT=".", COMMON_KERNEL_FOLDER=str(self.out),
                       BUILD_INPUT_USE_NOMOUNT=str(nm).lower(), BUILD_INPUT_USE_REKERNEL=str(re).lower(),
                       BUILD_INPUT_OPTIMIZE_LEVEL="O2", OP_LTO="thin", CUSTOM_LOCALVERSION="")
            subprocess.run(["bash", ROOT / "scripts/build/configure_kernel.sh", "final"],
                           env=env, check=True, timeout=10)
            self.check(self.config.read_text(), nm=nm, re=re)

    def test_custom_and_release_share_gates_with_or_without_ccache(self):
        for workflow in ("oneplus-custom.yml", "build-kernel-release.yml"):
            text = (ROOT / ".github/workflows" / workflow).read_text()
            job = text[:text.index("uses: ./.github/actions/build-kernel")].rsplit("needs: [", 1)[1]
            self.assertIn("prepare_ccache", job)
            self.assertIn("!cancelled()", job)
            self.assertNotIn("needs.prepare_ccache.result == 'success'", job)
            inputs = text.split("uses: ./.github/actions/build-kernel", 1)[1].split("\n\n", 1)[0]
            for mapping in ("clean: ${{ inputs.clean_build }}", "use_rekernel: ${{ inputs.use_rekernel }}",
                            "use_nomount: ${{ inputs.use_nomount || false }}"):
                self.assertIn(mapping, inputs)


if __name__ == "__main__":
    unittest.main()
