#!/usr/bin/env python3
"""
Capture a UI screenshot from a running DecaPrint instance.

The AGENTS.md rule for UI changes asks for before/after screenshots with the
browser and viewport recorded. This script logs in with the e2e credentials,
opens a named scenario, writes a PNG and a JSON sidecar next to it.

Usage:
    python tools/dev/ui-shot.py --url http://127.0.0.1:5101 \
        --out .openchamber/screenshots --label after \
        --scenario settings-softwareupdate

Requires the ``playwright`` Python package and a Chromium-based browser. On
Windows ``channel="msedge"`` uses the installed Edge and needs no download.

The script is read-only against the server: it never submits forms, changes
settings or starts prints.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

LOOPBACK = {"127.0.0.1", "localhost", "::1"}

SCENARIOS = {
    "login": "the logged-in application shell",
    "settings": "the settings dialog",
    "settings-features": "Settings -> Features",
    "settings-gcodescripts": "Settings -> GCODE Scripts",
    "settings-serial": "Settings -> Serial Connection -> Behaviour",
    "settings-softwareupdate": "Settings -> Software Update",
    "settings-printerprofiles": "Settings -> Printer Profiles",
    "settings-printerconnection": "Settings -> Printer Connection",
    "settings-benchmarker": "Settings -> Printer Benchmarker",
    "gcode-viewer": "the GCode Viewer tab",
    "file-details": "the first G-code file with its additional data expanded",
}

SELECTORS = {
    "settings": "#settings_dialog",
    "settings-features": "#settings_dialog",
    "settings-gcodescripts": "#settings_dialog",
    "settings-serial": "#settings_serial_behaviour",
    "settings-softwareupdate": "#settings_dialog",
    "settings-printerprofiles": "#settings_dialog",
    "settings-printerconnection": "#settings_dialog",
    "settings-benchmarker": "#settings_dialog",
    "gcode-viewer": "#gcode",
    "file-details": ".entry.machinecode",
}


def load_playwright():
    """Import Playwright lazily so the rest of the repository does not need it."""
    try:
        from playwright.sync_api import (  # ty: ignore[unresolved-import]
            sync_playwright,
        )
    except ImportError as exc:
        raise SystemExit(
            "Playwright is required for ui-shot.py: pip install playwright"
        ) from exc
    return sync_playwright


def open_settings(page):
    page.click("[data-test-id=settings-open]")
    page.wait_for_selector("#settings_dialog", state="visible", timeout=30_000)
    page.wait_for_timeout(2_500)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", default=".openchamber/screenshots")
    parser.add_argument("--label", default="after")
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), default="settings")
    parser.add_argument("--viewport", default="1500x1000")
    parser.add_argument("--browser", default="msedge")
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="test")
    parser.add_argument(
        "--selector", help="CSS selector to capture instead of the scenario default"
    )
    args = parser.parse_args()

    parsed = urlparse(args.url)
    if parsed.hostname not in LOOPBACK:
        print(f"refusing non-loopback URL: {args.url}", file=sys.stderr)
        return 2

    width, _, height = args.viewport.partition("x")
    viewport = {"width": int(width), "height": int(height)}

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    name = f"{args.scenario}-{args.label}"
    image_path = out_dir / f"{name}.png"
    meta_path = out_dir / f"{name}.json"

    base = args.url.rstrip("/")
    selector = args.selector or SELECTORS.get(args.scenario)
    sync_playwright = load_playwright()

    with sync_playwright() as p:
        browser = p.chromium.launch(channel=args.browser, headless=True)
        context = browser.new_context(viewport=viewport)
        page = context.new_page()
        page.goto(base, wait_until="networkidle")

        response = context.request.post(
            base + "/api/login",
            data={"user": args.username, "pass": args.password},
        )
        if response.status != 200:
            print(f"login failed: HTTP {response.status}", file=sys.stderr)
            browser.close()
            return 1

        page.goto(base, wait_until="networkidle")
        page.wait_for_timeout(2_500)

        if args.scenario.startswith("settings"):
            if args.scenario == "settings-printerconnection":
                selector_buttons = page.locator("[data-test-id=printer-selector-button]")
                if selector_buttons.count() > 1:
                    selector_buttons.nth(1).click()
                    page.wait_for_timeout(2_000)
            open_settings(page)
            if args.scenario == "settings-features":
                page.click("#settings_features_link")
                page.wait_for_timeout(1_000)
            elif args.scenario == "settings-gcodescripts":
                # UI Customizer moves the settings tabs into a dropdown, so the
                # link can exist but stay hidden until the menu is opened.
                page.eval_on_selector(
                    "a[href='#settings_gcodeScripts']", "e => e.click()"
                )
                page.wait_for_timeout(1_500)
            elif args.scenario == "settings-softwareupdate":
                page.click("#settings_plugin_softwareupdate_link")
                page.wait_for_timeout(1_500)
            elif args.scenario == "settings-serial":
                # UI Customizer moves the settings tabs into a dropdown, so the
                # link can exist but stay hidden until the menu is opened.
                page.eval_on_selector(
                    "a[href='#settings_plugin_serial_connector']", "e => e.click()"
                )
                page.wait_for_timeout(1_500)
                page.eval_on_selector(
                    "a[href='#settings_serial_behaviour']", "e => e.click()"
                )
                page.wait_for_timeout(1_500)
                field = page.locator("#settings-serialMaxMalformedLines")
                if field.count():
                    field.scroll_into_view_if_needed()
                page.wait_for_timeout(800)
            elif args.scenario == "settings-printerprofiles":
                page.click("#settings_printerProfiles_link")
                page.wait_for_timeout(1_500)
            elif args.scenario == "settings-printerconnection":
                link = page.locator("#settings_printerconnection_link")
                if link.count() and link.first.is_visible():
                    link.first.click()
                page.wait_for_timeout(1_500)
            elif args.scenario == "settings-benchmarker":
                link = page.locator("#settings_plugin_benchmarker_link")
                if link.count() and link.first.is_visible():
                    link.first.click()
                elif link.count():
                    # plugin settings links may live in a collapsed dropdown
                    link.first.evaluate(
                        "el => { const a = el.querySelector('a'); (a || el).click(); }"
                    )
                page.wait_for_timeout(1_500)
        elif args.scenario == "gcode-viewer":
            page.click("a[href='#gcode']")
            page.wait_for_timeout(3_000)
        elif args.scenario == "file-details":
            entry = page.locator(".entry.machinecode").first
            entry.wait_for(state="visible", timeout=30_000)
            entry.locator(".toggleAdditionalData").click()
            page.wait_for_timeout(800)

        if selector:
            target = page.locator(selector).first
            target.wait_for(state="visible", timeout=30_000)
            page.wait_for_timeout(800)
            target.screenshot(path=str(image_path))
        else:
            page.screenshot(path=str(image_path))

        user_agent = page.evaluate("navigator.userAgent")
        browser.close()

    if not image_path.exists() or image_path.stat().st_size < 10_000:
        print(f"screenshot looks empty: {image_path}", file=sys.stderr)
        return 1

    meta = {
        "scenario": args.scenario,
        "label": args.label,
        "url": base,
        "selector": selector,
        "viewport": viewport,
        "browser": args.browser,
        "user_agent": user_agent,
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "image": image_path.name,
        "description": SCENARIOS[args.scenario],
    }
    meta_path.write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")

    print(f"{image_path}  ({image_path.stat().st_size} bytes)")
    print(f"{meta_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
