# /// script
# requires-python = ">=3.10"
# dependencies = ["mcp>=1.2.0,<2"]
# ///
"""
Cyberduck MCP server.

Wraps the `duck` command-line tool (Cyberduck CLI) so an AI agent can browse,
download, upload, sync, move and delete files on any server Cyberduck supports
(SFTP, FTP/FTPS, WebDAV, S3, Backblaze B2, Google Drive, Dropbox, OneDrive...).

Saved Cyberduck bookmarks are read so the agent can refer to a server by its
nickname. Passwords are NOT handled here: duck reads them from the same store
Cyberduck uses (Windows Credential Manager / macOS Keychain).

Environment variables (all optional):
  DUCK_PATH                  full path to duck / duck.exe (default: found on PATH)
  CYBERDUCK_BOOKMARKS_DIR    extra bookmark folder(s), separated by os.pathsep
  CYBERDUCK_MCP_READONLY=1   disable every tool that changes remote files
  CYBERDUCK_MCP_TIMEOUT      timeout in seconds for transfers (default 3600)
"""

from __future__ import annotations

import glob
import os
import plistlib
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Literal

from mcp.server.fastmcp import FastMCP

mcp = FastMCP("cyberduck")

READONLY = os.environ.get("CYBERDUCK_MCP_READONLY", "").strip().lower() in {"1", "true", "yes"}
TRANSFER_TIMEOUT = int(os.environ.get("CYBERDUCK_MCP_TIMEOUT", "3600"))
LIST_TIMEOUT = 180
MAX_OUTPUT_CHARS = 60_000

# Cyberduck protocol identifiers that differ from the duck URL scheme.
PROTOCOL_TO_SCHEME = {
    "ftp-tls": "ftps",
    "ftps": "ftps",
    "ftp": "ftp",
    "sftp": "sftp",
    "dav": "dav",
    "davs": "davs",
    "webdav": "dav",
    "webdavs": "davs",
    "s3": "s3",
    "googlestorage": "gs",
    "gs": "gs",
    "swift": "swift",
    "azure": "azure",
    "b2": "b2",
    "onedrive": "onedrive",
    "sharepoint": "sharepoint",
    "dropbox": "dropbox",
    "googledrive": "googledrive",
    "box": "box",
    "smb": "smb",
    "nextcloud": "nextcloud",
    "owncloud": "owncloud",
    "dracoon": "dracoon",
}

# Default ports, so we don't put redundant ":22" etc. in URLs.
DEFAULT_PORTS = {"sftp": 22, "ftp": 21, "ftps": 21, "dav": 80, "davs": 443, "smb": 445}

URL_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:/")


# --------------------------------------------------------------------------- #
# duck executable
# --------------------------------------------------------------------------- #

def _duck_exe() -> str:
    explicit = os.environ.get("DUCK_PATH")
    if explicit:
        return explicit
    found = shutil.which("duck") or shutil.which("duck.exe")
    if found:
        return found
    if sys.platform == "win32":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                     r"C:\ProgramData\chocolatey\bin"):
            for candidate in (os.path.join(base, "Cyberduck CLI", "duck.exe"),
                              os.path.join(base, "duck.exe")):
                if os.path.isfile(candidate):
                    return candidate
    raise RuntimeError(
        "Không tìm thấy duck (Cyberduck CLI). Cài bằng `choco install duck` "
        "hoặc tải bộ cài ở https://duck.sh, rồi mở lại Claude. "
        "Có thể đặt biến môi trường DUCK_PATH trỏ tới duck.exe."
    )


def _run_duck(args: list[str], timeout: int) -> str:
    cmd = [_duck_exe(), *args]
    try:
        proc = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,  # never hang on a password prompt
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"duck chạy quá {timeout}s và đã bị dừng.")
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0:
        msg = err or out or f"duck exited with code {proc.returncode}"
        if re.search(r"login|password|credentials|authenticat", msg, re.I):
            msg += ("\n\nGợi ý: mở Cyberduck, kết nối server này một lần và tick "
                    "'Save password' (hoặc chạy duck trong terminal một lần để lưu mật khẩu).")
        raise RuntimeError(msg[:MAX_OUTPUT_CHARS])
    text = "\n".join(p for p in (out, err) if p)
    if len(text) > MAX_OUTPUT_CHARS:
        text = text[:MAX_OUTPUT_CHARS] + "\n… (đã cắt bớt)"
    return text or "OK"


def _check_writable() -> None:
    if READONLY:
        raise RuntimeError("Server đang ở chế độ chỉ đọc (CYBERDUCK_MCP_READONLY=1).")


# --------------------------------------------------------------------------- #
# Bookmarks
# --------------------------------------------------------------------------- #

def _bookmark_dirs() -> list[Path]:
    dirs: list[str] = []
    extra = os.environ.get("CYBERDUCK_BOOKMARKS_DIR")
    if extra:
        dirs.extend(extra.split(os.pathsep))
    home = Path.home()
    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", str(home / "AppData" / "Roaming"))
        local = os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local"))
        dirs.append(os.path.join(appdata, "Cyberduck", "Bookmarks"))
        # Microsoft Store build keeps its data inside the package folder.
        dirs.extend(glob.glob(os.path.join(
            local, "Packages", "*Cyberduck*", "LocalCache", "Roaming", "Cyberduck", "Bookmarks")))
    elif sys.platform == "darwin":
        dirs.append(str(home / "Library/Group Containers/G69SCX94XU.duck/Library/Application Support/duck/Bookmarks"))
        dirs.append(str(home / "Library/Application Support/Cyberduck/Bookmarks"))
    else:
        dirs.append(str(home / ".duck" / "bookmarks"))
    seen, result = set(), []
    for d in dirs:
        p = Path(d)
        if p.is_dir() and p.resolve() not in seen:
            seen.add(p.resolve())
            result.append(p)
    return result


def _load_bookmarks() -> list[dict]:
    bookmarks = []
    for folder in _bookmark_dirs():
        for f in sorted(folder.glob("*.duck")):
            try:
                with open(f, "rb") as fh:
                    data = plistlib.load(fh)
            except Exception:
                continue
            if not isinstance(data, dict):
                continue
            protocol = str(data.get("Protocol", "")).lower()
            scheme = PROTOCOL_TO_SCHEME.get(protocol, protocol)
            port = data.get("Port")
            try:
                port = int(port) if port not in (None, "") else None
            except (TypeError, ValueError):
                port = None
            bookmarks.append({
                "nickname": data.get("Nickname") or data.get("Hostname") or f.stem,
                "protocol": protocol,
                "scheme": scheme,
                "provider": data.get("Provider"),
                "hostname": data.get("Hostname", ""),
                "port": port,
                "username": data.get("Username"),
                "path": data.get("Path") or "/",
                "identity": data.get("Private Key File"),
                "uuid": data.get("UUID") or f.stem,
                "file": str(f),
            })
    return bookmarks


def _find_bookmark(name: str) -> dict | None:
    bms = _load_bookmarks()
    key = name.strip().lower()
    for b in bms:
        if key in {str(b["nickname"]).lower(), str(b["uuid"]).lower(), str(b["hostname"]).lower()}:
            return b
    partial = [b for b in bms if key in str(b["nickname"]).lower()]
    if len(partial) == 1:
        return partial[0]
    return None


def _join_remote(base: str, path: str | None) -> str:
    base = base or "/"
    if not path:
        return base
    if path.startswith("/") or path.startswith("~"):
        return path
    return base.rstrip("/") + "/" + path


def _resolve(target: str, path: str | None = None, folder: bool = False) -> tuple[str, list[str]]:
    """Turn a bookmark nickname or URL (+ optional path) into a duck URL and auth args."""
    target = target.strip()
    auth: list[str] = []
    if URL_RE.match(target):
        url = target
        if path:
            url = url.rstrip("/") + "/" + path.lstrip("/")
    else:
        b = _find_bookmark(target)
        if not b:
            names = ", ".join(str(x["nickname"]) for x in _load_bookmarks()) or "(không có)"
            raise RuntimeError(f"Không tìm thấy bookmark '{target}'. Các bookmark hiện có: {names}")
        remote = _join_remote(b["path"], path)
        if not remote.startswith("/") and not remote.startswith("~"):
            remote = "/" + remote
        host = b["hostname"] or ""
        port = b["port"]
        hostport = host
        if host and port and DEFAULT_PORTS.get(b["scheme"], 443) != port:
            hostport = f"{host}:{port}"
        url = f"{b['scheme']}://{hostport}{remote}" if hostport else f"{b['scheme']}:{remote}"
        if b["username"]:
            auth += ["--username", str(b["username"])]
        if b["identity"]:
            auth += ["--identity", os.path.expanduser(str(b["identity"]))]
    if folder and not url.endswith("/"):
        url += "/"
    return url, auth


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #

ExistingTransfer = Literal["overwrite", "skip", "rename", "resume", "compare"]
ExistingSync = Literal["mirror", "upload", "download"]


@mcp.tool()
def list_bookmarks() -> list[dict]:
    """List the servers saved as bookmarks in Cyberduck (nickname, protocol, host, user, default path).
    Use a bookmark's nickname as `target` in the other tools."""
    return [{k: v for k, v in b.items() if k not in {"file"}} for b in _load_bookmarks()]


@mcp.tool()
def list_dir(target: str, path: str = "", details: bool = True) -> str:
    """List a remote folder.
    target: bookmark nickname (see list_bookmarks) or full URL such as sftp://user@host/var/www/
    path: folder relative to the bookmark's default path, or absolute starting with '/'.
    details: include permissions, size and modification date."""
    url, auth = _resolve(target, path, folder=True)
    return _run_duck([*auth, "--longlist" if details else "--list", url, "-y"], LIST_TIMEOUT)


@mcp.tool()
def download(target: str, remote_path: str, local_dir: str,
             existing: ExistingTransfer = "skip") -> str:
    """Download a remote file, or a whole folder (end remote_path with '/'), into local_dir on this computer.
    existing: what to do if a local file already exists."""
    url, auth = _resolve(target, remote_path)
    local = os.path.expanduser(local_dir)
    os.makedirs(local, exist_ok=True)
    if not local.endswith(os.sep):
        local += os.sep
    return _run_duck([*auth, "--download", url, local, "--existing", existing, "-y", "--quiet"],
                     TRANSFER_TIMEOUT)


@mcp.tool()
def upload(target: str, remote_dir: str, local_path: str,
           existing: ExistingTransfer = "skip") -> str:
    """Upload a local file or folder from this computer into remote_dir on the server.
    existing: what to do if the remote file already exists (use 'overwrite' to replace)."""
    _check_writable()
    url, auth = _resolve(target, remote_dir, folder=True)
    local = os.path.expanduser(local_path)
    if not os.path.exists(local):
        raise RuntimeError(f"Không có file/thư mục local: {local}")
    return _run_duck([*auth, "--upload", url, local, "--existing", existing, "-y", "--quiet"],
                     TRANSFER_TIMEOUT)


@mcp.tool()
def sync(target: str, remote_dir: str, local_dir: str, direction: ExistingSync = "upload") -> str:
    """Synchronize a remote folder with a local folder.
    direction: 'upload' (push local changes), 'download' (pull remote changes) or 'mirror' (both ways)."""
    if direction != "download":
        _check_writable()
    url, auth = _resolve(target, remote_dir, folder=True)
    local = os.path.expanduser(local_dir)
    os.makedirs(local, exist_ok=True)
    return _run_duck([*auth, "--synchronize", url, local, "--existing", direction, "-y", "--quiet"],
                     TRANSFER_TIMEOUT)


@mcp.tool()
def read_text_file(target: str, remote_path: str, max_bytes: int = 200_000) -> str:
    """Read a small remote text file (config, log, .srt, .txt, .json...) and return its contents."""
    url, auth = _resolve(target, remote_path)
    with tempfile.TemporaryDirectory() as tmp:
        _run_duck([*auth, "--download", url, tmp + os.sep, "--existing", "overwrite", "-y", "--quiet"],
                  LIST_TIMEOUT)
        files = [p for p in Path(tmp).rglob("*") if p.is_file()]
        if not files:
            raise RuntimeError("Tải về không thành công (không có file).")
        data = files[0].read_bytes()
    suffix = ""
    if len(data) > max_bytes:
        data, suffix = data[:max_bytes], f"\n… (đã cắt, file dài hơn {max_bytes} bytes)"
    return data.decode("utf-8", errors="replace") + suffix


@mcp.tool()
def make_dir(target: str, remote_dir: str) -> str:
    """Create a folder on the server."""
    _check_writable()
    url, auth = _resolve(target, remote_dir, folder=True)
    return _run_duck([*auth, "--mkdir", url, "-y"], LIST_TIMEOUT)


@mcp.tool()
def move(target: str, source_path: str, destination_path: str) -> str:
    """Move or rename a file/folder on the same server. destination_path is the full new path incl. file name."""
    _check_writable()
    src, auth = _resolve(target, source_path)
    dst, _ = _resolve(target, destination_path)
    return _run_duck([*auth, "--move", src, dst, "-y"], TRANSFER_TIMEOUT)


@mcp.tool()
def copy(source_target: str, source_path: str, dest_target: str, destination_path: str) -> str:
    """Copy a file/folder server-side, also between two different bookmarks/servers.
    destination_path is the full target path incl. file name."""
    _check_writable()
    src, auth = _resolve(source_target, source_path)
    dst, _ = _resolve(dest_target, destination_path)
    return _run_duck([*auth, "--copy", src, dst, "--existing", "overwrite", "-y", "--quiet"],
                     TRANSFER_TIMEOUT)


@mcp.tool()
def delete(target: str, remote_path: str, confirm: bool = False) -> str:
    """Permanently delete a remote file, or a folder (end remote_path with '/') and everything inside it.
    This cannot be undone. Always ask the user first, then call again with confirm=true."""
    _check_writable()
    url, auth = _resolve(target, remote_path)
    if not confirm:
        return (f"Chưa xoá. Sẽ xoá vĩnh viễn: {url}\n"
                "Hãy hỏi người dùng xác nhận, rồi gọi lại với confirm=true.")
    return _run_duck([*auth, "--delete", url, "-y"], TRANSFER_TIMEOUT)


@mcp.tool()
def duck_info() -> str:
    """Show the duck CLI version, where it was found, the bookmark folders being read and read-only status."""
    exe = _duck_exe()
    version = _run_duck(["--version"], 30)
    dirs = [str(d) for d in _bookmark_dirs()] or ["(không tìm thấy thư mục bookmark)"]
    return (f"duck: {exe}\n{version}\nBookmark folders:\n  " + "\n  ".join(dirs) +
            f"\nRead-only: {READONLY}")


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
