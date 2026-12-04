import os
import subprocess


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


def make_repo(path):
    git(path, "init", "-q", "-b", "main")
    with open(os.path.join(path, "a.txt"), "w") as f:
        f.write("one\n")
    git(path, "add", "a.txt")
    git(path, "commit", "-q", "-m", "first")


def test_git_flow(machine, workdir):
    make_repo(workdir)
    with open(os.path.join(workdir, "a.txt"), "w") as f:
        f.write("two\n")
    with open(os.path.join(workdir, "b.txt"), "w") as f:
        f.write("new\n")

    status = machine.get("/api/git/status", params={"path": workdir}).json()
    assert status["branch"] == "main"
    changed = {f["path"] for f in status["files"]}
    assert {"a.txt", "b.txt"} <= changed

    diff = machine.get("/api/git/diff", params={"path": workdir, "file": "a.txt"}).json()
    assert "+two" in diff["diff"] and "-one" in diff["diff"]

    res = machine.post("/api/git/commit", json={"path": workdir, "message": "update", "files": ["a.txt"]}).json()
    assert res.get("ok"), res
    assert git(workdir, "log", "-1", "--format=%s").strip() == "update"
    assert "b.txt" in git(workdir, "status", "--porcelain")        # only the chosen file

    res = machine.post("/api/git/switch", json={"path": workdir, "branch": "feature", "create": True}).json()
    assert res.get("ok"), res
    branches = machine.get("/api/git/branches", params={"path": workdir}).json()
    assert "feature" in str(branches) and "main" in str(branches)


def test_git_restore(machine, workdir):
    make_repo(workdir)
    with open(os.path.join(workdir, "a.txt"), "w") as f:
        f.write("changed\n")
    res = machine.post("/api/git/restore", json={"path": workdir, "files": ["a.txt"]}).json()
    assert res.get("ok"), res
    with open(os.path.join(workdir, "a.txt")) as f:
        assert f.read() == "one\n"


def test_git_refuses_paths_outside_repo(machine, workdir):
    make_repo(workdir)
    res = machine.get("/api/git/diff", params={"path": workdir, "file": "../../etc/passwd"}).json()
    assert "root:" not in str(res)


def test_not_a_repo(machine, workdir):
    res = machine.get("/api/git/status", params={"path": workdir})
    assert res.status_code == 200
    assert not res.json().get("files")
