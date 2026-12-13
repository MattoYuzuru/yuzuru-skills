"""Optional Playwright browser helpers for interactive LMS login and DOM diagnostics."""

from __future__ import annotations

import argparse
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

from lms_core import (
    LmsError,
    redacted_shape,
    resolve_lms_url,
    resolve_state_path,
    sanitized_request_url,
    write_private_json,
)


DEADLINE_RE = re.compile(
    r"(?i)(дедлайн|deadline|домаш|homework|assignment|задани|сдать|до\s+\d{1,2}[./]\d{1,2}|"
    r"\d{1,2}[./]\d{1,2}(?:[./]\d{2,4})?)"
)


def ensure_playwright() -> Any:
    """Import Playwright lazily and guide the user to bootstrap.py if missing."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise LmsError(
            "missing_dependency",
            "Playwright is required only for browser commands (login, snapshot, deadlines-dom, discover-api, observe-action). "
            "Run 'python3 scripts/bootstrap.py' and use its returned python executable, or use 'sync-session --cdp-url <url>'.",
        ) from exc
    return sync_playwright


def _context_with_state(p: Any, args: argparse.Namespace) -> tuple[Any, Any]:
    storage = resolve_state_path(args.storage_state, for_write=False)
    if not storage.exists():
        raise LmsError("reauth_required", f"Storage state not found: {storage}. Run login first.")
    browser = p.chromium.launch(headless=args.headless)
    context = browser.new_context(storage_state=str(storage))
    return browser, context


def login(args: argparse.Namespace) -> dict[str, object]:
    """Open a headed Chromium window for manual SSO/CAPTCHA login and save 0600 storage state."""
    sync_playwright = ensure_playwright()
    storage = resolve_state_path(args.storage_state, for_write=True)
    storage.parent.mkdir(parents=True, exist_ok=True)
    target_url = resolve_lms_url(args.url)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=args.timeout)
        print("Log in to Central University LMS in the opened browser window.", file=sys.stderr)
        if sys.stdin.isatty():
            print("After the LMS courses page is visible, return here and press Enter.", file=sys.stderr)
            try:
                input()
            except EOFError:
                pass
        else:
            print("Waiting up to 180s for an authenticated LMS session...", file=sys.stderr)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                if page.url.startswith("https://my.centraluniversity.ru/learn"):
                    resp = context.request.get("https://my.centraluniversity.ru/api/micro-lms/students/me", timeout=5000)
                    if resp.status == 200:
                        break
                page.wait_for_timeout(1500)
        context.storage_state(path=str(storage))
        browser.close()

    if os.name != "nt":
        os.chmod(storage, 0o600)
    return {"status": "saved", "storage_state": str(storage)}


def _extract_snapshot(page: Any) -> dict[str, object]:
    return page.evaluate(
        """() => {
            const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
            const links = [...document.querySelectorAll('a[href]')]
                .map(a => ({ text: clean(a.innerText), href: a.href }))
                .filter(x => x.text.length > 0)
                .slice(0, 300);
            const blocks = [...document.querySelectorAll('article, li, tr, section, div')]
                .map((el, index) => ({ index, text: clean(el.innerText), href: el.querySelector('a[href]')?.href || '' }))
                .filter(x => x.text.length >= 8 && x.text.length <= 1500)
                .slice(0, 500);
            return {
                title: document.title,
                url: location.href,
                links,
                blocks
            };
        }"""
    )


def snapshot(args: argparse.Namespace) -> dict[str, object]:
    """Capture a bounded DOM snapshot for fallback diagnosis."""
    sync_playwright = ensure_playwright()
    target = resolve_lms_url(args.url)
    with sync_playwright() as p:
        browser, context = _context_with_state(p, args)
        try:
            page = context.new_page()
            page.goto(target, wait_until="networkidle", timeout=args.timeout)
            return _extract_snapshot(page)
        finally:
            browser.close()


def deadlines_dom(args: argparse.Namespace) -> dict[str, object]:
    """Fallback regex scan over rendered DOM blocks; marks matches as inferred."""
    data = snapshot(args)
    matches = []
    seen = set()
    for block in data.get("blocks", []):  # type: ignore[union-attr]
        text = block.get("text", "")
        if not DEADLINE_RE.search(text):
            continue
        key = text[:240]
        if key in seen:
            continue
        seen.add(key)
        matches.append({"text": text, "url": block.get("href") or data.get("url"), "inferred": True})
        if len(matches) >= args.limit:
            break
    return {"url": data.get("url"), "count": len(matches), "matches": matches}


def discover_api(args: argparse.Namespace) -> dict[str, object]:
    """Observe bounded LMS API traffic without recording query values or bodies."""
    sync_playwright = ensure_playwright()
    observed: list[dict[str, object]] = []
    target = resolve_lms_url(args.url)

    with sync_playwright() as p:
        browser, context = _context_with_state(p, args)
        try:
            page = context.new_page()

            def on_request(request: Any) -> None:
                if request.resource_type in {"xhr", "fetch"}:
                    url = sanitized_request_url(request.url)
                    if url:
                        observed.append({"method": request.method, "url": url, "type": request.resource_type})

            page.on("request", on_request)
            page.goto(target, wait_until="domcontentloaded", timeout=args.timeout)
            page.wait_for_timeout(args.seconds * 1000)
        finally:
            browser.close()

    deduped = []
    seen = set()
    for item in observed:
        key = (item["method"], item["url"])
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
        if len(deduped) >= args.limit:
            break
    return {"url": target, "requests": deduped, "truncated": len(observed) > len(deduped)}


def _request_body_shape(request: Any) -> Any:
    try:
        return redacted_shape(request.post_data_json) if request.post_data else None
    except Exception:
        return "<non-json-body>" if request.post_data else None


def observe_action(args: argparse.Namespace) -> dict[str, object]:
    """Observe a user-performed LMS write without clicking or replaying it."""
    if not args.confirm_write_observation:
        raise LmsError(
            "confirmation_required",
            "observe-action requires --confirm-write-observation because the user's manual UI action may mutate LMS state.",
        )
    sync_playwright = ensure_playwright()
    observed: list[dict[str, Any]] = []
    by_request: dict[int, dict[str, Any]] = {}
    target = resolve_lms_url(args.url)

    with sync_playwright() as p:
        browser, context = _context_with_state(p, args)
        try:
            page = context.new_page()

            def on_request(request: Any) -> None:
                if request.resource_type not in {"xhr", "fetch"} or request.method not in {"POST", "PUT", "PATCH", "DELETE"}:
                    return
                url = sanitized_request_url(request.url)
                if not url:
                    return
                item = {
                    "method": request.method,
                    "url": url,
                    "type": request.resource_type,
                    "headerNames": sorted(
                        key.casefold()
                        for key in request.headers
                        if key.casefold() not in {"authorization", "cookie", "x-csrf-token", "x-xsrf-token"}
                    ),
                    "bodyShape": _request_body_shape(request),
                    "status": None,
                }
                observed.append(item)
                by_request[id(request)] = item

            def on_response(response: Any) -> None:
                item = by_request.get(id(response.request))
                if item is not None:
                    item["status"] = response.status

            page.on("request", on_request)
            page.on("response", on_response)
            page.goto(target, wait_until="networkidle", timeout=args.timeout)
            page.wait_for_timeout(args.seconds * 1000)
        finally:
            browser.close()

    payload = {
        "schemaVersion": 1,
        "kind": "central-university-write-observation",
        "effect": "user-performed-write-observation",
        "requests": observed[: args.limit],
        "truncated": len(observed) > args.limit,
        "note": "Values and sensitive headers are redacted. This command never clicks or replays requests.",
    }
    if args.output:
        output = Path(args.output)
        write_private_json(output, payload)
        return {"status": "saved", "output": str(output.expanduser().resolve()), "count": len(payload["requests"])}
    return payload
