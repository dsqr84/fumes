"""The updater: what it accepts from GitHub, what it accepts in a zip, and the swap with its undo."""
import hashlib
import io
import sys
import urllib.request
import zipfile

import pytest

from fakes import FakeHttp
from fumes import __main__ as entry
from fumes import update as up
from fumes import win

SHA = "a" * 64


def answer(tag="v9.1.0", **kw):
    asset = {"name": f"Fumes-{tag}-windows-x64.zip", "size": 1000, "digest": "sha256:" + SHA,
             "browser_download_url": "https://evil.example/x.zip"}
    asset.update(kw.pop("asset", {}))
    return dict({"tag_name": tag, "draft": False, "prerelease": False, "assets": [{"name": "other"}, asset]}, **kw)


def check(body, status=200, current="0.1.1"):
    return up.check(FakeHttp({up.API: (status, body)}), current)


# ---- check -----------------------------------------------------------------
def test_a_newer_release_is_offered_from_an_address_built_here():
    r = check(answer())
    assert (r.version, r.size, r.sha256) == ("9.1.0", 1000, SHA)
    assert r.url == "https://github.com/dsqr84/fumes/releases/download/v9.1.0/Fumes-v9.1.0-windows-x64.zip"


@pytest.mark.parametrize("tag, newer", [("v0.1.1", False), ("v0.1.0", False), ("v0.1.2", True), ("v0.1.10", True),
                                        ("v0.0.99", False)])
def test_only_a_higher_version_is_offered(tag, newer):
    assert (check(answer(tag)) is not None) == newer


@pytest.mark.parametrize("body", [answer("latest"), answer("v1.2"), answer("v9.1.0/../x"), answer(draft=True),
                                  answer(prerelease=True), answer(tag_name=None), answer(assets=None), answer(assets=[]),
                                  answer(asset={"digest": None}), answer(asset={"digest": "sha256:zz"}),
                                  answer(asset={"size": up.MAX_ZIP + 1}), answer(asset={"size": True})])
def test_an_odd_release_is_refused(body):
    with pytest.raises(up.UpdateError):
        check(body)


def test_refusals_say_why():
    with pytest.raises(up.UpdateError, match="limiting"):
        check({}, 403)
    with pytest.raises(up.UpdateError, match="HTTP 500"):
        check("x", 500)


# ---- download --------------------------------------------------------------
def release(data, **kw):
    return up.Release(**dict(dict(version="9.1.0", url="u", size=len(data), sha256=hashlib.sha256(data).hexdigest()), **kw))


def test_download_checks_size_and_hash(tmp_path):
    data, seen = b"x" * 600_000, []
    up.download(release(data), tmp_path / "z", seen.append, opener=lambda u: io.BytesIO(data))
    assert (tmp_path / "z").read_bytes() == data and seen[-1] == 100
    for bad in (release(data, sha256=SHA), release(data, size=10), release(data, size=len(data) + 1)):
        with pytest.raises(up.UpdateError):
            up.download(bad, tmp_path / "z", opener=lambda u: io.BytesIO(data))
    with pytest.raises(up.Cancelled):
        up.download(release(data), tmp_path / "z", cancelled=lambda: True, opener=lambda u: io.BytesIO(data))


@pytest.mark.parametrize("url, ok", [
    ("https://github.com/a", True), ("https://release-assets.githubusercontent.com/a", True),
    ("http://github.com/a", False), ("https://github.com.evil.example/a", False),
    ("https://evil.example/github.com", False), ("https://github.com:8443/a", False),
    ("https://github.com@evil.example/a", False), ("file:///etc/passwd", False)])
def test_only_github_hosts_over_https(url, ok):
    assert up.allowed(url) is ok
    redirect = lambda: up._GitHubRedirect().redirect_request(  # noqa: E731
        urllib.request.Request("https://github.com/x"), None, 302, "", {}, url)
    if ok:
        assert redirect().full_url == url
    else:
        with pytest.raises(up.UpdateError):
            redirect()
        with pytest.raises(up.UpdateError):
            up._open(url)


# ---- unpack ----------------------------------------------------------------
GOOD = {"Fumes/Fumes.exe": b"new gui", "Fumes/fumes-cli.exe": b"new cli", "Fumes/_internal/": b"",
        "Fumes/_internal/a/b.pyd": b"new lib"}


def make_zip(files, symlink=None):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, data in files.items():
            i = zipfile.ZipInfo("x")
            i.filename = i.orig_filename = name
            if name == symlink:
                i.external_attr = 0o120777 << 16
            z.writestr(i, data)
    return buf.getvalue()


def test_unpack_a_release(tmp_path):
    (tmp_path / "z").write_bytes(make_zip(GOOD))
    up.unpack(tmp_path / "z", tmp_path / "out")
    assert (tmp_path / "out/Fumes/_internal/a/b.pyd").read_bytes() == b"new lib"


@pytest.mark.parametrize("name", ["../evil", "Fumes/../../evil", "/abs", "C:/evil", "Fumes\\..\\..\\evil", "Other/x",
                                  "Fumes/extra.exe", "stray", "Fumes/_internal/x:stream", "Fumes/_internal/.. /x",
                                  "Fumes/_internal/x."])
def test_unpack_refuses_unexpected_names_before_writing(tmp_path, name):
    (tmp_path / "z").write_bytes(make_zip({**GOOD, name: b"evil"}))
    with pytest.raises(up.UpdateError):
        up.unpack(tmp_path / "z", tmp_path / "out")
    assert not (tmp_path / "out").exists() and [p.name for p in tmp_path.iterdir()] == ["z"]


def test_unpack_refuses_links_incomplete_and_broken(tmp_path, monkeypatch):
    z = tmp_path / "z"
    for data in (make_zip({**GOOD, "Fumes/_internal/l": b"/etc"}, symlink="Fumes/_internal/l"),
                 make_zip({"Fumes/Fumes.exe": b"x"}), b"not a zip"):
        z.write_bytes(data)
        with pytest.raises(up.UpdateError):
            up.unpack(z, tmp_path / "out")
    z.write_bytes(make_zip(GOOD))
    monkeypatch.setattr(up, "MAX_UNPACKED", 3)
    with pytest.raises(up.UpdateError, match="too large"):
        up.unpack(z, tmp_path / "out2")


# ---- install ---------------------------------------------------------------
def fill(folder, word):
    (folder / "_internal").mkdir(parents=True)
    (folder / "_internal" / "lib").write_text(word)
    (folder / "Fumes.exe").write_text(word)
    (folder / "fumes-cli.exe").write_text(word)


def words(folder):
    return [(folder / n).read_text() for n in ("_internal/lib", "Fumes.exe", "fumes-cli.exe")]


@pytest.fixture
def install(tmp_path):
    target = tmp_path / "my fumes"
    fill(target, "old")
    (target / "mine.txt").write_text("keep")
    return target


def test_prepare_then_finish_replaces_only_fumes(install):
    data, started, quits = make_zip(GOOD), [], []
    exe = up.prepare(release(data), install, opener=lambda u: io.BytesIO(data))
    assert exe == install / ".update/Fumes/Fumes.exe" and words(install) == ["old"] * 3
    assert not (install / ".update/fumes.zip").exists()
    (exe.parent / "_internal/lib").write_text("new")
    assert up.finish(["--config", "c"], exe, lambda: quits.append(words(install)), started.append) == 0
    assert quits == [["old"] * 3]                     # nothing moved before the running copy was asked to quit
    assert words(install) == ["new", "new gui", "new cli"] and (install / "mine.txt").read_text() == "keep"
    assert started == [[str(install / "Fumes.exe"), "--updated", "--config", "c"]]
    up.remove(install / ".update")
    assert sorted(p.name for p in install.iterdir()) == ["Fumes.exe", "_internal", "fumes-cli.exe", "mine.txt"]


def test_a_failed_download_leaves_nothing(install):
    with pytest.raises(up.UpdateError):
        up.prepare(release(b"abc", sha256=SHA), install, opener=lambda u: io.BytesIO(b"abc"))
    assert not (install / ".update").exists() and words(install) == ["old"] * 3


@pytest.mark.parametrize("stuck", range(6))
def test_a_swap_that_fails_at_any_step_is_undone_and_the_old_copy_starts(install, monkeypatch, stuck):
    new = install / ".update" / "Fumes"
    fill(new, "new")
    real, n, started = up.os.rename, [0], []

    def rename(a, b):
        n[0] += 1
        if n[0] == stuck + 1:
            raise PermissionError("in use")
        real(a, b)
    monkeypatch.setattr(up.os, "rename", rename)
    assert up.finish([], new / "Fumes.exe", lambda: None, started.append, patience=0) == 1
    assert words(install) == ["old"] * 3
    assert started == [[str(install / "Fumes.exe"), "--update-failed"]]


def test_the_swap_waits_for_a_copy_that_is_still_closing(install, monkeypatch):
    new = install / ".update" / "Fumes"
    fill(new, "new")
    real, n = up.os.rename, [0]

    def rename(a, b):
        n[0] += 1
        if n[0] < 3:
            raise PermissionError("in use")
        real(a, b)
    monkeypatch.setattr(up.os, "rename", rename)
    assert up.finish([], new / "Fumes.exe", lambda: None, lambda a: None) == 0 and words(install) == ["new"] * 3


def test_finish_does_nothing_outside_an_update_folder(install, tmp_path):
    assert up.finish([], install / "Fumes.exe", lambda: pytest.fail("quit"), lambda a: pytest.fail("start")) == 2
    fill(tmp_path / ".update" / "Fumes", "new")        # no Fumes installed above it
    assert up.finish([], tmp_path / ".update/Fumes/Fumes.exe", lambda: pytest.fail("quit"), None) == 2


def test_only_the_release_build_can_replace_itself(install, monkeypatch):
    assert up.install_dir() is None
    monkeypatch.setattr(win, "ON_WINDOWS", True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(install / "Fumes.exe"))
    assert up.install_dir() == install


def test_the_flags(monkeypatch):
    seen = []
    monkeypatch.setattr(up, "finish", lambda args: seen.append(args) or 7)
    assert entry.main(["--finish-update", "--config", "x"]) == 7 and seen == [["--config", "x"]]


def test_the_status_line_does_not_load_the_updater():
    import subprocess
    code = ("import sys; from fumes.__main__ import main; main(['key','list']);"
            "assert 'fumes.update' not in sys.modules and 'PyQt6' not in sys.modules")
    assert subprocess.run([sys.executable, "-c", code], stdout=subprocess.DEVNULL).returncode == 0


# ---- the window ------------------------------------------------------------
def wait(qapp, w, *states):
    import time
    end = time.time() + 10
    while w.state not in states and time.time() < end:
        qapp.processEvents()
        time.sleep(0.005)
    assert w.state in states, w.state


def window(**kw):
    from fumes.updatewin import UpdateWindow
    return UpdateWindow(**dict(dict(target="T", checker=lambda http: up.Release("9.1.0", "u", 43_000_000, SHA)), **kw))


def test_window_checks_offers_installs_and_hands_over(qapp, monkeypatch):
    started = []
    monkeypatch.setattr(sys, "argv", ["Fumes.exe", "--config", "c"])
    w = window(preparer=lambda r, t, progress, cancelled: progress(50) or (r.version, t),
               starter=lambda *a: started.append(a) or True)
    w.check()
    wait(qapp, w, "available")
    assert "9.1.0" in w.title.text() and "43 MB" in w.text.text() and started == []      # nothing without a yes
    w.go.click()
    wait(qapp, w, "restarting")
    assert started == [(("9.1.0", "T"), "--finish-update", ["--config", "c"])]
    w.show()
    w.close()
    assert w.isVisible()                             # not closable halfway
    w._still_here()                                  # the new copy never asked this one to quit
    assert w.state == "failed" and "still have version" in w.text.text()
    w.close()


def test_window_up_to_date_errors_and_source_copies(qapp):
    w = window(checker=lambda http: None)
    w.check()
    wait(qapp, w, "current")
    assert w.go.isHidden()

    def boom(http):
        raise up.UpdateError("Could not reach GitHub.")
    w = window(checker=boom)
    w.check()
    wait(qapp, w, "failed")
    assert "Could not reach GitHub." in w.text.text() and w.go.text() == "Try again"
    from fumes.updatewin import UpdateWindow
    w = UpdateWindow(checker=lambda http: up.Release("9.1.0", "u", 1, SHA))      # target: not a release build
    w.check()
    wait(qapp, w, "available")
    assert w.go.isHidden() and "git pull" in w.text.text()


def test_closing_the_window_cancels_the_download(qapp):
    import threading
    release_it, started = threading.Event(), []

    def slow(r, t, progress, cancelled):
        release_it.wait(10)
        assert cancelled()
        raise up.Cancelled
    w = window(preparer=slow, starter=lambda *a: started.append(a))
    w.check()
    wait(qapp, w, "available")
    w.show()
    w.go.click()
    assert w.state == "downloading"
    w.dismiss.click()                                # "Cancel"
    assert not w.isVisible()
    release_it.set()
    w.worker.wait(5000)
    qapp.processEvents()
    assert w.state == "cancelled" and started == []


@pytest.mark.parametrize("how", ["button", "x", "esc"])
def test_every_way_of_closing_the_window_works(qapp, how):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest
    w = window(checker=lambda http: None)
    for _ in range(2):                               # the one window is shown again the next time
        w.check()
        wait(qapp, w, "current")
        w.show()
        {"button": w.dismiss.click, "x": w.windowHandle().close,
         "esc": lambda: QTest.keyClick(w, Qt.Key.Key_Escape)}[how]()
        qapp.processEvents()
        assert not w.isVisible()
