"""One-click self-updater supporting Git clones, GitHub Releases (.exe), and ZIP updates."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import requests

from multitool.utils.ffmpeg_helper import get_subprocess_flags
from version import APP_VERSION, GITHUB_BRANCH, GITHUB_OWNER, GITHUB_REPO

StatusCallback = Callable[[str], None]


@dataclass
class UpdateCheckResult:
    """Result of checking for application updates."""

    mode: str                          # "git", "release", "zip"
    has_update: bool
    current_version: str
    latest_version: str
    summary: str
    changelog: str = ""
    commits_behind: int = 0
    download_url: str = ""
    asset_name: str = ""
    auth_required: bool = False
    error: str = ""


@dataclass
class UpdateApplyResult:
    """Result of applying an update."""

    success: bool
    message: str
    needs_restart: bool = False
    launched_external_updater: bool = False


def get_app_root() -> Path:
    """Return the root directory of the installed application."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def is_git_installation() -> bool:
    """Return True if running from a local Git checkout with git available."""
    if getattr(sys, "frozen", False):
        return False
    root = get_app_root()
    return (root / ".git").exists() and shutil.which("git") is not None


def _resolve_github_token(explicit_token: str = "") -> str:
    """Find a GitHub token from settings, environment, or gh CLI if available."""
    if explicit_token.strip():
        return explicit_token.strip()
    env_tok = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or ""
    if env_tok.strip():
        return env_tok.strip()
    gh_bin = shutil.which("gh")
    if gh_bin:
        try:
            res = subprocess.run(
                [gh_bin, "auth", "token"],
                capture_output=True,
                text=True,
                timeout=5,
                creationflags=get_subprocess_flags(),
            )
            if res.returncode == 0 and res.stdout.strip():
                return res.stdout.strip()
        except Exception:
            pass
    return ""


def _github_headers(token: str = "") -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"MultiTool/{APP_VERSION}",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def compare_versions(current: str, latest: str) -> bool:
    """Return True if latest semantic version is strictly newer than current."""
    def _parse(v: str) -> tuple[int, ...]:
        cleaned = v.strip().lstrip("vV")
        parts = []
        for token in cleaned.split("."):
            digits = "".join(ch for ch in token if ch.isdigit())
            parts.append(int(digits) if digits else 0)
        return tuple(parts)

    c = _parse(current)
    l = _parse(latest)
    max_len = max(len(c), len(l))
    c += (0,) * (max_len - len(c))
    l += (0,) * (max_len - len(l))
    return l > c


def _run_git(args: list[str], cwd: Path, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=get_subprocess_flags(),
    )


def check_for_updates(github_token: str = "") -> UpdateCheckResult:
    """Check whether a newer version is available on GitHub."""
    # 1. Primary path: Git clone (seamless for private & public repos via Windows Git Credential Manager)
    if is_git_installation():
        root = get_app_root()
        try:
            fetch = _run_git(["fetch", "origin", GITHUB_BRANCH], root, timeout=25)
            if fetch.returncode != 0:
                err = (fetch.stderr or fetch.stdout).strip()
                return UpdateCheckResult(
                    mode="git",
                    has_update=False,
                    current_version=APP_VERSION,
                    latest_version=APP_VERSION,
                    summary="Nepodařilo se spojit s GitHubem přes Git.",
                    error=err,
                )

            local_sha = _run_git(["rev-parse", "--short", "HEAD"], root).stdout.strip()
            remote_sha = _run_git(["rev-parse", "--short", f"origin/{GITHUB_BRANCH}"], root).stdout.strip()
            behind_out = _run_git(["rev-list", "--count", f"HEAD..origin/{GITHUB_BRANCH}"], root).stdout.strip()
            commits_behind = int(behind_out) if behind_out.isdigit() else 0

            if commits_behind > 0:
                log_out = _run_git(
                    ["log", "--pretty=format:• %s (%h)", f"HEAD..origin/{GITHUB_BRANCH}", "-n", "15"],
                    root,
                ).stdout.strip()
                return UpdateCheckResult(
                    mode="git",
                    has_update=True,
                    current_version=f"v{APP_VERSION} ({local_sha})",
                    latest_version=f"origin/{GITHUB_BRANCH} ({remote_sha})",
                    summary=f"Dostupná aktualizace ({commits_behind} nových změn).",
                    changelog=log_out,
                    commits_behind=commits_behind,
                )

            return UpdateCheckResult(
                mode="git",
                has_update=False,
                current_version=f"v{APP_VERSION} ({local_sha})",
                latest_version=f"v{APP_VERSION} ({remote_sha})",
                summary="Používáte nejnovější verzi aplikace.",
                commits_behind=0,
            )
        except Exception as exc:
            return UpdateCheckResult(
                mode="git",
                has_update=False,
                current_version=APP_VERSION,
                latest_version=APP_VERSION,
                summary="Chyba při kontrole aktualizací.",
                error=str(exc),
            )

    # 2. Frozen .exe or non-git folder: Check GitHub Releases API (fallback to main branch zipball)
    token = _resolve_github_token(github_token)
    headers = _github_headers(token)
    is_frozen = getattr(sys, "frozen", False)
    mode = "release" if is_frozen else "zip"

    rel_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/releases/latest"
    try:
        resp = requests.get(rel_url, headers=headers, timeout=15)
        if resp.status_code == 200:
            data = resp.json()
            tag = str(data.get("tag_name") or "").strip()
            body = str(data.get("body") or "").strip()
            assets = data.get("assets") or []

            download_url = ""
            asset_name = ""
            if is_frozen:
                for asset in assets:
                    name = str(asset.get("name") or "")
                    if name.lower().endswith(".exe") or name.lower().endswith(".zip"):
                        # Use API asset URL when authenticated so private repos work
                        download_url = str(asset.get("url") if token else asset.get("browser_download_url"))
                        asset_name = name
                        break
            else:
                download_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/zipball/{GITHUB_BRANCH}"
                asset_name = f"{GITHUB_REPO}-{GITHUB_BRANCH}.zip"

            has_update = compare_versions(APP_VERSION, tag) if tag else False
            return UpdateCheckResult(
                mode=mode,
                has_update=has_update,
                current_version=f"v{APP_VERSION}",
                latest_version=tag or f"v{APP_VERSION}",
                summary=(
                    f"Je dostupná nová verze {tag}!"
                    if has_update
                    else "Používáte nejnovější verzi aplikace."
                ),
                changelog=body,
                download_url=download_url,
                asset_name=asset_name,
            )

        if resp.status_code in (401, 403, 404) and not is_frozen:
            # Either no releases yet OR private repo without token — try branch commit endpoint
            commit_url = f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/commits/{GITHUB_BRANCH}"
            c_resp = requests.get(commit_url, headers=headers, timeout=15)
            if c_resp.status_code == 200:
                c_data = c_resp.json()
                sha = str(c_data.get("sha") or "")[:7]
                msg = str(c_data.get("commit", {}).get("message") or "").splitlines()[0]
                return UpdateCheckResult(
                    mode="zip",
                    has_update=True,
                    current_version=f"v{APP_VERSION}",
                    latest_version=f"main ({sha})",
                    summary="Lze stáhnout nejnovější verzi z větve main.",
                    changelog=f"• {msg} ({sha})",
                    download_url=f"https://api.github.com/repos/{GITHUB_OWNER}/{GITHUB_REPO}/zipball/{GITHUB_BRANCH}",
                    asset_name=f"{GITHUB_REPO}-main.zip",
                )
            if c_resp.status_code in (401, 403, 404):
                return UpdateCheckResult(
                    mode=mode,
                    has_update=False,
                    current_version=f"v{APP_VERSION}",
                    latest_version="?",
                    summary="Repozitář je soukromý — nastavte GitHub token v Nastavení nebo spusťte aplikaci přes git clone.",
                    auth_required=True,
                )

        if resp.status_code == 404 and is_frozen:
            return UpdateCheckResult(
                mode="release",
                has_update=False,
                current_version=f"v{APP_VERSION}",
                latest_version=f"v{APP_VERSION}",
                summary="Zatím nebyl nalezen žádný GitHub Release (nebo je repozitář soukromý bez tokenu).",
                auth_required=not bool(token),
            )

        return UpdateCheckResult(
            mode=mode,
            has_update=False,
            current_version=f"v{APP_VERSION}",
            latest_version="?",
            summary=f"GitHub vrátil neočekávaný stav ({resp.status_code}).",
            error=resp.text[:300],
        )
    except Exception as exc:
        return UpdateCheckResult(
            mode=mode,
            has_update=False,
            current_version=f"v{APP_VERSION}",
            latest_version="?",
            summary="Chyba připojení k GitHubu.",
            error=str(exc),
        )


def update_yt_dlp_package(status_cb: StatusCallback | None = None) -> tuple[bool, str]:
    """Upgrade yt-dlp using the active Python interpreter (non-frozen mode)."""
    if getattr(sys, "frozen", False):
        return False, "V režimu .exe se yt-dlp aktualizuje společně s novou verzí aplikace."
    if status_cb:
        status_cb("Aktualizuji yt-dlp (YouTube/TikTok/IG/X)…")
    try:
        res = subprocess.run(
            [sys.executable, "-m", "pip", "install", "--upgrade", "yt-dlp"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            creationflags=get_subprocess_flags(),
        )
        if res.returncode == 0:
            return True, "yt-dlp byl úspěšně aktualizován na nejnovější verzi."
        return False, f"Aktualizace yt-dlp selhala:\n{(res.stderr or res.stdout)[-400:]}"
    except Exception as exc:
        return False, f"Chyba při aktualizaci yt-dlp: {exc}"


def apply_update(
    check: UpdateCheckResult,
    github_token: str = "",
    also_update_ytdlp: bool = True,
    status_cb: StatusCallback | None = None,
) -> UpdateApplyResult:
    """Apply an available update and prepare application restart."""
    root = get_app_root()

    # 1. Git pull mode
    if check.mode == "git" and is_git_installation():
        if status_cb:
            status_cb("Stahuji nové soubory z GitHubu (git pull)…")
        pull = _run_git(["pull", "--ff-only", "origin", GITHUB_BRANCH], root, timeout=60)
        if pull.returncode != 0:
            err = (pull.stderr or pull.stdout).strip()
            return UpdateApplyResult(
                success=False,
                message=f"Nepodařilo se provést git pull:\n{err}",
            )

        req_file = root / "requirements.txt"
        if req_file.exists():
            if status_cb:
                status_cb("Kontroluji a instaluji případné nové knihovny…")
            pip_res = subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
                cwd=str(root),
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=180,
                creationflags=get_subprocess_flags(),
            )
            if pip_res.returncode != 0:
                return UpdateApplyResult(
                    success=False,
                    message=f"Kód byl stažen, ale instalace balíčků selhala:\n{(pip_res.stderr or pip_res.stdout)[-400:]}",
                )

        if also_update_ytdlp:
            update_yt_dlp_package(status_cb)

        return UpdateApplyResult(
            success=True,
            message="Aktualizace dokončena! Aplikace se nyní restartuje.",
            needs_restart=True,
        )

    # 2. Frozen Windows .exe mode
    if check.mode == "release" and getattr(sys, "frozen", False):
        if not check.download_url:
            return UpdateApplyResult(
                success=False,
                message="V nejnovějším Release nebyl nalezen instalační soubor (.exe).",
            )
        token = _resolve_github_token(github_token)
        headers = _github_headers(token)
        if "api.github.com" in check.download_url:
            headers["Accept"] = "application/octet-stream"

        if status_cb:
            status_cb(f"Stahuji {check.asset_name or 'aktualizaci'}…")

        tmp_dir = Path(tempfile.mkdtemp(prefix="multitool_update_"))
        downloaded_file = tmp_dir / (check.asset_name or "MultiTool_new.exe")
        with requests.get(check.download_url, headers=headers, stream=True, timeout=120) as resp:
            resp.raise_for_status()
            with downloaded_file.open("wb") as f:
                for chunk in resp.iter_content(chunk_size=131072):
                    if chunk:
                        f.write(chunk)

        if sys.platform == "win32" and downloaded_file.suffix.lower() == ".exe":
            current_exe = Path(sys.executable).resolve()
            pid = os.getpid()
            bat_path = tmp_dir / "apply_update.bat"
            bat_content = (
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                f"echo Cekam na ukonceni MultiTool (PID {pid})...\r\n"
                ":waitloop\r\n"
                f'tasklist /FI "PID eq {pid}" 2>NUL | find /I "{pid}" >NUL\r\n'
                "if not errorlevel 1 (\r\n"
                "  timeout /t 1 /nobreak >NUL\r\n"
                "  goto waitloop\r\n"
                ")\r\n"
                f'move /Y "{downloaded_file}" "{current_exe}"\r\n'
                f'start "" "{current_exe}"\r\n'
                'del "%~f0"\r\n'
            )
            bat_path.write_text(bat_content, encoding="utf-8")
            subprocess.Popen(
                ["cmd", "/c", str(bat_path)],
                creationflags=get_subprocess_flags(),
            )
            return UpdateApplyResult(
                success=True,
                message="Aktualizace byla stažena. Aplikace se zavře a spustí novou verzi.",
                needs_restart=True,
                launched_external_updater=True,
            )

        return UpdateApplyResult(
            success=True,
            message=f"Aktualizace byla stažena do: {downloaded_file}",
            needs_restart=False,
        )

    # 3. Non-git Python source folder: download GitHub zipball and overlay code files
    if check.download_url:
        token = _resolve_github_token(github_token)
        headers = _github_headers(token)
        if status_cb:
            status_cb("Stahuji balíček aktualizace z GitHubu…")

        with tempfile.TemporaryDirectory(prefix="multitool_zip_") as tmp_dir:
            zip_path = Path(tmp_dir) / "update.zip"
            with requests.get(check.download_url, headers=headers, stream=True, timeout=120) as resp:
                resp.raise_for_status()
                with zip_path.open("wb") as f:
                    for chunk in resp.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)

            extract_dir = Path(tmp_dir) / "extracted"
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            subdirs = [p for p in extract_dir.iterdir() if p.is_dir()]
            src_root = subdirs[0] if subdirs else extract_dir

            if status_cb:
                status_cb("Kopíruji aktualizované soubory…")

            protected = {".venv", "venv", "config.json", "downloads", "output", ".git"}
            for item in src_root.iterdir():
                if item.name in protected:
                    continue
                dest = root / item.name
                if item.is_dir():
                    shutil.copytree(item, dest, dirs_exist_ok=True)
                else:
                    shutil.copy2(item, dest)

        req_file = root / "requirements.txt"
        if req_file.exists():
            if status_cb:
                status_cb("Aktualizuji závislosti…")
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(req_file)],
                cwd=str(root),
                capture_output=True,
                timeout=180,
                creationflags=get_subprocess_flags(),
            )
        if also_update_ytdlp:
            update_yt_dlp_package(status_cb)

        return UpdateApplyResult(
            success=True,
            message="Aktualizace byla úspěšně nainstalována! Aplikace se restartuje.",
            needs_restart=True,
        )

    return UpdateApplyResult(
        success=False,
        message="Nebyla nalezena žádná cesta ke stažení aktualizace.",
    )


def relaunch_application() -> None:
    """Spawn a fresh instance of the application before exiting the current one."""
    if getattr(sys, "frozen", False):
        subprocess.Popen([sys.executable, *sys.argv[1:]])
    else:
        script = str(get_app_root() / "main.py")
        subprocess.Popen([sys.executable, script, *sys.argv[1:]], cwd=str(get_app_root()))
