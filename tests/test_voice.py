import os
import shutil
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_which_line_is_read_aloud():
    run = subprocess.run(["node", os.path.join(ROOT, "tests", "voice_line.js")], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr


@pytest.mark.skipif(not shutil.which("node"), reason="Node.js is not installed")
def test_which_code_in_an_answer_is_a_path():
    run = subprocess.run(["node", os.path.join(ROOT, "tests", "chat_path.js")], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
