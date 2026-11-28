"""
smanager core: everything that is not GUI.

Package discovery, version detection, AUR queries, git review/merge,
build running (in a pseudo-terminal), publish and system update.

Compatibility rule: the existing scripts are never modified. This module
reads and writes .previous-version / .current-version in exactly the format
2-detect-version.sh uses, so the manual workflow and the GUI stay in sync.
"""

from __future__ import annotations

import codecs
import fcntl
import json
import os
import re
import select
import shutil
import signal
import struct
import subprocess
import tempfile
import termios
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# --- Paths -----------------------------------------------------------------

HOME = Path.home()
PKG_DIR = HOME / "smdlinux/pkgbuild/3party"
REPO_DIR = HOME / "smdlinux/smdlinux-repo/smdlinux_repo_3party/x86_64"
BUILD_SCRIPT = PKG_DIR / "build-3p.sh"
PUBLISH_SCRIPT = REPO_DIR / "updaterepo_new.sh"
ARCHIVE_DIR = HOME / "smdlinux/archives/packages"   # build-3p.sh's destination7
# build-3p.sh builds in this folder. If you change it there, change it here too:
# finish_missed_packages() looks here for packages the script's glob missed.
TEMPBUILD = Path("/tmp/tempbuild")

APP_DIR = Path(__file__).resolve().parent       # may be read-only (/usr/share/smanager)
# Per-user writable data: $XDG_STATE_HOME/smanager (default ~/.local/state/smanager)
STATE_DIR = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local/state") / "smanager"
STATE_FILE = STATE_DIR / "state.json"
LOG_DIR = STATE_DIR / "logs"
# Where earlier versions kept state.json (next to the code, usually a clone in ~/smdlinux)
_OLD_STATE_FILES = (APP_DIR / "state.json", HOME / "smdlinux/smanager/state.json")

AUR_RPC = "https://aur.archlinux.org/rpc/v5/info"
AUR_GIT = "https://aur.archlinux.org/{}.git"
USER_AGENT = "smanager/0.1"

VCS_SUFFIXES = ("-git", "-svn", "-hg", "-bzr", "-darcs", "-fossil")
VCS_REBUILD_DAYS = 30

# Status values (also used as display text)
ST_UNKNOWN = "Not checked"
ST_OUTDATED = "Out of date"
ST_NOT_BUILT = "Not built"
ST_VCS_DUE = "-git due"
ST_OK = "Up to date"
ST_LOCAL_NEWER = "Local newer"
ST_NOT_IN_AUR = "Not in AUR"

NEEDS_UPDATE = {ST_OUTDATED, ST_NOT_BUILT, ST_VCS_DUE}

# Patterns that deserve a closer look when they appear in added lines.
RISKY_PATTERNS = [
    (re.compile(r"(curl|wget)[^|\n]*\|\s*(ba|z|da)?sh\b"), "download piped to shell"),
    (re.compile(r"base64\s+(-d|--decode)"), "base64 decode"),
    (re.compile(r"\beval\b"), "eval"),
    (re.compile(r"sums=\([^)]*'SKIP'"), "checksum set to SKIP"),
    (re.compile(r"^\s*source(_\w+)?=", re.M), "source URL changed"),
    (re.compile(r"^\s*install=", re.M), "install script changed"),
    (re.compile(r"\b(nc|ncat|socat)\s"), "netcat/socat"),
    (re.compile(r"python[23]?\s+-c"), "inline python"),
    (re.compile(r"/etc/(sudoers|passwd|shadow)|\.ssh/"), "sensitive path"),
    (re.compile(r"chmod\s+[0-7]*[4-7][0-7]{3}|chmod\s+[ug]?\+s"), "setuid/setgid"),
    (re.compile(r"systemctl\s+(enable|start)"), "enables a service"),
    (re.compile(r"\b(crontab|/etc/cron)"), "cron"),
]


# --- Small helpers ---------------------------------------------------------

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_iso(s: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def is_vcs(name: str) -> bool:
    return name.endswith(VCS_SUFFIXES)


def vercmp(a: str, b: str) -> int:
    """pacman's vercmp: <0 if a<b, 0 if equal, >0 if a>b."""
    try:
        out = subprocess.run(["vercmp", a, b], capture_output=True, text=True, check=True)
        return int(out.stdout.strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        return (a > b) - (a < b)


def fmt_version(pkgver: str, pkgrel: str, epoch: str = "") -> str:
    v = f"{pkgver}-{pkgrel}" if pkgrel else pkgver
    return f"{epoch}:{v}" if epoch else v


# --- Compatibility with 2-detect-version.sh ---------------------------------

def extract_value(file: Path, key: str) -> str:
    """Exact equivalent of: grep -m1 "^${key}" file | cut -d= -f2"""
    try:
        with open(file, errors="replace") as f:
            for line in f:
                line = line.rstrip("\n")
                if line.startswith(key):
                    parts = line.split("=")
                    return parts[1] if len(parts) > 1 else line
    except OSError:
        pass
    return ""


def raw_versions(file: Path) -> tuple[str, str, str]:
    return (extract_value(file, "pkgver"), extract_value(file, "pkgrel"),
            extract_value(file, "epoch"))


def save_version_file(file: Path, pkgver: str, pkgrel: str, epoch: str) -> None:
    file.write_text(f"pkgver={pkgver}\npkgrel={pkgrel}\nepoch={epoch}\n")


def mark_built(pkg_path: Path) -> None:
    """What 2-detect-version.sh does after a successful build."""
    pv, pr, ep = raw_versions(pkg_path / "PKGBUILD")
    save_version_file(pkg_path / ".current-version", pv, pr, ep)
    shutil.copyfile(pkg_path / ".current-version", pkg_path / ".previous-version")


# --- .SRCINFO ---------------------------------------------------------------

def read_srcinfo(pkg_path: Path) -> dict:
    """Return {'pkgver','pkgrel','epoch','pkgnames'} from .SRCINFO (pkgbase section)."""
    info = {"pkgver": "", "pkgrel": "", "epoch": "", "pkgnames": []}
    f = pkg_path / ".SRCINFO"
    if not f.exists():
        return _fallback_pkgbuild(pkg_path, info)
    section = None
    for line in f.read_text(errors="replace").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        key, val = key.strip(), val.strip()
        if not line[0].isspace():
            section = key
            if key == "pkgname":
                info["pkgnames"].append(val)
            continue
        if section == "pkgbase" and key in ("pkgver", "pkgrel", "epoch"):
            info[key] = val
    if not info["pkgnames"]:
        info["pkgnames"] = [pkg_path.name]
    return info


def _fallback_pkgbuild(pkg_path: Path, info: dict) -> dict:
    """Best effort when no .SRCINFO exists: plain assignments only."""
    try:
        text = (pkg_path / "PKGBUILD").read_text(errors="replace")
    except OSError:
        return info
    for key in ("pkgver", "pkgrel", "epoch"):
        m = re.search(rf"^{key}=(['\"]?)([^'\"\n]*)\1\s*$", text, re.M)
        if m and "$" not in m.group(2):
            info[key] = m.group(2).strip()
    m = re.search(r"^pkgname=(['\"]?)([^'\"\n()]+)\1\s*$", text, re.M)
    info["pkgnames"] = [m.group(2).strip()] if m else [pkg_path.name]
    return info


# --- State (last build dates) ----------------------------------------------

class State:
    def __init__(self, path: Path = STATE_FILE):
        self.path = path
        self.lock = threading.Lock()
        if path == STATE_FILE:
            STATE_DIR.mkdir(parents=True, exist_ok=True)
            old = next((f for f in _OLD_STATE_FILES if f.is_file()), None)
            if not path.exists() and old:
                shutil.copy2(old, path)                 # one-time move of build dates
        try:
            self.data = json.loads(path.read_text())
        except (OSError, ValueError):
            self.data = {}
        self.data.setdefault("packages", {})

    def last_built(self, name: str) -> Optional[datetime]:
        return parse_iso(self.data["packages"].get(name, {}).get("last_built"))

    def set_built(self, name: str) -> None:
        with self.lock:
            self.data["packages"].setdefault(name, {})["last_built"] = now_iso()
            self._save()

    def _save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, sort_keys=True))
        tmp.replace(self.path)


# --- Packages ---------------------------------------------------------------

@dataclass
class Package:
    name: str                       # folder name == AUR pkgbase
    path: Path
    local_ver: str = ""             # version in the local clone (.SRCINFO)
    built: bool = False             # .previous-version matches the clone
    built_ver: str = ""             # what's in the repo, as far as we know
    last_built: Optional[datetime] = None
    pkgnames: list = field(default_factory=list)
    aur_ver: str = ""
    aur_info: Optional[dict] = None
    status: str = ST_UNKNOWN
    note: str = ""

    @property
    def vcs(self) -> bool:
        return is_vcs(self.name)


def load_package(path: Path, state: State) -> Package:
    src = read_srcinfo(path)
    p = Package(name=path.name, path=path, pkgnames=src["pkgnames"])
    p.local_ver = fmt_version(src["pkgver"], src["pkgrel"], src["epoch"]) if src["pkgver"] else "?"

    prev_file = path / ".previous-version"
    if prev_file.exists():
        prev = raw_versions(prev_file)
        cur = raw_versions(path / "PKGBUILD")
        p.built = prev == cur
        if p.built:
            p.built_ver = p.local_ver
        else:
            pv, pr, ep = prev
            p.built_ver = fmt_version(pv, pr, ep) if "$" not in pv else "older"
        p.last_built = state.last_built(p.name) or datetime.fromtimestamp(
            prev_file.stat().st_mtime, timezone.utc)
    return p


def discover(state: State) -> list[Package]:
    pkgs = []
    for d in sorted(PKG_DIR.iterdir()):
        if d.is_dir() and (d / "PKGBUILD").is_file():
            pkgs.append(load_package(d, state))
    return pkgs


def query_aur(names: list[str], log: Callable[[str], None] = lambda s: None) -> dict:
    """Return {name: result} for names found in the AUR (keyed by Name and PackageBase)."""
    results: dict = {}
    names = sorted(set(names))
    for i in range(0, len(names), 100):
        chunk = names[i:i + 100]
        url = AUR_RPC + "?" + urlencode([("arg[]", n) for n in chunk])
        req = Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urlopen(req, timeout=20) as r:
                data = json.loads(r.read().decode())
        except (URLError, OSError, ValueError) as e:
            raise RuntimeError(f"AUR query failed: {e}") from e
        if data.get("type") == "error":
            raise RuntimeError(f"AUR error: {data.get('error')}")
        for res in data.get("results", []):
            results[res["Name"]] = res
            results.setdefault(res.get("PackageBase", res["Name"]), res)
    return results


def compute_status(p: Package, aur: Optional[dict]) -> None:
    """Fill in status/aur_ver. aur=None means AUR has not been queried."""
    p.note = ""
    if aur is None:
        p.status = ST_NOT_BUILT if not p.built else ST_UNKNOWN
        return
    res = aur.get(p.name) or next((aur[n] for n in p.pkgnames if n in aur), None)
    p.aur_info = res
    if res is None:
        p.aur_ver = ""
        p.status = ST_NOT_IN_AUR
        return
    p.aur_ver = res.get("Version", "")
    if res.get("OutOfDate"):
        p.note = "flagged out of date on AUR"
    if res.get("Maintainer") is None:
        p.note = (p.note + "; " if p.note else "") + "orphaned on AUR"

    c = vercmp(p.aur_ver, p.local_ver)
    if c > 0:
        p.status = ST_OUTDATED
    elif not p.built:
        p.status = ST_NOT_BUILT
    elif p.vcs and (p.last_built is None or
                    (datetime.now(timezone.utc) - p.last_built).days >= VCS_REBUILD_DAYS):
        p.status = ST_VCS_DUE
    elif c < 0:
        p.status = ST_LOCAL_NEWER
    else:
        p.status = ST_OK


# --- Git --------------------------------------------------------------------

GIT_ENV = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "LC_ALL": "C"}


def git(path: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", str(path), *args], capture_output=True,
                       text=True, env=GIT_ENV, timeout=120)
    if check and r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or f"git {args[0]} failed")
    return r


def upstream_ref(path: Path) -> str:
    r = git(path, "rev-parse", "--abbrev-ref", "@{u}", check=False)
    return r.stdout.strip() if r.returncode == 0 else "origin/master"


def fetch(path: Path) -> str:
    """git fetch; returns the upstream ref."""
    git(path, "fetch", "--quiet", "origin")
    return upstream_ref(path)


def pending_diff(path: Path, ref: str) -> str:
    """Upstream changes to review. .SRCINFO is generated metadata makepkg never
    reads, so it is left out to keep the review focused on what actually runs."""
    return git(path, "diff", "--no-color", "HEAD", ref, "--", ".", ":(exclude).SRCINFO").stdout


def behind(path: Path, ref: str) -> int:
    r = git(path, "rev-list", "--count", f"HEAD..{ref}", check=False)
    return int(r.stdout.strip() or 0) if r.returncode == 0 else 0


def pending_log(path: Path, ref: str) -> str:
    return git(path, "log", "--no-color", "--format=%h %an %ad%n    %s",
               "--date=short", f"HEAD..{ref}").stdout


def merge(path: Path, ref: str) -> None:
    git(path, "merge", "--ff-only", "--quiet", ref)


def full_recipe(path: Path) -> str:
    """PKGBUILD plus any .install / shell files, for packages with no diff."""
    parts = []
    for f in sorted(path.iterdir()):
        if f.is_file() and (f.name == "PKGBUILD" or f.suffix in (".install", ".sh", ".hook")) \
                and not f.name.startswith("build"):
            try:
                parts.append(f"===== {f.name} =====\n{f.read_text(errors='replace')}")
            except OSError:
                pass
    return "\n".join(parts)


def risky_lines(text: str, diff: bool) -> list[tuple[int, str]]:
    """Return [(line_index, reason)] for lines that match a risky pattern."""
    hits = []
    for i, line in enumerate(text.splitlines()):
        if diff and not (line.startswith("+") and not line.startswith("+++")):
            continue
        body = line[1:] if diff else line
        for rx, why in RISKY_PATTERNS:
            if rx.search(body):
                hits.append((i, why))
                break
    if diff:
        for i, line in enumerate(text.splitlines()):
            if line.startswith("+++ ") and line.endswith(".install"):
                hits.append((i, "install script changed"))
    return hits


def clone(name: str) -> Path:
    dest = PKG_DIR / name
    if dest.exists():
        raise RuntimeError(f"{dest} already exists")
    r = subprocess.run(["git", "clone", "--quiet", AUR_GIT.format(name), str(dest)],
                       capture_output=True, text=True, env=GIT_ENV, timeout=300)
    if r.returncode != 0:
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError(r.stderr.strip() or "git clone failed")
    if not (dest / "PKGBUILD").exists():
        shutil.rmtree(dest, ignore_errors=True)
        raise RuntimeError("cloned repository has no PKGBUILD (empty AUR package?)")
    shutil.copy2(BUILD_SCRIPT, dest / BUILD_SCRIPT.name)
    return dest


# --- Pseudo-terminal runner -------------------------------------------------

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[()][A-Za-z0-9]|\x1b[=>78]")
SUDO_PROMPT_RE = re.compile(r"\[sudo\] password for [^:\n]*:\s*$|^Password:\s*$", re.M)
YN_PROMPT_RE = re.compile(r"\[Y/n\]\s*$")
# ssh key passphrase, or server password when key auth isn't used.
SECRET_PROMPT_RE = re.compile(r"(Enter passphrase for key '[^'\n]+'|[\w.-]+@[\w.-]+'s password):\s*$")


def strip_ansi(s: str) -> str:
    return ANSI_RE.sub("", s)


class Cancelled(Exception):
    pass


class PtyRunner:
    """
    Runs commands in a pseudo-terminal so sudo, tput, pacman and pinentry
    behave as they do in a terminal. Output is streamed to on_output.
    Sudo password prompts are answered automatically when a password is set;
    "[Y/n]" prompts are answered with the default when auto_yes is on.
    ssh passphrase/password prompts are answered from self.secrets; the first
    time, ask_secret(prompt, retry) is called (the GUI shows a masked dialog)
    and the answer is kept in memory for the rest of the session.
    Other prompts are answered by the user through write().
    """

    def __init__(self, on_output: Callable[[str], None]):
        self.on_output = on_output
        self.sudo_password: Optional[str] = None
        self.secrets: dict[str, str] = {}      # prompt text -> answer (memory only)
        self.ask_secret: Optional[Callable[[str, bool], Optional[str]]] = None
        self._lock = threading.Lock()
        self._fd: Optional[int] = None
        self._proc: Optional[subprocess.Popen] = None
        self.cancelled = False

    @property
    def running(self) -> bool:
        return self._proc is not None

    def echo_off(self) -> bool:
        """True while the running command has terminal echo off (it's reading a password)."""
        with self._lock:
            if self._fd is None:
                return False
            try:
                return not termios.tcgetattr(self._fd)[3] & termios.ECHO
            except termios.error:
                return False

    def write(self, text: str) -> None:
        with self._lock:
            if self._fd is not None:
                os.write(self._fd, text.encode())

    def cancel(self) -> None:
        self.cancelled = True
        with self._lock:
            if self._proc is not None:
                try:
                    os.killpg(self._proc.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass

    def run(self, cmd: list[str], cwd: Path, auto_yes: bool = False,
            env_extra: Optional[dict] = None) -> int:
        if self.cancelled:
            raise Cancelled()
        master, slave = os.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 140, 0, 0))
        env = {**os.environ, "TERM": "xterm-256color", "GPG_TTY": os.ttyname(slave),
               **(env_extra or {})}

        def child_setup():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(cmd, cwd=str(cwd), stdin=slave, stdout=slave, stderr=slave,
                                env=env, preexec_fn=child_setup, close_fds=True)
        os.close(slave)
        with self._lock:
            self._fd, self._proc = master, proc

        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        tail = ""
        last_secret = None          # prompt we answered last, to spot a re-prompt
        exited_at = None
        try:
            while True:
                r, _, _ = select.select([master], [], [], 0.2)
                if r:
                    try:
                        data = os.read(master, 65536)
                    except OSError:
                        break           # EIO: all writers closed
                    if not data:
                        break
                    text = decoder.decode(data)
                    self.on_output(text)
                    tail = (tail + strip_ansi(text))[-300:]
                    if SUDO_PROMPT_RE.search(tail):
                        if "Sorry, try again" in tail:
                            # Stored password was rejected: never retry it (faillock),
                            # leave the prompt for the user to answer.
                            self.sudo_password = None
                            self.on_output("\n[smanager] sudo rejected the stored password; "
                                           "type it in the input box below.\n")
                        elif self.sudo_password:
                            self.write(self.sudo_password + "\n")
                        tail = ""
                    elif (m := SECRET_PROMPT_RE.search(tail)) and self.ask_secret:
                        key = m.group(1)
                        # Same prompt straight after our answer, with nothing in
                        # between = the answer was rejected. (A second ssh connection
                        # prints other output first, e.g. rsync's file list.)
                        retry = key == last_secret and not tail[:m.start()].strip()
                        if retry:
                            self.secrets.pop(key, None)
                        answer = self.secrets.get(key)
                        if answer is None:
                            answer = self.ask_secret(key, retry)
                        if answer is None:
                            self.on_output("\n[smanager] no passphrase given; type it in the "
                                           "input box below.\n")
                        else:
                            self.secrets[key] = answer
                            self.write(answer + "\n")
                        last_secret = key
                        tail = ""
                    elif auto_yes and YN_PROMPT_RE.search(tail):
                        tail = ""
                        self.write("y\n")
                if proc.poll() is not None:
                    # Child gone; drain briefly in case a daemon still holds the pty.
                    exited_at = exited_at or time.monotonic()
                    if not r or time.monotonic() - exited_at > 1.0:
                        break
            rest = decoder.decode(b"", final=True)
            if rest:
                self.on_output(rest)
            return proc.wait()
        finally:
            with self._lock:
                self._fd, self._proc = None, None
            os.close(master)
            if self.cancelled:
                raise Cancelled()


# --- Sudo / GPG -------------------------------------------------------------

def sudo_needs_password() -> bool:
    """False if sudo works without a password (NOPASSWD)."""
    r = subprocess.run(["sudo", "-k", "-n", "true"], capture_output=True)
    return r.returncode != 0


def check_sudo_password(pw: str) -> bool:
    r = subprocess.run(["sudo", "-k", "-S", "-p", "", "true"], input=pw + "\n",
                       capture_output=True, text=True, timeout=30)
    return r.returncode == 0


def unlock_gpg(runner: PtyRunner) -> bool:
    """Sign a throw-away file so gpg-agent caches the passphrase."""
    with tempfile.TemporaryDirectory(prefix="smanager-") as d:
        tmp = Path(d) / "gpg-unlock-test"
        tmp.write_text("smanager gpg unlock\n")
        rc = runner.run(["gpg", "--yes", "--detach-sign", "--output", "/dev/null", str(tmp)],
                        cwd=Path(d))
        return rc == 0


# --- Build ------------------------------------------------------------------

def find_build_script(p: Package) -> Path:
    found = sorted(p.path.glob("build*"))
    found = [f for f in found if f.is_file()]
    if found:
        return found[0]
    shutil.copy2(BUILD_SCRIPT, p.path / BUILD_SCRIPT.name)
    return p.path / BUILD_SCRIPT.name


def pkg_name_of(filename: str) -> str:
    """'name-[epoch:]ver-rel-arch.pkg.tar.zst' -> 'name' (strip last three dash fields)."""
    return filename[: -len(".pkg.tar.zst")].rsplit("-", 3)[0]


def new_repo_files(pkgnames: list[str], since: float) -> list[str]:
    """Package files for pkgnames that appeared in the repo dir after `since`."""
    hits = []
    for f in REPO_DIR.glob("*.pkg.tar.zst"):
        if f.stat().st_mtime >= since - 2 and pkg_name_of(f.name) in pkgnames:
            hits.append(f.name)
    return sorted(hits)


def finish_missed_packages(p: Package, pkgnames: list[str], since: float,
                           runner: PtyRunner) -> list[str]:
    """
    build-3p.sh signs, copies and archives only '<folder>*.pkg.tar.zst'. When a
    PKGBUILD builds packages with other names (adwaita-qt-git -> adwaita-qt5-git,
    adwaita-qt6-git) those are left behind in TEMPBUILD. Do the same three steps
    for them: sign, copy to the repo, move to the archive. Returns the file names
    handled. Raises RuntimeError if signing fails.
    """
    if not TEMPBUILD.is_dir():
        return []
    handled = []
    for f in sorted(TEMPBUILD.glob("*.pkg.tar.zst")):
        if f.stat().st_mtime < since - 2 or pkg_name_of(f.name) not in pkgnames:
            continue
        sig = f.with_name(f.name + ".sig")
        if not sig.exists():
            rc = runner.run(["gpg", "--detach-sign", f.name], cwd=TEMPBUILD)
            if rc != 0 or not sig.exists():
                raise RuntimeError(f"signing {f.name} failed (gpg exit {rc})")
        for src in (f, sig):
            shutil.copy(src, REPO_DIR / src.name)       # cp, like build-3p.sh
        archive = ARCHIVE_DIR / p.name[0] / p.name      # <first letter>/<folder>
        archive.mkdir(parents=True, exist_ok=True)
        for src in (f, sig):
            shutil.move(src, archive / src.name)
        handled.append(f.name)
    return handled


def build(p: Package, runner: PtyRunner) -> tuple[bool, str]:
    """Run the package's build script. Returns (ok, message)."""
    script = find_build_script(p)
    start = time.time()
    rc = runner.run(["sh", f"./{script.name}"], cwd=p.path, auto_yes=True)
    pkgnames = read_srcinfo(p.path)["pkgnames"]
    try:
        extra = finish_missed_packages(p, pkgnames, start, runner)
    except RuntimeError as e:
        return False, str(e)
    if extra:
        runner.on_output(f"\n[smanager] build-3p.sh missed {len(extra)} package(s) with other "
                         f"names; signed, copied and archived: {', '.join(extra)}\n")
    files = new_repo_files(pkgnames, start)
    missing_sig = [f for f in files if not (REPO_DIR / (f + ".sig")).exists()]
    if not files:
        return False, (f"no new package for {', '.join(p.pkgnames)} reached the repo "
                       f"(build script exit code {rc})")
    if missing_sig:
        return False, f"package(s) without signature: {', '.join(missing_sig)}"
    mark_built(p.path)
    return True, ", ".join(files)


# --- Publish ----------------------------------------------------------------

def publish_preview(runner: PtyRunner) -> tuple[int, str]:
    """rsync dry run of the repo dir against the server (same options as the script)."""
    target = _publish_target()
    out: list[str] = []
    saved = runner.on_output
    runner.on_output = lambda s: (out.append(s), saved(s))
    try:
        rc = runner.run(["rsync", "-nrLi", "--delete", "--exclude=updaterepo.sh",
                         "--exclude=updaterepo_new.sh", f"{REPO_DIR}/", target], cwd=REPO_DIR)
    finally:
        runner.on_output = saved
    return rc, strip_ansi("".join(out))


def _publish_target() -> str:
    text = PUBLISH_SCRIPT.read_text()
    def var(k):
        m = re.search(rf'^{k}="([^"]*)"', text, re.M)
        if not m:
            raise RuntimeError(f"could not read {k} from {PUBLISH_SCRIPT.name}")
        return m.group(1)
    return f"{var('REMOTE_USER')}@{var('REMOTE_HOST')}:{var('REMOTE_REPO_PATH')}"


def summarize_preview(text: str) -> tuple[list[str], list[str]]:
    """Split rsync -i output into (uploads, deletions), package files only."""
    up, rm = [], []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("*deleting"):
            rm.append(line.split(None, 1)[1])
        elif line[:2] in ("<f", ">f"):
            up.append(line.split(None, 1)[1])
    return up, rm


def publish(runner: PtyRunner) -> int:
    return runner.run(["bash", str(PUBLISH_SCRIPT)], cwd=REPO_DIR)


def system_update(runner: PtyRunner) -> int:
    return runner.run(["sudo", "pacman", "-Syu"], cwd=HOME)
