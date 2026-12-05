import os


def write(path, text="hello"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(text)


def test_list_folder(machine, workdir):
    write(os.path.join(workdir, "b.txt"))
    write(os.path.join(workdir, ".hidden"))
    os.mkdir(os.path.join(workdir, "a-dir"))
    data = machine.get("/api/files", params={"path": workdir}).json()
    assert data["path"] == workdir
    names = [e["name"] for e in data["entries"]]
    assert names == ["a-dir", ".hidden", "b.txt"]          # folders first, then files by name
    by_name = {e["name"]: e for e in data["entries"]}
    assert by_name["a-dir"]["type"] == "dir" and by_name["a-dir"]["size"] is None
    assert by_name["b.txt"]["size"] == 5
    assert by_name[".hidden"]["hidden"] is True


def test_list_outside_home_shows_home(machine, home):
    data = machine.get("/api/files", params={"path": "/etc"}).json()
    assert data["path"] == home and data["outside"] is True


def test_a_path_from_a_chat_says_what_it_is(machine, workdir, home):
    write(os.path.join(workdir, "notes.md"))
    data = machine.get("/api/files", params={"path": os.path.join(workdir, "notes.md")}).json()
    assert data == {"path": os.path.join(workdir, "notes.md"), "file": True, "entries": []}
    gone = machine.get("/api/files", params={"path": os.path.join(workdir, "gone")}).json()
    assert gone["missing"] is True and gone["entries"] == []
    assert machine.get("/api/files", params={"path": "~"}).json()["path"] == home
    assert "outside" not in machine.get("/api/files", params={"path": workdir}).json()


def test_mkdir(machine, workdir):
    res = machine.post("/api/mkdir", json={"path": workdir, "name": "new"}).json()
    assert res["ok"] and os.path.isdir(os.path.join(workdir, "new"))
    assert machine.post("/api/mkdir", json={"path": workdir, "name": "  "}).json()["ok"] is False


def test_mkdir_outside_home_refused(machine):
    assert machine.post("/api/mkdir", json={"path": "/tmp", "name": "x"}).status_code == 403


def test_raw_serves_markup_as_plain_text(machine, workdir):
    path = os.path.join(workdir, "page.html")
    write(path, "<script>alert(1)</script>")
    res = machine.get("/api/file/raw", params={"path": path})
    assert res.status_code == 200
    assert res.headers["content-type"].startswith("text/plain")
    assert res.headers["x-content-type-options"] == "nosniff"
    assert "sandbox" in res.headers["content-security-policy"]
    assert res.headers["content-disposition"].startswith("inline")
    dl = machine.get("/api/file/raw", params={"path": path, "download": "true"})
    assert dl.headers["content-disposition"].startswith("attachment")


def test_raw_outside_home_not_found(machine):
    assert machine.get("/api/file/raw", params={"path": "/etc/hostname"}).status_code == 404


def test_stat(machine, workdir):
    path = os.path.join(workdir, "s.txt")
    write(path, "12345678")
    info = machine.get("/api/file/stat", params={"path": path}).json()
    assert info["size"] == 8
    assert machine.get("/api/file/stat", params={"path": workdir + "/missing"}).status_code == 404


def test_rename_move_delete(machine, workdir):
    path = os.path.join(workdir, "old.txt")
    write(path)
    assert machine.post("/api/file/rename", json={"path": path, "name": "new.txt"}).json()["ok"]
    renamed = os.path.join(workdir, "new.txt")
    assert os.path.exists(renamed) and not os.path.exists(path)

    dest = os.path.join(workdir, "sub")
    os.mkdir(dest)
    assert machine.post("/api/file/move", json={"path": renamed, "dst_dir": dest}).json()["ok"]
    moved = os.path.join(dest, "new.txt")
    assert os.path.exists(moved)

    assert machine.post("/api/file/delete", json={"path": moved}).json()["ok"]
    assert not os.path.exists(moved)


def test_rename_refuses_slash(machine, workdir):
    path = os.path.join(workdir, "a.txt")
    write(path)
    machine.post("/api/file/rename", json={"path": path, "name": "../../escape.txt"})
    assert not os.path.exists(os.path.join(os.path.dirname(os.path.dirname(workdir)), "escape.txt"))


def test_delete_outside_home_refused(machine, tmp_path):
    outside = tmp_path / "keep.txt"
    outside.write_text("x")
    res = machine.post("/api/file/delete", json={"path": str(outside)}).json()
    assert not res["ok"] and outside.exists()


def test_upload(machine, workdir):
    res = machine.put("/api/file/upload", params={"dir": workdir, "name": "up.bin"}, content=b"\x00\x01data")
    assert res.status_code == 200, res.text
    with open(os.path.join(workdir, "up.bin"), "rb") as f:
        assert f.read() == b"\x00\x01data"


def test_search(machine, workdir):
    write(os.path.join(workdir, "deep", "needle_file.py"))
    write(os.path.join(workdir, "node_modules", "needle_skip.py"))
    files = machine.get("/api/files/search", params={"root": workdir, "q": "needle"}).json()["files"]
    joined = " ".join(str(f) for f in files)
    assert "needle_file.py" in joined and "needle_skip.py" not in joined


def test_file_content(machine, workdir):
    path = os.path.join(workdir, "note.md")
    write(path, "# title")
    assert machine.get("/api/file/content", params={"path": path}).json()["content"] == "# title"


def test_dirs_lookup(machine, workdir):
    os.mkdir(os.path.join(workdir, "projectzeta"))
    res = machine.get("/api/dirs", params={"q": os.path.join(workdir, "projectz")})
    assert res.status_code == 200
    assert [d["name"] for d in res.json()["dirs"]] == ["projectzeta"]


def test_capabilities(machine):
    res = machine.get("/api/file/capabilities")
    assert res.status_code == 200 and isinstance(res.json(), dict)
