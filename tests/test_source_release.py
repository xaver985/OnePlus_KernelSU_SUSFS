"""Run the release workflow's source checks against local Actions ZIPs and a stub gh."""
import hashlib
import os
from pathlib import Path
import subprocess
import tempfile
import textwrap
import unittest
import zipfile


WORKFLOW = (Path(__file__).resolve().parents[1] / ".github/workflows/build-kernel-release.yml").read_text()
RELEASE = WORKFLOW.split("\n  trigger-release:", 1)[1]
MATCH = "Match kernel source artifacts"
UPLOAD = "Verify and upload kernel sources"


def step(name):
    block = RELEASE.split(f"      - name: {name}\n", 1)[1].split("\n      - name:", 1)[0]
    return textwrap.dedent(block.split("        run: |\n", 1)[1])


class SourceReleaseTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="source release ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.artifacts = self.root / "downloaded-artifacts"
        self.artifacts.mkdir()
        self.tmp = self.root / "tmp"
        self.tmp.mkdir()
        self.index = self.root / "index"
        self.uploads = self.root / "uploads"
        self.uploads.touch()
        gh = self.root / "gh"
        gh.write_text(r"""#!/bin/bash
set -eu
case "$1 $2" in
  "api --paginate")
    [[ $3 == "repos/test/fork/actions/runs/123/artifacts?per_page=100" ]]
    cat "$HOME/index" ;;
  "api repos/test/fork/actions/artifacts/"*/zip)
    id=${2%/zip}
    cat "$HOME/${id##*/}.zip" ;;
  "release upload")
    [[ $3 == tag && -s "$4" && $4 == *-Source.tar.gz ]]
    [[ $FAIL_UPLOAD != yes ]]
    basename "$4" >> "$HOME/uploads" ;;
  *) exit 2 ;;
esac
""")
        gh.chmod(0o755)

    def pair(self, prefix="GT6", artifact_id=1, wrong_path=False, wrong_source=False):
        kernel = self.artifacts / f"{prefix}-AnyKernel3.zip"
        kernel.write_bytes(b"test kernel")
        source = f"{prefix}-Source.tar.gz"
        data = b"test source"
        filename = f"../{kernel.name}" if wrong_path else kernel.name
        checks = (f"{hashlib.sha256(kernel.read_bytes()).hexdigest()}  {filename}\n"
                  f"{hashlib.sha256(data).hexdigest()}  {source}\n")
        with zipfile.ZipFile(self.root / f"{artifact_id}.zip", "w") as archive:
            archive.writestr(source, b"changed source" if wrong_source else data)
            archive.writestr("SHA256SUMS", checks)
        with self.index.open("a") as stream:
            stream.write(f"{prefix}-Source\t{artifact_id}\n")
        return kernel

    def execute(self, name, success=True, count=1, fail_upload="no"):
        env = dict(PATH=f"{self.root}:{os.defpath}", HOME=str(self.root), TMPDIR=str(self.tmp),
                   GH_REPO="test/fork", GITHUB_RUN_ID="123", NEW_TAG="tag",
                   EXPECTED_KERNELS=str(count), FAIL_UPLOAD=fail_upload)
        result = subprocess.run(["bash", "-c", step(name)], cwd=self.root, env=env,
                                text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, success, result.stdout + result.stderr)
        self.assertEqual(list(self.tmp.iterdir()), [])
        if not success:
            self.assertEqual(self.uploads.read_text(), "")

    def test_sources_precede_kernel_uploads(self):
        self.assertIn("pattern: '!*-Source'", RELEASE.split(MATCH, 1)[0])
        self.assertLess(RELEASE.index(MATCH), RELEASE.index("gh release create"))
        self.assertLess(RELEASE.index(UPLOAD), RELEASE.index("Upload Release Assets Dynamically"))
        self.pair()
        self.pair("second", 2)
        self.execute(MATCH, count=2)
        self.execute(UPLOAD)
        self.assertEqual(sorted(self.uploads.read_text().splitlines()),
                         ["GT6-Source.tar.gz", "second-Source.tar.gz"])

    def test_missing_or_ambiguous_source(self):
        self.pair()
        for content in ("other-Source\t1\n", "GT6-Source\t1\nGT6-Source\t2\n"):
            self.index.write_text(content)
            self.execute(MATCH, success=False)

    def test_incomplete_kernel_set(self):
        self.pair()
        self.execute(MATCH, success=False, count=2)

    def test_mismatched_kernel_or_checksum_path(self):
        for wrong_path in (False, True):
            self.index.write_text("")
            kernel = self.pair(wrong_path=wrong_path)
            if not wrong_path:
                kernel.write_bytes(b"changed kernel")
            self.execute(MATCH)
            self.execute(UPLOAD, success=False)

    def test_source_upload_failure_stops_release(self):
        self.pair()
        self.execute(MATCH)
        self.execute(UPLOAD, success=False, fail_upload="yes")

    def test_mismatched_source_or_failed_download(self):
        self.pair(wrong_source=True)
        self.execute(MATCH)
        self.execute(UPLOAD, success=False)
        (self.root / "1.zip").unlink()
        self.execute(UPLOAD, success=False)
