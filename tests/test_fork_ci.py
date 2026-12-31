"""Offline checks for the fork's workflow triggers and regression coverage."""

import re
import textwrap
import unittest
from pathlib import Path


WORKFLOWS = Path(__file__).resolve().parents[1] / ".github/workflows"


def section(text, key):
    """Read an indented workflow block without requiring PyYAML locally."""
    body = re.split(rf"(?m)^{key}: *$", text, maxsplit=1)[1]
    return textwrap.dedent(re.split(r"(?m)^\S", body, maxsplit=1)[0]).strip()


class ForkCITest(unittest.TestCase):
    def test_no_scheduled_kernel_builds(self):
        self.assertFalse((WORKFLOWS / "nightly-canary.yml").exists())
        for name in ("oneplus-custom.yml", "build-kernel-release.yml"):
            triggers = section((WORKFLOWS / name).read_text(), "on")
            self.assertIn("workflow_dispatch:", triggers)
            self.assertNotIn("schedule:", triggers)

    def test_offline_checks_run_without_path_or_job_filters(self):
        workflow = (WORKFLOWS / "pr-validation.yml").read_text()
        triggers = section(workflow, "on")
        for event in ("pull_request", "push", "workflow_dispatch"):
            self.assertRegex(triggers, rf"(?m)^{event}:")
        self.assertNotRegex(triggers, r"(?m)^ *(?:paths|paths-ignore):")
        job = section(section(workflow, "jobs"), "offline-tests")
        self.assertNotRegex(job, r"(?m)^ *(?:if|needs|continue-on-error):")
        self.assertIn("run: python3 -B -m unittest discover -s tests -v", job)
        self.assertIn("run: bash -n scripts/integrate_optional_driver.sh", job)
        tools = re.search(r"for tool in ([^;]+); do", job)
        self.assertIsNotNone(tools)
        self.assertTrue({"python3", "bash", "git", "cpp", "ar", "patch"} <= set(tools[1].split()))
        self.assertRegex(job, r'command -v "\$tool" \|\| .*exit 1')
