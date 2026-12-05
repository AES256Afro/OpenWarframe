"""Update OpenWarframe from inside the app: download, check, install, reopen.

How it updates depends on how it was installed:

- ``installer`` (Windows Setup .exe, the folder has ``unins000.exe``): download the new
  ``-windows-setup.exe`` and run it silently with ``/RELAUNCH=1``; Inno Setup closes the old
  app, installs over it in place and starts the new one.
- ``zip`` (Windows zip, unpacked anywhere): download the new ``-windows.zip``; a small
  PowerShell script waits for the app to close, swaps the files in that folder and starts it.
- ``mac`` (OpenWarframe.app): download the new ``-macos.zip``; a shell script waits for the app
  to close, replaces the bundle and opens it.
- ``source`` (``uv tool`` or a checkout): not updated from the app; run the install command again.

Every download is checked against the release's SHA256SUMS file before anything runs.
Downloads go to ``<data folder>/updates`` and are removed by the next update.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

log = logging.getLogger(__name__)

ASSET_SUFFIX = {"installer": "-windows-setup.exe", "zip": "-windows.zip", "mac": "-macos.zip"}
SUMS_FILE = {"installer": "SHA256SUMS.txt", "zip": "SHA256SUMS.txt", "mac": "SHA256SUMS-macos.txt"}
SOURCE_HINT = (
    "This copy runs from source. To update, run the install command again: "
    "irm https://github.com/AES256Afro/OpenWarframe/releases/latest/download/install.ps1 | iex"
)


# Release files come from this repository's releases and nowhere else. GitHub answers the
# download with a redirect to its asset storage, so the final address is checked as well.
RELEASE_PREFIX = "https://github.com/AES256Afro/OpenWarframe/releases/download/"
DOWNLOAD_HOSTS = frozenset(
    {"github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"}
)


class UpdateError(Exception):
    """Shown to the player as is."""


def check_source(url: str) -> None:
    """Refuse a release file that does not come from this project's GitHub releases."""
    if not str(url).startswith(RELEASE_PREFIX):
        raise UpdateError("The update file is not from OpenWarframe's GitHub releases, so it was not used.")


def check_final(resp: httpx.Response) -> None:
    """Refuse a download that was redirected away from GitHub."""
    if resp.url.scheme != "https" or resp.url.host not in DOWNLOAD_HOSTS:
        raise UpdateError("The download was sent somewhere other than GitHub, so it was not used.")


def app_folder() -> Path:
    """Where the running app's files are (the folder with OpenWarframe.exe, or the .app bundle)."""
    exe = Path(sys.executable).resolve()
    if sys.platform == "darwin":
        for parent in exe.parents:
            if parent.suffix == ".app":
                return parent
    return exe.parent


def install_kind() -> str:
    if not getattr(sys, "frozen", False):
        return "source"
    folder = app_folder()
    if sys.platform == "win32":
        return "installer" if (folder / "unins000.exe").exists() else "zip"
    if sys.platform == "darwin" and folder.suffix == ".app":
        return "mac"
    return "source"


def pick_asset(release: dict, kind: str) -> tuple[dict, dict] | None:
    """The release file for this kind of install and its checksum file, if the release has both."""
    if kind not in ASSET_SUFFIX:
        return None
    assets = release.get("assets") or []
    tag = str(release.get("tag_name") or "")
    want = f"OpenWarframe-{tag}{ASSET_SUFFIX[kind]}"
    asset = next((a for a in assets if a.get("name") == want), None)
    sums = next((a for a in assets if a.get("name") == SUMS_FILE[kind]), None)
    return (asset, sums) if asset and sums else None


def expected_hash(sums_text: str, name: str) -> str:
    for line in sums_text.splitlines():
        parts = line.strip().split()
        if len(parts) == 2 and parts[1].lstrip("*") == name:
            return parts[0].lower()
    raise UpdateError(f"The release's checksum list doesn't include {name}.")


def download(release: dict, kind: str, folder: Path, *, client: httpx.Client | None = None) -> Path:
    """Download this install's release file into ``folder`` and check its SHA-256."""
    picked = pick_asset(release, kind)
    if not picked:
        raise UpdateError("This release has no update file for your kind of install.")
    asset, sums = picked
    check_source(asset.get("browser_download_url", ""))
    check_source(sums.get("browser_download_url", ""))
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True, exist_ok=True)
    own = client is None
    client = client or httpx.Client(
        follow_redirects=True,
        timeout=httpx.Timeout(30.0, read=120.0),
        headers={"User-Agent": "OpenWarframe updater"},
    )
    try:
        sums_resp = client.get(sums["browser_download_url"])
        sums_resp.raise_for_status()
        check_final(sums_resp)
        want = expected_hash(sums_resp.text, asset["name"])
        target = folder / asset["name"]
        digest = hashlib.sha256()
        with client.stream("GET", asset["browser_download_url"]) as resp:
            resp.raise_for_status()
            check_final(resp)
            with target.open("wb") as fh:
                for chunk in resp.iter_bytes(1 << 16):
                    digest.update(chunk)
                    fh.write(chunk)
    except httpx.HTTPError as exc:
        raise UpdateError(f"The download failed ({exc}). Check your connection and try again.") from exc
    finally:
        if own:
            client.close()
    if digest.hexdigest() != want:
        target.unlink(missing_ok=True)
        raise UpdateError("The download didn't match the release's checksum, so it was not installed.")
    return target


LOG_NAME = "update.log"  # next to the download; says what happened if an update failed
BACKUP_NAME = ".update-backup"  # inside the app folder, so moving files there never crosses drives


def windows_zip_script(zip_path: Path, app_dir: Path, pid: int) -> str:
    """PowerShell that waits for the app to close, swaps its folder's files and starts it again.

    The old files are moved aside first and only deleted once the new ones are in place. If
    anything fails, the files it put in are removed, the old ones are moved back, and the old
    app is started again, so a failed update never leaves the player without a working app.
    """

    def q(p: Path | str) -> str:
        return "'" + str(p).replace("'", "''") + "'"

    return f"""$ErrorActionPreference = 'Stop'
$Host.UI.RawUI.WindowTitle = 'Updating OpenWarframe'
$zip = {q(zip_path)}
$app = {q(app_dir)}
$tmp = Join-Path (Split-Path $zip) 'unpacked'
$log = Join-Path (Split-Path $zip) '{LOG_NAME}'
$backup = Join-Path $app '{BACKUP_NAME}'
function Say($msg) {{
  Write-Host $msg
  try {{ Add-Content -LiteralPath $log -Value ((Get-Date -Format s) + ' ' + $msg) }} catch {{}}
}}
function Wait-Key {{ try {{ [void](Read-Host 'Press Enter to close this window') }} catch {{}} }}
Say 'Updating OpenWarframe. This window closes by itself.'
try {{ Wait-Process -Id {pid} -Timeout 60 -ErrorAction SilentlyContinue }} catch {{}}
if (Get-Process -Id {pid} -ErrorAction SilentlyContinue) {{
  Say 'OpenWarframe did not close, so the update was not installed. Close it and try the update again.'
  Wait-Key
  exit 1
}}
$names = @()
$existed = @{{}}
$moved = @()
try {{
  if (Test-Path -LiteralPath $tmp) {{ Remove-Item -LiteralPath $tmp -Recurse -Force }}
  Expand-Archive -LiteralPath $zip -DestinationPath $tmp -Force
  $new = Join-Path $tmp 'OpenWarframe'
  if (-not (Test-Path -LiteralPath (Join-Path $new 'OpenWarframe.exe'))) {{ throw 'The update zip has no OpenWarframe.exe' }}
  if (Test-Path -LiteralPath $backup) {{
    # an earlier update was stopped part way: put back anything only the backup still has
    foreach ($b in Get-ChildItem -LiteralPath $backup -Force) {{
      if (-not (Test-Path -LiteralPath (Join-Path $app $b.Name))) {{ Move-Item -LiteralPath $b.FullName -Destination $app }}
    }}
    Remove-Item -LiteralPath $backup -Recurse -Force
  }}
  New-Item -ItemType Directory -Path $backup | Out-Null
  $names = @(Get-ChildItem -LiteralPath $new -Force | ForEach-Object {{ $_.Name }})
  foreach ($n in $names) {{ $existed[$n] = Test-Path -LiteralPath (Join-Path $app $n) }}
  foreach ($n in $names) {{
    if ($existed[$n]) {{ Move-Item -LiteralPath (Join-Path $app $n) -Destination $backup; $moved += $n }}
  }}
  foreach ($n in $names) {{ Copy-Item -LiteralPath (Join-Path $new $n) -Destination $app -Recurse -Force }}
}} catch {{
  Say ('The update failed: ' + $_.Exception.Message)
  foreach ($n in $names) {{
    $t = Join-Path $app $n
    if ((-not $existed[$n]) -or ($moved -contains $n)) {{
      if (Test-Path -LiteralPath $t) {{ Remove-Item -LiteralPath $t -Recurse -Force -ErrorAction SilentlyContinue }}
    }}
  }}
  $lost = @()
  foreach ($n in $moved) {{
    try {{ Move-Item -LiteralPath (Join-Path $backup $n) -Destination $app }} catch {{ $lost += $n }}
  }}
  if ($lost.Count -eq 0) {{
    Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
    Say 'Your previous version was put back. Download the update from the releases page to install it by hand.'
    $exe = Join-Path $app 'OpenWarframe.exe'
    if (Test-Path -LiteralPath $exe) {{ Start-Process -FilePath $exe -WorkingDirectory $app }}
  }} else {{
    Say ('Some files could not be put back: ' + ($lost -join ', ') + '. They are in ' + $backup + '. Download the release from the releases page and unzip it over ' + $app + '.')
  }}
  Wait-Key
  exit 1
}}
Remove-Item -LiteralPath $backup -Recurse -Force -ErrorAction SilentlyContinue
Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
Say 'Update installed.'
Start-Process -FilePath (Join-Path $app 'OpenWarframe.exe') -WorkingDirectory $app
"""


def mac_script(zip_path: Path, app_bundle: Path, pid: int) -> str:
    """sh that waits for the app to quit, replaces the bundle and opens it.

    The new bundle is copied next to the old one first, then the two are swapped with renames
    on the same volume. If anything fails the old bundle stays (or is put back) and is reopened.
    """

    def q(p: Path | str) -> str:
        return "'" + str(p).replace("'", "'\\''") + "'"

    staged = app_bundle.with_name(app_bundle.name + ".updating")
    old = app_bundle.with_name(app_bundle.name + ".previous")
    return f"""#!/bin/sh
tmp={q(zip_path.parent / "unpacked")}
app={q(app_bundle)}
staged={q(staged)}
old={q(old)}
log={q(zip_path.parent / LOG_NAME)}
say() {{ echo "$(date '+%Y-%m-%dT%H:%M:%S') $1" >> "$log" 2>/dev/null; echo "$1"; }}
fail() {{
  say "The update failed: $1"
  rm -rf "$staged" "$tmp"
  if [ ! -d "$app" ] && [ -d "$old" ]; then mv "$old" "$app"; fi
  if [ -d "$app" ]; then
    say "Your previous version was kept. Download the update from the releases page to install it by hand."
    osascript -e 'display alert "OpenWarframe could not update" message "Your previous version was kept. Download the update from the releases page to install it by hand."' >/dev/null 2>&1 || true
    open "$app"
  else
    osascript -e 'display alert "OpenWarframe could not update" message "Download OpenWarframe again from the releases page."' >/dev/null 2>&1 || true
  fi
  exit 1
}}
waited=0
while kill -0 {pid} 2>/dev/null; do
  sleep 0.5
  waited=$((waited + 1))
  [ "$waited" -lt 120 ] || fail "OpenWarframe did not close"
done
# an earlier update was stopped between the two renames: the old bundle is the only copy
if [ ! -d "$app" ] && [ -d "$old" ]; then mv "$old" "$app" || fail "the old version could not be put back"; fi
rm -rf "$tmp" "$staged" "$old"
ditto -x -k {q(zip_path)} "$tmp" || fail "the download could not be unpacked"
[ -d "$tmp/OpenWarframe.app" ] || fail "the download has no OpenWarframe.app"
ditto "$tmp/OpenWarframe.app" "$staged" || fail "the new version could not be copied"
mv "$app" "$old" || fail "the old version could not be moved aside"
mv "$staged" "$app" || fail "the new version could not be put in place"
rm -rf "$old" "$tmp"
xattr -dr com.apple.quarantine "$app" 2>/dev/null || true
say "Update installed."
open "$app"
"""


def launch(kind: str, file: Path) -> None:
    """Start the step that installs ``file``; the app must quit right after this returns."""
    pid = os.getpid()
    if kind == "installer":
        args = [str(file), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"]
        subprocess.Popen(args, close_fds=True, creationflags=_detached())  # noqa: S603
    elif kind == "zip":
        script = file.parent / "update.ps1"
        script.write_text(windows_zip_script(file, app_folder(), pid), encoding="utf-8-sig")
        args = ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
        subprocess.Popen(args, close_fds=True, creationflags=_detached(console=True))  # noqa: S603
    elif kind == "mac":
        script = file.parent / "update.sh"
        script.write_text(mac_script(file, app_folder(), pid), encoding="utf-8")
        subprocess.Popen(["/bin/sh", str(script)], close_fds=True, start_new_session=True)  # noqa: S603
    else:
        raise UpdateError(SOURCE_HINT)


def _detached(console: bool = False) -> int:
    if sys.platform != "win32":
        return 0
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    if console:  # a console of its own, so the player sees what is happening
        flags = subprocess.CREATE_NEW_CONSOLE | subprocess.CREATE_NEW_PROCESS_GROUP  # type: ignore[attr-defined]
    return flags
