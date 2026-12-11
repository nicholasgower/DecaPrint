#!/usr/bin/env python3
"""Capture one UI load's HTTP requests and summarise them.

Stage 0 of ``docs/development/request-load-roadmap.md``: the same numbers before
and after a change. Playwright records a HAR, this script strips credentials from
it and writes a sidecar summary that counts requests, sums the ``Server-Timing``
app durations per endpoint and ranks the most expensive ones. Chromium reports a
revalidated 304 as a 200 with an empty body; those are counted as
``cached_responses`` rather than as fresh 200s.

Usage:
    python tools/dev/request-capture.py --url http://127.0.0.1:5101 \
        --out .openchamber/captures --label baseline

The server must already be running (``tools/dev/isolated-server.ps1``) and the
Playwright browser must be installed. Request and response bodies are never
embedded in the HAR. One warm-up load is discarded first: the first load compiles
templates and fills the server's caches, so it is not comparable with the next.

Pass ``--loads 2`` to record a reload in the same browser context. The second load
is where the 304s should appear; with ``--loads 1`` the browser has no cache yet.

Note for readers of an exported HAR: Firefox and Chromium do not agree on
``bodySize`` for gzipped chunked responses, and this summary therefore uses
``content.size`` and ``Server-Timing``, never ``bodySize``.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlparse

LOOPBACK = {"127.0.0.1", "localhost", "::1"}
SENSITIVE_HEADERS = {
    "authorization",
    "cookie",
    "proxy-authorization",
    "set-cookie",
    "x-api-key",
    "x-csrf-token",
    "x-xsrf-token",
}
SERVER_TIMING_APP = re.compile(r"app;\s*dur=([0-9.]+)")


def load_playwright():
    """Import Playwright lazily so the rest of the repository does not need it."""
    try:
        from playwright.sync_api import (  # ty: ignore[unresolved-import]
            sync_playwright,
        )
    except ImportError as exc:
        raise SystemExit(
            "Playwright is required for request-capture.py: pip install playwright"
        ) from exc
    return sync_playwright


def redact(har_path: Path) -> None:
    """Blank credentials in the recorded headers, in place."""
    data = json.loads(har_path.read_text(encoding="utf-8"))
    for entry in data.get("log", {}).get("entries", []):
        for part in ("request", "response"):
            for header in entry.get(part, {}).get("headers", []):
                if header.get("name", "").lower() in SENSITIVE_HEADERS:
                    header["value"] = "[redacted]"
    har_path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def app_duration(headers: list[dict]) -> float:
    """Return the ``app;dur`` value of a ``Server-Timing`` header, in milliseconds."""
    for header in headers:
        if header.get("name", "").lower() != "server-timing":
            continue
        match = SERVER_TIMING_APP.search(header.get("value", ""))
        if match:
            return float(match.group(1))
    return 0.0


def summarise(har_path: Path) -> dict:
    entries = (
        json.loads(har_path.read_text(encoding="utf-8")).get("log", {}).get("entries", [])
    )

    per_path = Counter()
    app_ms = Counter()
    payload = Counter()
    status_counts = Counter()
    cached_responses = 0
    blocked_ms = 0.0
    request_ms = 0.0
    first = None
    last = None

    for entry in entries:
        path = urlparse(entry["request"]["url"]).path or "/"
        per_path[path] += 1
        status_counts[str(entry["response"].get("status", 0))] += 1
        app_ms[path] += app_duration(entry["response"].get("headers", []))

        size = entry["response"].get("content", {}).get("size", 0) or 0
        if size > 0:
            payload[path] += size

        # A 304 is reported by Chromium as a 200 with an empty body that serves
        # the stored response, so count those separately from real 200s.
        body_size = entry["response"].get("bodySize", 0) or 0
        if body_size == 0 and size > 0 and entry["response"].get("status") == 200:
            cached_responses += 1

        # Chromium leaves ``blocked`` out of its HAR, so queueing is estimated
        # from the request time total instead; Firefox records it.
        blocked = entry.get("timings", {}).get("blocked", 0) or 0
        if blocked > 0:
            blocked_ms += blocked
        request_ms += entry.get("time", 0) or 0

        started = datetime.fromisoformat(entry["startedDateTime"])
        ended = started + timedelta(milliseconds=entry.get("time", 0) or 0)
        first = started if first is None or started < first else first
        last = ended if last is None or ended > last else last

    wall_ms = round((last - first).total_seconds() * 1000, 1) if first and last else None

    endpoints = [
        {
            "path": path,
            "requests": count,
            "app_ms": round(app_ms[path], 1),
            "payload_bytes": payload[path],
        }
        for path, count in per_path.most_common()
    ]
    endpoints.sort(key=lambda item: item["app_ms"], reverse=True)

    return {
        "captured_at": datetime.now(timezone.utc).isoformat(),
        "requests": len(entries),
        "unique_paths": len(per_path),
        "status_counts": dict(status_counts),
        "cached_responses": cached_responses,
        "app_ms_total": round(sum(app_ms.values()), 1),
        "blocked_ms_total": round(blocked_ms, 1),
        "request_ms_total": round(request_ms, 1),
        "concurrency_factor": round(request_ms / wall_ms, 2) if wall_ms else None,
        "payload_bytes_total": sum(payload.values()),
        "duration_ms_wall": wall_ms,
        "duplicate_paths": {path: count for path, count in per_path.items() if count > 1},
        "endpoints": endpoints,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--out", default=".openchamber/captures")
    parser.add_argument("--label", default="capture")
    parser.add_argument(
        "--tab", default="", help="hash to open, e.g. #tab_plugin_resource_monitor"
    )
    parser.add_argument("--viewport", default="1500x1000")
    parser.add_argument(
        "--browser", default="msedge", help="Chromium channel; empty uses the bundled one"
    )
    parser.add_argument(
        "--settle",
        type=float,
        default=8.0,
        help="seconds to keep recording after the load event",
    )
    parser.add_argument(
        "--warmup",
        type=int,
        default=1,
        help="discarded loads before the measured one; the first load compiles templates",
    )
    parser.add_argument(
        "--loads",
        type=int,
        default=1,
        help="recorded page loads; use 2 to check revalidation, since the second "
        "load of the same context should answer 304",
    )
    parser.add_argument(
        "--max-requests",
        type=int,
        help="fail when the capture has more requests than this",
    )
    parser.add_argument(
        "--max-app-ms",
        type=float,
        help="fail when the summed Server-Timing app duration exceeds this",
    )
    parser.add_argument("--username", default="admin")
    parser.add_argument("--password", default="test")
    args = parser.parse_args()

    if urlparse(args.url).hostname not in LOOPBACK:
        print(f"refusing non-loopback URL: {args.url}", file=sys.stderr)
        return 2

    width, _, height = args.viewport.partition("x")
    viewport = {"width": int(width), "height": int(height)}

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    har_path = out_dir / f"{args.label}.har"
    summary_path = out_dir / f"{args.label}-summary.json"

    base = args.url.rstrip("/")
    target = base + "/" + args.tab if args.tab else base
    sync_playwright = load_playwright()

    with sync_playwright() as p:
        launch = {"headless": True}
        if args.browser:
            launch["channel"] = args.browser
        browser = p.chromium.launch(**launch)

        # The first load compiles templates and fills server caches, so it is
        # not comparable with the second one. Discard it unless told otherwise.
        for _ in range(max(0, args.warmup)):
            warmup = browser.new_context(viewport=viewport)
            warmup.request.post(
                base + "/api/login",
                data={"user": args.username, "pass": args.password},
            )
            warmup_page = warmup.new_page()
            warmup_page.goto(target, wait_until="networkidle")
            warmup_page.wait_for_timeout(1_500)
            warmup.close()

        # Log in before opening a page so the recording contains one boot, not
        # an anonymous load followed by a reload.
        context = browser.new_context(
            viewport=viewport,
            record_har_path=str(har_path),
            record_har_mode="full",
            record_har_content="omit",
        )
        response = context.request.post(
            base + "/api/login",
            data={"user": args.username, "pass": args.password},
        )
        if response.status != 200:
            print(f"login failed: HTTP {response.status}", file=sys.stderr)
            context.close()
            browser.close()
            return 1

        page = context.new_page()
        for index in range(max(1, args.loads)):
            if index:
                page.reload(wait_until="networkidle")
            else:
                page.goto(target, wait_until="networkidle")
            page.wait_for_timeout(int(args.settle * 1000))

        context.close()
        browser.close()

    redact(har_path)
    summary = summarise(har_path)
    summary["url"] = target
    summary["viewport"] = viewport
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    print(
        f"requests: {summary['requests']}  app: {summary['app_ms_total']} ms  "
        f"wall: {summary['duration_ms_wall']} ms  "
        f"concurrency: {summary['concurrency_factor']}  "
        f"status: {summary['status_counts']}  "
        f"cached: {summary['cached_responses']}  "
        f"payload: {summary['payload_bytes_total']} B"
    )
    for item in summary["endpoints"][:10]:
        print(
            f"{item['app_ms']:>9.1f} ms  x{item['requests']:<2} "
            f"{item['path']}  ({item['payload_bytes']} B)"
        )
    print(har_path)
    print(summary_path)

    failed = False
    if args.max_requests is not None and summary["requests"] > args.max_requests:
        print(
            f"budget exceeded: {summary['requests']} requests > {args.max_requests}",
            file=sys.stderr,
        )
        failed = True
    if args.max_app_ms is not None and summary["app_ms_total"] > args.max_app_ms:
        print(
            f"budget exceeded: {summary['app_ms_total']} ms app > {args.max_app_ms} ms",
            file=sys.stderr,
        )
        failed = True

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
