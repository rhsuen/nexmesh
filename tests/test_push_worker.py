"""The service worker the hub serves (main.SW_JS) when the browser replaces a push subscription; Node runs it."""
import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_subscription_change(tmp_path, hub_app):
    import main
    worker = tmp_path / "sw.js"
    worker.write_text(main.SW_JS)
    run = subprocess.run(["node", os.path.join(ROOT, "tests", "sw_change.js"), str(worker)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_push_is_quiet_while_the_page_is_in_view(tmp_path, hub_app):
    import main
    worker = tmp_path / "sw.js"
    worker.write_text(main.SW_JS)
    run = subprocess.run(["node", os.path.join(ROOT, "tests", "sw_push.js"), str(worker)],
                         capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
