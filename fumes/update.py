"""Check GitHub for a newer release, download it, and swap it in. No Qt here (updatewin.py is the window).

Only when the user chooses "Check for updates...": nothing runs in the background. Only the release build
(Fumes.exe) can replace itself; from source it says so.

A running program cannot replace its own files on Windows, so the new copy does it:
  1. the running Fumes downloads the zip, checks its size and SHA-256 against what GitHub's API says, and
     unpacks it to <install>/.update/Fumes;
  2. it starts .update/Fumes/Fumes.exe --finish-update and keeps running;
  3. that copy duplicates itself to .update/ready, asks the running one to quit, moves the three old entries
     to .update/old and the new ones in (renames on one disk), and starts the installed Fumes.exe --updated.
     On any failure the old entries go back and the old Fumes starts with --update-failed;
  4. the started copy removes .update.

Only ENTRIES are ever touched in the install folder: the user may keep other files there. No key is read or
sent by any of this.
"""

import hashlib
import os
import re
import shutil
import stat
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from . import FAILED, FINISH, UPDATED, __version__, win  # noqa: F401 (FINISH: for updatewin)
from .collect.http import USER_AGENT, Http, ProviderError

REPO = "dsqr84/fumes"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
RELEASES = f"https://github.com/{REPO}/releases"
# GitHub answers a download with a redirect to its file host. Nowhere else is followed.
HOSTS = ("github.com", "release-assets.githubusercontent.com", "objects.githubusercontent.com")
MAX_ZIP = 300 * 1024 * 1024
MAX_UNPACKED = 1024 * 1024 * 1024
MAX_FILES = 10_000
DEADLINE = 30 * 60
ROOT = "Fumes"                                    # the one folder in the zip
ENTRIES = ("_internal", win.CLI_EXE, win.GUI_EXE)  # _internal first: it cannot move while any copy runs
FOLDER = ".update"
VERSION_RE = re.compile(r"v(\d{1,5})\.(\d{1,5})\.(\d{1,5})")


class UpdateError(Exception):
    """Shown to the user as it is."""


class Cancelled(Exception):
    pass


@dataclass(frozen=True)
class Release:
    version: str      # "0.2.0"
    url: str          # the zip
    size: int
    sha256: str

    @property
    def page(self):
        return f"{RELEASES}/tag/v{self.version}"


def parse_version(tag):
    m = VERSION_RE.fullmatch(tag) if isinstance(tag, str) else None
    return tuple(int(x) for x in m.groups()) if m else None


# ------------------------------------------------------------------- check --
def check(http=None, current=__version__):
    """The newest published release if it is newer than `current`, else None. Raises UpdateError."""
    try:
        status, body = (http or Http()).get(API, {})
    except ProviderError as e:
        raise UpdateError(f"Could not reach GitHub ({e}).") from None
    if status in (403, 429):
        raise UpdateError("GitHub is limiting requests from this network. Try again in an hour.")
    if status != 200 or not isinstance(body, dict):
        raise UpdateError(f"GitHub did not answer the update check (HTTP {status}).")
    new = parse_version(body.get("tag_name"))
    if new is None or body.get("draft") or body.get("prerelease"):
        raise UpdateError("The latest release on GitHub has no version Fumes can read.")
    if new <= parse_version("v" + current):
        return None
    version = ".".join(map(str, new))
    name = f"Fumes-v{version}-windows-x64.zip"
    assets = body.get("assets")
    for a in assets if isinstance(assets, list) else ():
        if not isinstance(a, dict) or a.get("name") != name:
            continue
        size, digest = a.get("size"), a.get("digest")
        if type(size) is int and 0 < size <= MAX_ZIP and isinstance(digest, str) \
                and re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            # The address is built here, never taken from the answer.
            return Release(version, f"{RELEASES}/download/v{version}/{name}", size, digest[7:])
    raise UpdateError(f"Version {version} is out, but its download is missing or has no checksum.")


# ---------------------------------------------------------------- download --
def allowed(url):
    parts = urllib.parse.urlsplit(url)
    return parts.scheme == "https" and parts.hostname in HOSTS and parts.port in (None, 443)


class _GitHubRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not allowed(newurl):
            raise UpdateError("The download was redirected away from GitHub, so it was stopped.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url):
    if not allowed(url):
        raise UpdateError("Refused a download address that is not GitHub's.")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.build_opener(_GitHubRedirect()).open(req, timeout=30)


def download(release, dest, progress=None, cancelled=None, opener=_open):
    """Stream the zip to dest, checking its size and SHA-256. Raises UpdateError or Cancelled."""
    digest, n, shown, end = hashlib.sha256(), 0, -1, time.monotonic() + DEADLINE
    try:
        with opener(release.url) as r, open(dest, "wb") as f:
            while chunk := r.read(256 * 1024):
                if cancelled and cancelled():
                    raise Cancelled
                n += len(chunk)
                if n > release.size:
                    raise UpdateError("The download is larger than GitHub said, so it was discarded.")
                if time.monotonic() > end:
                    raise UpdateError("The download took too long.")
                digest.update(chunk)
                f.write(chunk)
                percent = n * 100 // release.size
                if progress and percent != shown:
                    progress(percent)
                    shown = percent
    except (UpdateError, Cancelled):
        raise
    except Exception as e:  # noqa: BLE001 (URLError, timeout, a full disk)
        raise UpdateError(f"The download failed ({type(e).__name__}).") from None
    if n != release.size or digest.hexdigest() != release.sha256:
        raise UpdateError("The download does not match its checksum, so it was discarded.")


def _expected(info):
    """Is this zip entry one a Fumes release holds: Fumes/<one of ENTRIES>/..., with a plain, safe name?"""
    name = info.orig_filename      # what the zip really says, before zipfile tidies it for this system
    parts = PurePosixPath(name).parts
    if any(c in name for c in '\\:\0') or stat.S_ISLNK(info.external_attr >> 16):
        return False
    if any(p == ".." or p != p.rstrip(". ") for p in parts):
        return False
    if parts[:1] != (ROOT,):       # an absolute path starts with "/" here
        return False
    return parts[1] in ENTRIES if len(parts) > 1 else info.is_dir()


def unpack(zip_path, dest):
    """Unpack the release zip into dest (dest/Fumes/...). Every name is checked before anything is written."""
    try:
        with zipfile.ZipFile(zip_path) as z:
            infos = z.infolist()
            if len(infos) > MAX_FILES or sum(i.file_size for i in infos) > MAX_UNPACKED:
                raise UpdateError("The update is too large to be a Fumes release.")
            if not all(map(_expected, infos)):
                raise UpdateError("The update has an unexpected file in it, so it was discarded.")
            for i in infos:
                z.extract(i, dest)
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
        raise UpdateError(f"The update could not be unpacked ({type(e).__name__}).") from None
    if not complete(Path(dest) / ROOT):
        raise UpdateError("The update is incomplete, so it was discarded.")


def complete(folder):
    return ((folder / ENTRIES[0]).is_dir() and (folder / ENTRIES[1]).is_file() and (folder / ENTRIES[2]).is_file())


# ----------------------------------------------------------------- install --
def install_dir(exe=None):
    """The folder Fumes.exe runs from, or None when this copy cannot replace itself (run from source)."""
    if exe is None and not (win.frozen() and win.ON_WINDOWS):
        return None
    folder = Path(os.path.abspath(exe or sys.executable)).parent
    return folder if complete(folder) else None


def prepare(release, target, progress=None, cancelled=None, opener=_open):
    """Download, check and unpack `release` under target/.update. Returns the new Fumes.exe."""
    work = target / FOLDER
    try:
        remove(work)
        work.mkdir()
    except OSError:
        raise UpdateError(f"Fumes cannot write to its own folder ({target}). Download the update by hand.") from None
    try:
        zip_path = work / "fumes.zip"
        download(release, zip_path, progress, cancelled, opener)
        unpack(zip_path, work)
        zip_path.unlink()
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        raise
    return work / ROOT / win.GUI_EXE


def launch(exe, flag, args=(), popen=None):
    """Start exe, detached. PyInstaller is told it is a new program, not a child of this one."""
    return win.relaunch([str(exe), flag, *args], popen=popen,
                        env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))


def remove(folder, tries=1, wait=1.0):
    """Delete target/.update. Retried, because the copy that ran from it may still be closing."""
    for n in range(tries):
        try:
            shutil.rmtree(folder)
            return
        except FileNotFoundError:
            return
        except OSError:
            if n == tries - 1:
                raise
            time.sleep(wait)


def clean_up():
    """Clear what the update that started this copy left behind. Slow: not for the UI thread."""
    target = install_dir()
    if target is not None:
        try:
            remove(target / FOLDER, tries=30)
        except OSError:
            pass                     # the next update clears it


def _move(src, dst, end, sleep):
    while True:
        try:
            os.rename(src, dst)
            return
        except OSError:              # a program still closing, or a virus scanner reading it
            if time.monotonic() >= end:
                raise
            sleep(0.25)


def swap(target, ready, old, patience=20, sleep=time.sleep):
    """Put ready's entries in target, keeping target's in old. All of them or none: on failure every move is
    undone and the error is raised."""
    end, done = time.monotonic() + patience, []
    try:
        for name in ENTRIES:
            _move(target / name, old / name, end, sleep)
            done.append((old / name, target / name))
            _move(ready / name, target / name, end, sleep)
            done.append((target / name, ready / name))
    except OSError:
        undo_by = time.monotonic() + patience
        for now, before in reversed(done):
            try:
                _move(now, before, undo_by, sleep)
            except OSError:
                pass                 # put back all that can be; `complete` then keeps .update/old from being cleared
        raise


def finish(args=(), exe=None, quit_running=None, popen=None, patience=20):
    """--finish-update, in the new copy at <install>/.update/Fumes: step 3 above. Returns an exit code. The
    install folder comes from where this copy runs, never from an argument."""
    here = Path(os.path.abspath(exe or sys.executable)).parent
    work, target = here.parent, here.parent.parent
    if here.name != ROOT or work.name != FOLDER or not complete(here) or not complete(target):
        return 2
    if quit_running is None:
        from . import single

        def quit_running():
            single.ask_running_to_quit(single.server_name(), 10_000)
    try:
        ready, old = work / "ready", work / "old"
        for d in (ready, old):
            remove(d)
            d.mkdir()
        shutil.copytree(here / ENTRIES[0], ready / ENTRIES[0])
        for name in ENTRIES[1:]:
            shutil.copy2(here / name, ready / name)
        quit_running()
        swap(target, ready, old, patience)
        flag = UPDATED
    except Exception:  # noqa: BLE001 (whatever happened, start the Fumes that is there)
        flag = FAILED
    started = launch(target / win.GUI_EXE, flag, args, popen)
    return 0 if started and flag == UPDATED else 1
