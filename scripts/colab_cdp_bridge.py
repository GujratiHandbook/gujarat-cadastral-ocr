#!/usr/bin/env python3
"""
Track B — Colab control via the user's own Chrome (CDP, no subagents).
Connects to Chrome started with:
  & "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --remote-debugging-port=9223 --user-data-dir="C:\\chrome-debug-9223"

Commands:
  tabs                 list open page tabs
  open [url]           open (or reuse) a tab at url (defaults to NOTEBOOK_URL)
  probe                check login, editor, runtime state, and cell count
  connect [wait_sec]   click Connect only if disconnected and wait for runtime
  screenshot [path]    capture the active Colab tab
  run_all              trigger Runtime -> Run all (or Ctrl+F9)
"""
import os
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

CDP_URL = os.environ.get("CDP_URL", "http://127.0.0.1:9223")
NOTEBOOK_URL = os.environ.get(
    "COLAB_NOTEBOOK_URL",
    "https://colab.research.google.com/drive/1i9ID08X7iUcjalq4p9Z6MjhV5HcfdqlS",
)


def with_browser(fn, *args):
    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            print(f"[CDP FAIL] {type(e).__name__}: {str(e)[:200]}")
            print("Fix: launch Chrome with:")
            print('  & "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" --remote-debugging-port=9223 --user-data-dir="C:\\chrome-debug-9223"')
            return 2
        ctx = browser.contexts[0] if browser.contexts else browser.new_context()
        # NOTE: never call browser.close() — never kill the user's Chrome.
        return fn(ctx, browser, *args)


def find_colab_page(ctx):
    for pg in ctx.pages:
        if "colab.research.google.com/drive/" in pg.url:
            return pg
    for pg in ctx.pages:
        if "colab.research.google.com" in pg.url:
            return pg
    return None


def read_runtime_state(page):
    """Read real Colab runtime status from colab-connect-button (pierces shadow DOM)."""
    js = r"""() => {
      const btn = document.querySelector('colab-connect-button');
      const getDeepText = (root) => {
        if (!root) return '';
        let out = '';
        const walk = (node) => {
          if (!node) return;
          if (node.nodeType === Node.TEXT_NODE) {
            const t = node.textContent.trim();
            if (t) out += ' ' + t;
          } else {
            if (node.shadowRoot) walk(node.shadowRoot);
            if (node.childNodes) node.childNodes.forEach(walk);
          }
        };
        walk(root);
        return out.replace(/\s+/g, ' ').trim();
      };
      const connectText = getDeepText(btn);
      const low = connectText.toLowerCase();
      let state = 'UNKNOWN';
      if (low.includes('connecting') || low.includes('allocating') || low.includes('initializing')) {
        state = 'CONNECTING';
      } else if (low.includes('ram') || low.includes('disk') || low.includes('connected')) {
        state = 'CONNECTED';
      } else if (low.includes('connect')) {
        state = 'DISCONNECTED';
      }
      const cells = document.querySelectorAll('.cell, colab-cell, div.cell').length;
      const codeCells = document.querySelectorAll('.cell.code, div.code').length;
      const outputs = document.querySelectorAll('.output, .output_area, colab-static-output-renderer').length;
      return {
        state,
        connectText: connectText.slice(0, 120),
        cells,
        codeCells,
        outputs,
        hasToolbar: !!document.querySelector('colab-notebook-toolbar, #top-toolbar'),
        hasAvatar: !!document.querySelector('img[alt*="Gmail"], img[alt*="Google Account"], [aria-label*="Google Account"]'),
        footerText: (document.querySelector('colab-status-bar') ? getDeepText(document.querySelector('colab-status-bar')) : '').slice(0, 120),
      };
    }"""
    try:
        return page.evaluate(js)
    except Exception as e:
        return {"state": "ERROR", "connectText": str(e)[:120], "cells": 0, "codeCells": 0, "outputs": 0, "hasToolbar": False, "hasAvatar": False, "footerText": ""}


def cmd_tabs(ctx, browser):
    pages = ctx.pages
    print(f"[OK] connected - {len(pages)} open tab(s)")
    for i, pg in enumerate(pages):
        try:
            print(f"  [{i}] {pg.title()[:70]} | {pg.url[:100]}")
        except Exception:
            print(f"  [{i}] (tab busy)")
    return 0


def cmd_open(ctx, browser, url=None):
    target = url if (url and url.startswith("http")) else NOTEBOOK_URL
    page = find_colab_page(ctx)
    if page is None or (target.split("/drive/")[-1][:20] not in page.url):
        page = page or ctx.new_page()
        page.bring_to_front()
        page.goto(target, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(5000)
    else:
        page.bring_to_front()
    print(f"[OK] tab at: {page.url[:120]}")
    print(f"     title: {page.title()[:90]}")
    return 0


def cmd_probe(ctx, browser):
    page = find_colab_page(ctx)
    if page is None:
        print("[INFO] no Colab tab open - opening notebook now")
        cmd_open(ctx, browser, NOTEBOOK_URL)
        page = find_colab_page(ctx)
        if page is None:
            print("[FAIL] could not open Colab tab")
            return 1
    url = page.url
    title = page.title()
    print(f"[PROBE] url: {url[:120]}")
    print(f"[PROBE] title: {title[:90]}")
    low = (title + " " + url).lower()
    if "accounts.google.com" in url or "signin" in low:
        print("[STATE] NOT LOGGED IN - sign in manually in Chrome")
        return 3
    info = read_runtime_state(page)
    print(
        f"[STATE] runtime={info['state']} | toolbar={info['hasToolbar']} | "
        f"avatar={info['hasAvatar']} | cells={info['cells']} (code={info['codeCells']}) | "
        f"outputs={info['outputs']}"
    )
    print(f"[DETAIL] connect='{info['connectText']}'")
    if info["footerText"]:
        print(f"[FOOTER] '{info['footerText']}'")
    return 0 if info["hasToolbar"] else 1


def cmd_connect(ctx, browser, wait_sec=None):
    timeout = int(wait_sec) if wait_sec else 45
    page = find_colab_page(ctx)
    if page is None:
        print("[FAIL] no Colab tab open")
        return 1
    page.bring_to_front()
    info = read_runtime_state(page)
    print(f"[CONNECT] initial state={info['state']} text='{info['connectText']}'")
    if info["state"] == "CONNECTED":
        print("[OK] already connected")
        return 0
    if info["state"] == "DISCONNECTED":
        btn = page.locator("colab-connect-button")
        if btn.count() > 0:
            btn.first.click()
            print("[CONNECT] clicked colab-connect-button")
    deadline = time.time() + timeout
    while time.time() < deadline:
        page.wait_for_timeout(3000)
        info = read_runtime_state(page)
        print(f"  state={info['state']} text='{info['connectText']}' footer='{info['footerText']}'")
        if info["state"] == "CONNECTED":
            print("[OK] runtime connected")
            return 0
    print(f"[TIMEOUT] runtime still {info['state']} after {timeout}s")
    return 4


def cmd_screenshot(ctx, browser, path=None):
    page = find_colab_page(ctx)
    if page is None:
        print("[FAIL] no Colab tab open")
        return 1
    page.bring_to_front()
    out = Path(path or "colab_trackb.png")
    page.screenshot(path=str(out), full_page=False)
    print(f"[OK] screenshot saved: {out.resolve()} ({out.stat().st_size} B)")
    return 0


def cmd_run_all(ctx, browser):
    page = find_colab_page(ctx)
    if page is None:
        print("[FAIL] no Colab tab open")
        return 1
    page.bring_to_front()
    info = read_runtime_state(page)
    if info["state"] != "CONNECTED":
        print(f"[BLOCKED] runtime is {info['state']}, not CONNECTED. Run 'connect' first.")
        return 4
    # Use Colab's official shortcut Ctrl+F9 (Runtime -> Run all)
    page.keyboard.press("Control+F9")
    page.wait_for_timeout(2000)
    print("[OK] sent Ctrl+F9 (Runtime -> Run all)")
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tabs"
    arg = sys.argv[2] if len(sys.argv) > 2 else None
    handlers = {
        "tabs": (cmd_tabs, ()),
        "open": (cmd_open, (arg,)),
        "probe": (cmd_probe, ()),
        "connect": (cmd_connect, (arg,)),
        "screenshot": (cmd_screenshot, (arg,)),
        "run_all": (cmd_run_all, ()),
    }
    if cmd not in handlers:
        print(f"unknown cmd: {cmd}. valid: {', '.join(handlers)}")
        sys.exit(1)
    fn, fn_args = handlers[cmd]
    sys.exit(with_browser(fn, *fn_args))
