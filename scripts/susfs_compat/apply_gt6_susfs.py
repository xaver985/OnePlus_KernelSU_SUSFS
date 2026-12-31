#!/usr/bin/env python3
"""Keep the GT6 #20 insertion point without splitting an unbraced SUSFS guard."""

import difflib
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path


# Only relocate the reviewed insertion shared by #20 and #21. External
# repositories still follow the workflow's normal source selection.
INSERTION_SHA256 = "3944d876f244465fdc7cb9ffc14b11024cfadfe89828a297d15c70fad498f5e9"
TARGET = "fs/susfs.c"
HEADER = "bool susfs_is_inode_sus_path(struct inode *inode)"
SECTION = f"diff --git a/{TARGET} b/{TARGET}\n"
# Keep the complete prologue, including the UID computation. In #21 the
# seccomp condition has no braces and must still own the next return.
DECLARATIONS = "uid_t uid = current_uid().val % 100000; struct fuse_inode *fi = NULL; "
GUARDS = (
    "if (uid < 10000) { return false; }",
    "if (uid < 10000) return false; if (!current->seccomp.mode) return false;",
)
ANCHOR = '\tif (!inode->i_mapping) {\n\t\tSUSFS_LOGE("inode->i_mapping is NULL\\n");\n'


def adapt(source, patch):
    # The supplier hunk has only two context lines per side. GNU patch's default
    # fuzz=2 can discard all four and insert at the old line number (#21).
    if source.count(HEADER) != 1 or patch.count(SECTION) != 1:
        raise ValueError("missing or ambiguous function or patch section")
    start = source.index(HEADER)
    prefix = source[source.rfind("\n", 0, start) + 1:start].strip()
    if prefix not in ("", "__attribute__((hot))"):
        raise ValueError("unexpected SUSFS function declaration")
    body = source[start:source.index("\n}", start)]
    prologue, anchor, tail = body.partition(ANCHOR)
    after = "\t\treturn false;\n\t}\n\n\tif (inode->i_sb->s_magic == FUSE_SUPER_MAGIC) {"
    if not anchor or not prologue.endswith("\n") or not tail.startswith(after):
        raise ValueError("mapping guard or following FUSE branch changed")
    # C splices continued lines before stripping comments. Reject them rather
    # than allowing a comment to swallow a guard or return.
    if "\\" in prologue or not prologue.startswith(HEADER + "\n{\n"):
        raise ValueError("unexpected SUSFS function prologue")
    statements = prologue[len(HEADER + "\n{\n"):]
    statements = " ".join(re.sub(r"(?m)^[ \t]*//[^\n]*", "", statements).split())
    if not statements.startswith(DECLARATIONS) or statements[len(DECLARATIONS):] not in GUARDS:
        raise ValueError("unexpected UID or seccomp control flow")

    left, _, rest = patch.partition(SECTION)
    section, boundary, right = rest.partition("\ndiff --git ")
    rows = section.rstrip("\n").splitlines(keepends=True)
    if (len(rows) != 20 or rows[1:3] != [f"--- a/{TARGET}\n", f"+++ b/{TARGET}\n"]
            or not re.fullmatch(r"@@ -\d+,4 \+\d+,16 @@ " + re.escape(HEADER) + r"\n", rows[3])
            or rows[4:6] != [" {\n", " \tstruct fuse_inode *fi = NULL;\n"]
            or rows[-2:] != [" \tif (!susfs_is_current_proc_umounted_app()) {\n", " \t\treturn false;"]
            or not all(line.startswith("+") for line in rows[6:-2])):
        raise ValueError("upstream SUSFS hunk changed; review before applying")
    insertion = "".join(line[1:] for line in rows[6:-2])
    if hashlib.sha256(insertion.encode()).hexdigest() != INSERTION_SHA256:
        raise ValueError("unreviewed SUSFS insertion; check patch compatibility")
    if insertion in source:
        raise ValueError("duplicate patch")
    pos = start + len(prologue) + len(anchor)
    expected = source[:pos] + insertion + source[pos:]
    diff = difflib.unified_diff(source.splitlines(True), expected.splitlines(True),
                                "a/" + TARGET, "b/" + TARGET, n=6)
    return left + SECTION + "".join(diff) + boundary.lstrip("\n") + right, expected


def apply(path, root=Path(".")):
    target = root / TARGET
    patch, expected = adapt(target.read_text(), path.read_text())
    # git apply requires matching context and checks all paths before writing.
    # Stop repository discovery at the vendor tree, as for the GT6 SCX fix.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(root.resolve().parent))
    result = subprocess.run(["git", "apply", "--whitespace=nowarn", "-"], input=patch,
                            cwd=root, env=env, text=True, stderr=subprocess.PIPE)
    if result.returncode:
        raise ValueError(f"git apply failed: {result.stderr.strip()}")
    if result.stderr:
        print(result.stderr, end="", file=sys.stderr)
    if target.read_text() != expected:
        raise ValueError("post-patch SUSFS source mismatch")
    print("GT6 SUSFS control flow verified (UID, seccomp and mapping guards)")


if __name__ == "__main__":
    try:
        apply(Path(sys.argv[1]))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"::error::GT6 SUSFS patch rejected: {exc}")
