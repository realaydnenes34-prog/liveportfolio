import base64
import hmac
import json
import os
from pathlib import Path
import urllib.error
import urllib.request

import streamlit as st

from data.store import (
    DEFAULT_STORE_PATH,
    export_store_json_bytes,
    load_portfolio_store,
    normalize_store_data,
    save_portfolio_store,
)


def _get_secret(key: str, default: str = "") -> str:
    """Safely read a secret from Streamlit secrets first, then environment variables."""
    try:
        if key in st.secrets:
            val = st.secrets[key]
            if val is not None:
                s = str(val).strip()
                if s:
                    return s
    except Exception:
        pass
    return str(os.environ.get(key, default) or default).strip()


def get_configured_passcode() -> str:
    """Return configured personal workspace passcode from Secrets or env."""
    return _get_secret("PERSONAL_PASSCODE") or _get_secret("LIVEPORTFOLIO_PASSCODE")


def is_passcode_configured() -> bool:
    """Return True if a personal workspace passcode has been configured."""
    return bool(get_configured_passcode())


def verify_passcode(attempt: str) -> bool:
    """Constant-time passcode verification; fails closed when unconfigured."""
    expected = get_configured_passcode()
    if not expected:
        return False
    return hmac.compare_digest(
        str(attempt or "").encode("utf-8"),
        expected.encode("utf-8"),
    )


def _github_sync_config() -> dict | None:
    token = _get_secret("GITHUB_TOKEN") or _get_secret("LIVEPORTFOLIO_GITHUB_TOKEN")
    repo = _get_secret("GITHUB_REPO") or _get_secret("LIVEPORTFOLIO_GITHUB_REPO")
    if not token or not repo:
        return None
    branch = _get_secret("GITHUB_BRANCH", "main") or "main"
    path = _get_secret("GITHUB_DATA_PATH", "data/portfolio_data.json") or "data/portfolio_data.json"
    return {
        "token": token,
        "repo": repo,
        "branch": branch,
        "path": path.lstrip("/"),
    }


def _github_api_request(
    url: str,
    token: str,
    method: str = "GET",
    payload: dict | None = None,
) -> dict:
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "LivePortfolioPro",
    }
    data_bytes = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data_bytes = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data_bytes, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _fetch_github_store(cfg: dict) -> tuple[dict | None, str]:
    api_url = (
        f"https://api.github.com/repos/{cfg['repo']}/contents/"
        f"{cfg['path']}?ref={cfg['branch']}"
    )
    try:
        resp = _github_api_request(api_url, cfg["token"], method="GET")
        content_b64 = resp.get("content", "")
        raw_text = base64.b64decode(content_b64).decode("utf-8")
        raw_json = json.loads(raw_text)
        return normalize_store_data(raw_json), f"GitHub Sync ({cfg['repo']})"
    except Exception as exc:
        return None, f"GitHub load error ({exc})"


def _push_github_store(store_data: dict, cfg: dict) -> tuple[bool, str]:
    get_url = (
        f"https://api.github.com/repos/{cfg['repo']}/contents/"
        f"{cfg['path']}?ref={cfg['branch']}"
    )
    put_url = f"https://api.github.com/repos/{cfg['repo']}/contents/{cfg['path']}"
    sha = None
    try:
        existing = _github_api_request(get_url, cfg["token"], method="GET")
        sha = existing.get("sha")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            return False, f"GitHub read failed ({exc.code})"
    except Exception as exc:
        return False, f"GitHub read failed ({exc})"

    encoded = base64.b64encode(export_store_json_bytes(store_data)).decode("ascii")
    body: dict = {
        "message": "Update portfolio store from Live Portfolio Pro",
        "content": encoded,
        "branch": cfg["branch"],
    }
    if sha:
        body["sha"] = sha

    try:
        _github_api_request(put_url, cfg["token"], method="PUT", payload=body)
        return True, f"Synced to GitHub ({cfg['repo']})"
    except Exception as exc:
        return False, f"GitHub sync failed ({exc})"


def load_personal_workspace_store(
    local_path: Path | str = DEFAULT_STORE_PATH,
) -> tuple[dict, str]:
    """Load authenticated personal portfolio from GitHub Sync (if configured) or local JSON."""
    cfg = _github_sync_config()
    if cfg is not None:
        gh_store, gh_msg = _fetch_github_store(cfg)
        if gh_store is not None:
            return gh_store, gh_msg
        return load_portfolio_store(local_path), f"Local Fallback ({gh_msg})"
    if Path(local_path).exists():
        return load_portfolio_store(local_path), "Local File"
    return load_portfolio_store(local_path), "Session Vault (Configure GitHub Sync)"


def persist_workspace_store(
    store_data: dict,
    workspace_mode: str,
    local_path: Path | str = DEFAULT_STORE_PATH,
) -> tuple[bool, str]:
    """Persist store changes only in PERSONAL mode; keep DEMO edits strictly session-only."""
    mode = str(workspace_mode or "DEMO").strip().upper()
    if mode != "PERSONAL":
        return True, "Active in Demo session only (not saved to disk)"

    local_ok, local_msg = save_portfolio_store(store_data, path=local_path)
    cfg = _github_sync_config()
    if cfg is not None:
        gh_ok, gh_msg = _push_github_store(store_data, cfg)
        if gh_ok:
            return True, gh_msg
        if local_ok:
            return True, f"{local_msg}; {gh_msg}"
        return False, f"{local_msg}; {gh_msg}"
    return local_ok, local_msg
