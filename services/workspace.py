import base64
from collections.abc import MutableMapping
import hashlib
import hmac
import json
import logging
import math
import os
from pathlib import Path
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

import streamlit as st

from data.store import (
    DEFAULT_STORE_PATH,
    export_store_json_bytes,
    load_portfolio_store_safe,
    normalize_store_data,
    save_portfolio_store,
)

logger = logging.getLogger(__name__)

PASSCODE_MAX_ATTEMPTS = 5
PASSCODE_LOCKOUT_SCHEDULE = (30, 60, 120, 300, 600)


class _PasscodeRateLimiter:
    """Thread-safe exponential-backoff rate limiter for Personal Vault unlocks."""

    def __init__(self, clock=time.monotonic) -> None:
        self._lock = threading.Lock()
        self._clock = clock
        self._states: dict[str, dict] = {}

    def remaining_lockout(self, scope_key: str = "global") -> int:
        with self._lock:
            state = self._states.get(scope_key)
            if not state:
                return 0
            rem = float(state.get("locked_until", 0.0)) - float(self._clock())
            return math.ceil(rem) if rem > 0 else 0

    def record_failure(self, scope_key: str = "global") -> tuple[int, int]:
        with self._lock:
            now = float(self._clock())
            state = self._states.setdefault(
                scope_key, {"failures": 0, "locked_until": 0.0}
            )
            state["failures"] = int(state.get("failures", 0)) + 1
            fails = state["failures"]
            lock_secs = 0
            if fails >= PASSCODE_MAX_ATTEMPTS:
                idx = min(
                    fails - PASSCODE_MAX_ATTEMPTS,
                    len(PASSCODE_LOCKOUT_SCHEDULE) - 1,
                )
                lock_secs = PASSCODE_LOCKOUT_SCHEDULE[idx]
                state["locked_until"] = now + lock_secs
            return fails, lock_secs

    def record_success(self, scope_key: str = "global") -> None:
        with self._lock:
            self._states.pop(scope_key, None)

    def reset(self, scope_key: str | None = None) -> None:
        with self._lock:
            if scope_key is None:
                self._states.clear()
            else:
                self._states.pop(scope_key, None)


_PASSCODE_LIMITER = _PasscodeRateLimiter()


def _get_real_session_state() -> MutableMapping | None:
    """Return st.session_state only when backed by a real MutableMapping (not test mocks)."""
    try:
        ss = getattr(st, "session_state", None)
        if isinstance(ss, MutableMapping):
            return ss
    except Exception:
        pass
    return None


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


def hash_passcode(plaintext: str, *, iterations: int = 200_000) -> str:
    """Generate a salted PBKDF2-HMAC-SHA256 passcode hash string for Secrets storage."""
    if iterations <= 0:
        raise ValueError("iterations must be positive")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256", str(plaintext).encode("utf-8"), salt, iterations
    ).hex()
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest}"


def get_configured_passcode() -> str:
    """Return configured personal workspace plaintext passcode from Secrets or env."""
    return _get_secret("PERSONAL_PASSCODE") or _get_secret("LIVEPORTFOLIO_PASSCODE")


def get_configured_passcode_hash() -> str:
    """Return configured personal workspace passcode hash from Secrets or env."""
    return _get_secret("PERSONAL_PASSCODE_HASH") or _get_secret(
        "LIVEPORTFOLIO_PASSCODE_HASH"
    )


def is_passcode_configured() -> bool:
    """Return True if a personal workspace passcode or hash has been configured."""
    return bool(get_configured_passcode_hash() or get_configured_passcode())


def verify_passcode(attempt: str) -> bool:
    """Constant-time passcode verification supporting PBKDF2/SHA-256 hashes and plaintext; fails closed."""
    candidate = str(attempt or "").encode("utf-8")
    hash_spec = get_configured_passcode_hash()
    if hash_spec:
        if hash_spec.startswith("pbkdf2_sha256$"):
            parts = hash_spec.split("$")
            if len(parts) != 4:
                return False
            try:
                iterations = int(parts[1])
                if iterations <= 0:
                    return False
                salt = bytes.fromhex(parts[2])
                expected_hex = parts[3].lower()
                if len(expected_hex) != 64:
                    return False
                bytes.fromhex(expected_hex)
            except (TypeError, ValueError):
                return False
            dk = hashlib.pbkdf2_hmac("sha256", candidate, salt, iterations).hex()
            return hmac.compare_digest(dk, expected_hex)
        if hash_spec.startswith("sha256$"):
            parts = hash_spec.split("$")
            if len(parts) != 2:
                return False
            try:
                expected_hex = parts[1].lower()
                if len(expected_hex) != 64:
                    return False
                bytes.fromhex(expected_hex)
            except (TypeError, ValueError):
                return False
            digest = hashlib.sha256(candidate).hexdigest()
            return hmac.compare_digest(digest, expected_hex)
        return False

    expected = get_configured_passcode()
    if not expected:
        return False
    return hmac.compare_digest(candidate, expected.encode("utf-8"))


def get_passcode_lockout_remaining(scope_key: str = "global") -> int:
    """Return remaining brute-force lockout seconds for scope_key (0 if unlocked)."""
    return _PASSCODE_LIMITER.remaining_lockout(scope_key)


def reset_passcode_rate_limiter(scope_key: str | None = None) -> None:
    """Reset failed passcode attempt tracking for one or all scopes."""
    _PASSCODE_LIMITER.reset(scope_key)


def authenticate_passcode(
    attempt: str, *, scope_key: str = "global"
) -> tuple[bool, str]:
    """Verify passcode with exponential-backoff lockout protection against brute-force."""
    if not is_passcode_configured():
        return False, "Personal passcode is not configured."

    rem = _PASSCODE_LIMITER.remaining_lockout(scope_key)
    if rem > 0:
        return (
            False,
            f"Too many failed attempts. Unlock temporarily locked for {rem}s.",
        )

    if verify_passcode(attempt):
        _PASSCODE_LIMITER.record_success(scope_key)
        return True, ""

    fails, lock_sec = _PASSCODE_LIMITER.record_failure(scope_key)
    if lock_sec > 0:
        return (
            False,
            f"Invalid passcode. Too many failed attempts — locked for {lock_sec}s.",
        )
    left = PASSCODE_MAX_ATTEMPTS - fails
    return (
        False,
        f"Invalid passcode ({left} attempt(s) remaining before temporary lock). "
        "Staying in Demo Showcase mode.",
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


def _github_contents_url(cfg: dict, include_ref: bool = True) -> str:
    encoded_path = urllib.parse.quote(cfg["path"], safe="/")
    base = f"https://api.github.com/repos/{cfg['repo']}/contents/{encoded_path}"
    if include_ref:
        encoded_branch = urllib.parse.quote(cfg["branch"], safe="")
        return f"{base}?ref={encoded_branch}"
    return base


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


def _fetch_github_store(cfg: dict) -> tuple[dict | None, str, str | None, bool]:
    """Fetch remote store JSON; returns (store_or_None, status_msg, sha_or_sentinel, is_not_found)."""
    api_url = _github_contents_url(cfg, include_ref=True)
    try:
        resp = _github_api_request(api_url, cfg["token"], method="GET")
        sha = resp.get("sha")
        content_b64 = resp.get("content") or ""
        encoding = str(resp.get("encoding") or "").strip().lower()
        if (not content_b64 or encoding == "none") and sha:
            blob_url = (
                f"https://api.github.com/repos/{cfg['repo']}/git/blobs/"
                f"{urllib.parse.quote(str(sha), safe='')}"
            )
            blob_resp = _github_api_request(blob_url, cfg["token"], method="GET")
            content_b64 = blob_resp.get("content") or ""

        raw_text = base64.b64decode(content_b64).decode("utf-8")
        raw_json = json.loads(raw_text)
        if not isinstance(raw_json, dict):
            raise ValueError("Remote vault JSON must be an object.")
        return normalize_store_data(raw_json), f"GitHub Sync ({cfg['repo']})", sha, False
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None, "GitHub vault file not initialized yet (404)", "", True
        logger.error("GitHub vault HTTP error (%s): %s", exc.code, exc)
        return None, f"GitHub load error (HTTP {exc.code})", None, False
    except Exception as exc:
        logger.error("GitHub vault fetch error: %s", exc)
        return None, f"GitHub load error ({exc})", None, False


def _push_github_store(
    store_data: dict,
    cfg: dict,
    *,
    expected_sha: str | None = None,
    commit_message: str | None = None,
    force_overwrite: bool = False,
) -> tuple[bool, str, str | None, bool]:
    """Push store to GitHub with optimistic SHA locking; returns (ok, msg, new_sha, is_conflict)."""
    get_url = _github_contents_url(cfg, include_ref=True)
    put_url = _github_contents_url(cfg, include_ref=False)

    if expected_sha is not None and not force_overwrite:
        sha_to_send = expected_sha if expected_sha != "" else None
    else:
        sha_to_send = None
        try:
            existing = _github_api_request(get_url, cfg["token"], method="GET")
            sha_to_send = existing.get("sha")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                return False, f"GitHub read failed ({exc.code})", None, False
        except Exception as exc:
            return False, f"GitHub read failed ({exc})", None, False

    encoded = base64.b64encode(export_store_json_bytes(store_data)).decode("ascii")
    msg_clean = (
        str(commit_message or "").strip()
        or "Update portfolio store from Live Portfolio Pro"
    )
    body: dict = {
        "message": msg_clean,
        "content": encoded,
        "branch": cfg["branch"],
    }
    if sha_to_send:
        body["sha"] = sha_to_send

    try:
        resp = _github_api_request(put_url, cfg["token"], method="PUT", payload=body)
        new_sha = None
        if isinstance(resp, dict):
            content_meta = resp.get("content")
            if isinstance(content_meta, dict):
                new_sha = content_meta.get("sha")
        return True, f"Synced to GitHub ({cfg['repo']})", new_sha, False
    except urllib.error.HTTPError as exc:
        if exc.code in (409, 422) and not force_overwrite:
            return (
                False,
                f"GitHub sync conflict (HTTP {exc.code}): Remote vault changed on another device. "
                "Reload Personal Vault before saving to avoid overwriting newer edits.",
                None,
                True,
            )
        return False, f"GitHub sync failed (HTTP {exc.code})", None, False
    except Exception as exc:
        return False, f"GitHub sync failed ({exc})", None, False


def load_personal_workspace_store(
    local_path: Path | str = DEFAULT_STORE_PATH,
) -> tuple[dict, str]:
    """Load authenticated personal portfolio from GitHub Sync (if configured) or local JSON."""
    ss = _get_real_session_state()
    if ss is not None:
        ss["vault_sync_conflict"] = ""
        ss["vault_load_warning"] = ""
        ss["vault_remote_degraded"] = False

    cfg = _github_sync_config()
    if cfg is not None:
        gh_store, gh_msg, remote_sha, is_404 = _fetch_github_store(cfg)
        if gh_store is not None:
            if ss is not None:
                ss["vault_remote_sha"] = remote_sha
                ss["vault_remote_degraded"] = False
            return gh_store, gh_msg

        local_store, local_err, _bkp = load_portfolio_store_safe(local_path)
        if ss is not None:
            if is_404:
                ss["vault_remote_sha"] = ""
                ss["vault_remote_degraded"] = False
                if local_err:
                    ss["vault_load_warning"] = local_err
            else:
                ss["vault_remote_sha"] = None
                ss["vault_remote_degraded"] = True
                warn_parts = [
                    f"Remote GitHub vault could not be loaded ({gh_msg}). "
                    "Remote push is paused until you reload successfully."
                ]
                if local_err:
                    warn_parts.append(local_err)
                ss["vault_load_warning"] = " ".join(warn_parts)
        return local_store, f"Local Fallback ({gh_msg})"

    local_store, local_err, _bkp = load_portfolio_store_safe(local_path)
    if ss is not None:
        ss["vault_remote_sha"] = None
        ss["vault_remote_degraded"] = False
        if local_err:
            ss["vault_load_warning"] = local_err
    if local_err:
        return local_store, "Local File (Recovered Backup)"
    if Path(local_path).exists():
        return local_store, "Local File"
    return local_store, "Session Vault (Configure GitHub Sync)"


def persist_workspace_store(
    store_data: dict,
    workspace_mode: str,
    local_path: Path | str = DEFAULT_STORE_PATH,
    *,
    expected_sha: str | None = None,
    commit_message: str | None = None,
    force_overwrite: bool = False,
) -> tuple[bool, str]:
    """Persist store changes only in PERSONAL mode; keep DEMO edits strictly session-only."""
    mode = str(workspace_mode or "DEMO").strip().upper()
    if mode != "PERSONAL":
        return True, "Active in Demo session only (not saved to disk)"

    ss = _get_real_session_state()
    local_ok, local_msg = save_portfolio_store(store_data, path=local_path)
    cfg = _github_sync_config()
    if cfg is not None:
        if ss is not None and ss.get("vault_remote_degraded") and not force_overwrite:
            block_msg = (
                "Remote push blocked because GitHub vault failed to load cleanly. "
                "Reload Personal Vault before pushing."
            )
            ss["vault_sync_conflict"] = block_msg
            return False, f"{local_msg}; {block_msg}" if local_ok else block_msg

        eff_sha = expected_sha
        if eff_sha is None and ss is not None and "vault_remote_sha" in ss:
            eff_sha = ss["vault_remote_sha"]

        gh_ok, gh_msg, new_sha, is_conflict = _push_github_store(
            store_data,
            cfg,
            expected_sha=eff_sha,
            commit_message=commit_message,
            force_overwrite=force_overwrite,
        )
        if gh_ok:
            if ss is not None:
                if new_sha:
                    ss["vault_remote_sha"] = new_sha
                ss["vault_sync_conflict"] = ""
                ss["vault_remote_degraded"] = False
            return True, gh_msg
        if is_conflict:
            if ss is not None:
                ss["vault_sync_conflict"] = gh_msg
            return False, gh_msg
        if ss is not None:
            ss["vault_sync_conflict"] = gh_msg
        if local_ok:
            return False, f"{local_msg}; {gh_msg}"
        return False, f"{local_msg}; {gh_msg}"
    return local_ok, local_msg
