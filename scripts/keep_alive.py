import os
import re
import sys
import time

DEFAULT_APP_URL = "https://liveportfolio-nrz2hoaefq3rzmvrnsmzvy.streamlit.app"
PRIMARY_MARKER = "LIVE PORTFOLIO PRO"
SECONDARY_MARKER = "TERMINAL SETTINGS"

WAKE_BUTTON_RE = re.compile(r"get this app (?:back )?up", re.IGNORECASE)
SLEEP_TEXT_RE = re.compile(r"gone to sleep|zzzz", re.IGNORECASE)


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    return int(raw)


def find_wake_button(page):
    """Scan all frames for a visible Streamlit Cloud wake-up button."""
    for frame in page.frames:
        try:
            role_btn = frame.get_by_role("button", name=WAKE_BUTTON_RE).first
            if role_btn.count() > 0 and role_btn.is_visible():
                return role_btn
        except Exception:
            pass

        try:
            text_btn = frame.locator("button", has_text=WAKE_BUTTON_RE).first
            if text_btn.count() > 0 and text_btn.is_visible():
                return text_btn
        except Exception:
            pass

    return None


def check_app_rendered(page):
    """
    Scan all frames for a visible Streamlit app container and expected UI markers.
    Returns (container_visible, marker_found, text_snippet).
    """
    any_container_visible = False
    best_marker = None
    best_snippet = ""

    for frame in page.frames:
        try:
            container = frame.locator(
                '[data-testid="stAppViewContainer"], [data-testid="stApp"]'
            ).first
            if container.count() == 0 or not container.is_visible():
                continue

            any_container_visible = True
            text = ""
            try:
                text = frame.locator("body").inner_text(timeout=2000) or ""
            except Exception:
                try:
                    text = container.inner_text(timeout=2000) or ""
                except Exception:
                    text = ""

            normalized = " ".join(text.split())
            if not best_snippet and normalized:
                best_snippet = normalized[:300]

            if PRIMARY_MARKER in text:
                return True, PRIMARY_MARKER, normalized[:300]
            if SECONDARY_MARKER in text and best_marker is None:
                best_marker = SECONDARY_MARKER
                best_snippet = normalized[:300]
        except Exception:
            continue

    return any_container_visible, best_marker, best_snippet


def collect_diagnostics(page) -> str:
    """Collect current URL, frame count, and truncated frame text for failure debugging."""
    lines = []
    try:
        lines.append(f"Current URL: {page.url}")
    except Exception as exc:
        lines.append(f"Current URL: <unavailable: {exc}>")

    try:
        frames = page.frames
        lines.append(f"Frame count: {len(frames)}")
        for idx, frame in enumerate(frames):
            try:
                frame_url = frame.url
                body_text = frame.locator("body").inner_text(timeout=2000) or ""
                compact = " ".join(body_text.split())
                sleeping_hint = bool(SLEEP_TEXT_RE.search(compact))
                lines.append(
                    f"Frame[{idx}] url={frame_url} sleep_match={sleeping_hint} "
                    f"text={compact[:400]!r}"
                )
            except Exception as exc:
                lines.append(f"Frame[{idx}] <unavailable: {exc}>")
    except Exception as exc:
        lines.append(f"Frames: <unavailable: {exc}>")

    return "\n".join(lines)


def write_step_summary(app_url: str, status: str, details: str, elapsed_s: float) -> None:
    """Append a Markdown status table to GITHUB_STEP_SUMMARY when running in Actions."""
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY", "").strip()
    if not summary_path:
        return

    safe_details = details.replace("|", "\\|").replace("\n", " ").strip()
    needs_header = not os.path.exists(summary_path) or os.path.getsize(summary_path) == 0

    lines = []
    if needs_header:
        lines.extend(
            [
                "### Streamlit Keep-Alive",
                "",
                "| App URL | Status | Elapsed | Details |",
                "|---|---|---|---|",
            ]
        )
    lines.append(f"| {app_url} | `{status}` | {elapsed_s:.1f}s | {safe_details} |")

    with open(summary_path, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


def main() -> int:
    from playwright.sync_api import sync_playwright

    app_url = os.environ.get("APP_URL", "").strip() or DEFAULT_APP_URL
    wake_timeout_seconds = _env_int("WAKE_TIMEOUT_SECONDS", 180)
    load_timeout_seconds = _env_int("LOAD_TIMEOUT_SECONDS", 90)
    session_hold_seconds = _env_int("SESSION_HOLD_SECONDS", 15)
    failure_screenshot = (
        os.environ.get("FAILURE_SCREENSHOT", "").strip() or "keep_alive_failure.png"
    )

    print(f"Checking Streamlit app: {app_url}")
    start_time = time.monotonic()
    woke_up = False
    container_seen_at = None
    last_marker = None
    render_reason = ""

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1280, "height": 800},
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        try:
            # Never use wait_until="networkidle": Streamlit keeps a WebSocket open
            # and uses st_autorefresh(interval=60000).
            page.goto(app_url, wait_until="domcontentloaded", timeout=60_000)

            deadline = time.monotonic() + load_timeout_seconds
            while True:
                if not woke_up:
                    wake_btn = find_wake_button(page)
                    if wake_btn is not None:
                        print("App is sleeping — clicking wake-up button...")
                        wake_btn.click(timeout=10_000)
                        woke_up = True
                        container_seen_at = None
                        deadline = time.monotonic() + wake_timeout_seconds
                        page.wait_for_timeout(3000)
                        continue

                container_visible, marker_found, _ = check_app_rendered(page)
                last_marker = marker_found

                if container_visible and marker_found == PRIMARY_MARKER:
                    render_reason = (
                        f"Full render confirmed (marker: '{PRIMARY_MARKER}')."
                    )
                    print(render_reason)
                    break

                if container_visible:
                    now = time.monotonic()
                    if container_seen_at is None:
                        container_seen_at = now
                    elif (now - container_seen_at) >= 45 and marker_found == SECONDARY_MARKER:
                        print(
                            f"Warning: '{PRIMARY_MARKER}' not found after 45s "
                            f"(data fetch may be slow), but '{SECONDARY_MARKER}' is rendered.",
                            file=sys.stderr,
                        )
                        render_reason = (
                            f"Streamlit runtime active (secondary marker: '{SECONDARY_MARKER}')."
                        )
                        break
                else:
                    container_seen_at = None

                now = time.monotonic()
                if now >= deadline:
                    elapsed = now - start_time
                    try:
                        page.screenshot(path=failure_screenshot, full_page=True)
                        print(
                            f"Saved failure screenshot to {failure_screenshot}",
                            file=sys.stderr,
                        )
                    except Exception as shot_exc:
                        print(
                            f"Could not save failure screenshot: {shot_exc}",
                            file=sys.stderr,
                        )

                    diagnostics = collect_diagnostics(page)
                    print(
                        f"ERROR: App did not render within timeout ({elapsed:.1f}s).\n"
                        f"{diagnostics}",
                        file=sys.stderr,
                    )
                    write_step_summary(
                        app_url,
                        "failed",
                        f"Timed out after {elapsed:.1f}s "
                        f"(woke_up={woke_up}, last_marker={last_marker})",
                        elapsed,
                    )
                    return 1

                page.wait_for_timeout(3000)

            print(
                f"Holding active browser/WebSocket session open for {session_hold_seconds}s..."
            )
            page.wait_for_timeout(session_hold_seconds * 1000)
        except Exception as exc:
            elapsed = time.monotonic() - start_time
            try:
                page.screenshot(path=failure_screenshot, full_page=True)
            except Exception:
                pass
            diagnostics = collect_diagnostics(page)
            print(
                f"ERROR: Unexpected failure during keep-alive: {exc}\n{diagnostics}",
                file=sys.stderr,
            )
            write_step_summary(app_url, "failed", f"Exception: {exc}", elapsed)
            return 1
        finally:
            context.close()
            browser.close()

    elapsed = time.monotonic() - start_time
    status = "woken_up" if woke_up else "already_awake"
    write_step_summary(app_url, status, render_reason, elapsed)
    print(f"Keep-alive succeeded: status={status}, elapsed={elapsed:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
