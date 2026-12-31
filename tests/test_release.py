"""Exercise release scripts with the real device matrix and no network access."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import device_matrix

# No real API or release calls. Record the tag update and release arguments.
GH = """#!/usr/bin/env bash
set -eu
case "$*" in
  "api repos/test/kernel/git/ref/heads/main "*) echo "$BRANCH_SHA" ;;
  "api repos/test/kernel/compare/$GITHUB_SHA...$BRANCH_SHA?"*)
    [[ $STATUS != error ]] || exit 1
    echo "$STATUS" ;;
  "api --paginate repos/test/kernel/actions/runs/123/artifacts?"*)
    [[ $STATUS == missing ]] || printf 'GT6-Source\\t42\\n' ;;
  "api repos/test/kernel/actions/artifacts/42/zip") cat ../source.zip ;;
  "api --paginate "*) printf '%s\\n' v2.4.0-r10 v2.4.0-r3 v2.4.0-r20-old v2.5.0-r19 ;;
  "release view "*) exit 1 ;;
  "api --method POST "*)
    [[ $STATUS != collision ]] || { echo "Tag already exists" >&2; exit 1; }
    printf '%s\\n' "$@" > tag.args ;;
  "release create "*) printf '%s\\n' "$@" > release.args ;;
  "release upload v2.4.0-r11 "*)
    [[ -s $4 ]]
    printf '%s\\n' "${4##*/}" >> "$RELEASE_TRACE"
    [[ $STATUS != fail_source || $4 != *-Source.tar.gz ]]
    [[ $STATUS != fail_kernel || $4 != *-AnyKernel3.zip ]] ;;
  "release edit v2.4.0-r11 --draft=false") echo published >> "$RELEASE_TRACE" ;;
  *) echo "Unexpected gh command: $*" >&2; exit 1 ;;
esac
"""


class ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        workflow = (ROOT / ".github/workflows/build-kernel-release.yml").read_text(encoding="utf-8")
        cls.inputs = yaml.safe_load(workflow)[True]["workflow_dispatch"]["inputs"]
        cls.devices = device_matrix.load_devices()

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        gh = self.work / "gh"
        gh.write_text(GH, encoding="utf-8", newline="\n")
        gh.chmod(0o755)
        self.env = dict(os.environ, PATH=str(self.work) + os.pathsep + os.environ["PATH"],
                        GH_TOKEN="fixture", GITHUB_REPOSITORY="test/kernel", GH_REPO="test/kernel",
                        GITHUB_SERVER_URL="https://github.com", GITHUB_REF="refs/heads/main",
                        GITHUB_ENV="build.env", SUSFS_BASE_VERSION="v2.4.0",
                        RELEASE_TYPE="Release", RELEASE_NAME="Test release")

    def run_script(self, script, *, cwd=None, fails=False, **env):
        result = subprocess.run(["bash", (ROOT / "scripts/release" / script).as_posix()],
                                cwd=cwd or self.work, env={**self.env, **env}, text=True, encoding="utf-8",
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(result.returncode != 0, fails, result.stdout)
        return result.stdout

    def test_release_matrix(self):
        devices = self.devices
        refs = {d["android_version"] + "-" + d["kernel_version"]: "a" * 40 for d in devices}
        self.env.update(MANAGER_VERSION="12345", MANAGER_COMMIT="b" * 40, MANAGER_REPO="https://example.org",
                        SUSFS_REFS=json.dumps(refs), BUILD_CHANNEL="Release", OPTIMIZE_LEVEL="O2",
                        ENABLE_BBG="false", ENABLE_NETWORK_ENHANCEMENT="false", USE_REKERNEL="false",
                        ENABLE_DROIDSPACES_NTSYNC="false", MLGO="true", USE_NOMOUNT="false")
        for variant in self.inputs["ksu_variant"]["options"]:
            with self.subTest(variant=variant):
                folder = self.work / variant
                folder.mkdir()
                out = folder / "downloaded-artifacts"
                out.mkdir()
                (out / "matrix.json").write_text(json.dumps(devices), encoding="utf-8")
                for d in devices:
                    name = f'{variant}-12345-{d["model_display"]}-{d["os_display"]}-AnyKernel3.zip'
                    (out / name).write_bytes(b"fixture")
                with zipfile.ZipFile(out / f"{variant}-Manager(12345).zip", "w") as archive:
                    archive.writestr("manager.apk", "fixture")
                (out / "susfs-module.zip").write_bytes(b"fixture")
                self.run_script("generate_notes.sh", cwd=folder, KSU_VARIANT=variant)
                assets = (folder / "release-assets.txt").read_text().splitlines()
                self.assertEqual(len(assets), len(devices) + 2)
                self.assertIn("release-manager/manager.apk", assets)
                notes = (folder / "release_notes.md").read_text(encoding="utf-8")
                self.assertIn("| LTO | thin |", notes)
                self.assertIn("*-Source.tar.gz", notes)

        # NoMount is required only when requested. A partial release must never be published.
        folder = self.work / "KernelSU"
        out = folder / "downloaded-artifacts"

        def check_missing(missing, **env):
            log = self.run_script("generate_notes.sh", cwd=folder, KSU_VARIANT="KernelSU", fails=True, **env)
            self.assertIn("Missing or duplicate " + missing, log)

        check_missing("NoMount module", USE_NOMOUNT="true")
        (out / "nomount-module.zip").write_bytes(b"fixture")
        self.run_script("generate_notes.sh", cwd=folder, KSU_VARIANT="KernelSU", USE_NOMOUNT="true")
        self.assertIn("downloaded-artifacts/nomount-module.zip", (folder / "release-assets.txt").read_text())
        (out / "susfs-module.zip").unlink()
        check_missing("SUSFS module")
        (out / "KernelSU-Manager(12345).zip").unlink()
        check_missing("manager archive")

    def test_publish(self):
        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.work, env=self.env, text=True).strip()

        git("init", "-q")
        git("-c", "user.name=test", "-c", "user.email=test@example.org", "-c", "commit.gpgSign=false",
            "commit", "-qm", "build", "--allow-empty")
        built = git("rev-parse", "HEAD")
        trace = self.work / "trace"
        self.env.update(GITHUB_SHA=built, BRANCH_SHA="c" * 40, GITHUB_RUN_ID="123", RELEASE_TRACE=str(trace))
        out = self.work / "downloaded-artifacts"
        out.mkdir()
        (out / "matrix.json").write_text("[{}]")
        (out / "GT6-AnyKernel3.zip").write_bytes(b"kernel")
        (self.work / "release-assets.txt").write_text("downloaded-artifacts/GT6-AnyKernel3.zip\n")
        with zipfile.ZipFile(self.work / "source.zip", "w") as archive:
            archive.writestr("GT6-Source.tar.gz", b"source")
            archive.writestr("SHA256SUMS", f"{hashlib.sha256(b'kernel').hexdigest()}  GT6-AnyKernel3.zip\n"
                             f"{hashlib.sha256(b'source').hexdigest()}  GT6-Source.tar.gz\n")
        tag = self.work / "tag.args"
        release = self.work / "release.args"
        for status in ("behind", "diverged", "error"):
            self.run_script("publish.sh", STATUS=status, fails=True)
            self.assertFalse(tag.exists())
            self.assertFalse(release.exists())
        self.run_script("publish.sh", STATUS="missing", BRANCH_SHA=built, fails=True)
        self.assertFalse(tag.exists())
        self.assertFalse(release.exists())
        log = self.run_script("publish.sh", STATUS="collision", BRANCH_SHA=built, fails=True)
        self.assertIn("Tag already exists", log)
        self.assertFalse(release.exists())
        self.run_script("publish.sh", GITHUB_SHA="d" * 40, STATUS="ahead", fails=True)
        self.assertFalse(tag.exists())
        uploads = ["GT6-Source.tar.gz", "GT6-AnyKernel3.zip"]
        for status, expected in (("fail_source", uploads[:1]), ("fail_kernel", uploads)):
            self.run_script("publish.sh", STATUS=status, BRANCH_SHA=built, fails=True)
            self.assertIn("--draft", release.read_text().splitlines())
            self.assertNotIn("downloaded-artifacts/", release.read_text())
            self.assertEqual(trace.read_text().splitlines(), expected)
            self.assertFalse((self.work / "build.env").exists())
            trace.unlink()
        self.run_script("publish.sh", STATUS="ahead", RELEASE_TYPE="Pre-Release")
        self.assertEqual(trace.read_text().splitlines(), uploads + ["published"])
        self.assertIn("sha=" + built, tag.read_text().splitlines())
        self.assertIn("ref=refs/tags/v2.4.0-r11", tag.read_text().splitlines())
        args = release.read_text().splitlines()
        self.assertIn("--verify-tag", args)
        self.assertIn("--prerelease", args)
        self.assertEqual(args[args.index("--target") + 1], built)
        self.assertIn("NEW_TAG=v2.4.0-r11", (self.work / "build.env").read_text().splitlines())
        self.run_script("publish.sh", STATUS="error", BRANCH_SHA=built)
        self.assertNotIn("--prerelease", release.read_text().splitlines())
