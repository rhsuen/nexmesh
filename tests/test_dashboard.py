"""The Machines dashboard's verdict (static/js/dashboard.js) runs in the browser; Node runs it here."""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_dashboard_verdict():
    run = subprocess.run(["node", os.path.join(ROOT, "tests", "dashboard_verdict.js")],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
