#!/usr/bin/env python3
"""
Track B â€” Colab control via the user's own Chrome (CDP, no subagents).
Connects to Chrome started with:  --remote-debugging-port=9222
Commands:
  tabs                 list open page tabs
  open <url>           open (or reuse) a tab at url
  probe                check Colab login/editor state on the notebook tab
  screenshot <path>    capture the active notebook tab
NOTE: The chrome://inspect toggle is NOT enough â€” Chrome must be launched
with the explicit --remote-debugging-port=9222 flag (toggle exposes no CDP HTTP).
"""
import sys
from playwright.sync_api import sync_playwright

import os
CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9223")
NOTEBOOK_URL = "https://colab.research.google.com/drive/1i9ID08X7iUcjalq4p9Z6MjhV5HcfdqlS"


def with_browser(fn):
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            print(f"[CDP FAIL] {type(e).__name__}: {str(e)[:200]}")
            print("Fix: close ALL Chrome windows, then relaunch with:")
            print('  chrome.exe --remote-debugging-port=9222')
            sys.exit(2)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        rc = fn(ctx, browser)
        # NOTE: no browser.close() — never risk closing the user's Chrome;
        # the CDP connection drops naturally when this script exits.
        return rc


def cmd_tabs(ctx, browser):
    pages = ctx.pages
    print(f"[OK] connected â€” {len(pages)} open tab(s)")
    for i, pg in enumerate(pages):
        try:
            print(f"  [{i}] {pg.title()[:70]} | {pg.url[:90]}")
        except Exception:
            print(f"  [{i}] (tab busy)")
    return 0


def cmd_open(ctx, browser, url):
    target = url if url.startswith("http") else NOTEBOOK_URL
    page = None
    for pg in ctx.pages:
        if target.split("/drive/")[0] in pg.url or (len(target) < 60 and target in pg.url):
            page = pg
            break
    if page is None:
        page = ctx.new_page()
    page.bring_to_front()
    page.goto(target, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_timeout(4000)
    print(f"[OK] tab at: {page.url[:110]}")
    print(f"     title: {page.title()[:90]}")
    return 0


def cmd_probe(ctx, browser):
    page = None
    for pg in ctx.pages:
        if "colab.research.google.com" in pg.url:
            page = pg
            break
    if page is None:
        print("[INFO] no Colab tab open â€” opening notebook now")
        return cmd_open(ctx, browser, NOTEBOOK_URL) or cmd_probe(ctx, browser)
    url = page.url
    title = page.title()
    print(f"[PROBE] url: {url[:110]}")
    print(f"[PROBE] title: {title[:90]}")
    low = (title + " " + url).lower()
    if "accounts.google.com" in url or "signin" in low:
        print("[STATE] NOT LOGGED IN â€” user must sign in manually in Chrome")
        return 3
    # notebook editor markers
    try:
        editor = page.query_selector("colab-notebook-toolbar, .colab-tab-link-print, cell-tag, colab-slash-menu-button, .notebook-content")
        signed_avatar = page.query_selector('img[alt*="Gmail"], img[alt*="Google Account"], [aria-label*="Google Account"]')
        print(f"[STATE] editor markers found: {bool(editor)} | account avatar: {bool(signed_avatar)}")
        if editor:
            print("[STATE] LOGGED IN + notebook editor loaded â€” Track B ready")
            return 0
        print("[STATE] page loaded but editor not detected yet (may still be loading)")
        return 1
    except Exception as e:
        print(f"[STATE] probe error: {type(e).__name__}: {str(e)[:120]}")
        return 1


def cmd_screenshot(ctx, browser, path):
    page = None
    for pg in ctx.pages:
        if "colab.research.google.com" in pg.url:
            page = pg
            break
    if page is None:
        print("[INFO] no Colab tab â€” opening notebook first")
        cmd_open(ctx, browser, NOTEBOOK_URL)
        for pg in ctx.pages:
            if "colab.research.google.com" in pg.url:
                page = pg
                break
    out = path or "colab_trackb.png"
    page.screenshot(path=out, full_page=False)
    print(f"[OK] screenshot saved: {out}")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tabs"
    if cmd == "tabs":
        sys.exit(with_browser(cmd_tabs))
    if cmd == "open":
        sys.exit(with_browser(cmd_open, sys.argv[2] if len(sys.argv) > 2 else NOTEBOOK_URL))
    if cmd == "probe":
        sys.exit(with_browser(cmd_probe))
    if cmd == "screenshot":
        sys.exit(with_browser(cmd_screenshot, sys.argv[2] if len(sys.argv) > 2 else None))
    print("unknown cmd:", cmd)
    sys.exit(1)


