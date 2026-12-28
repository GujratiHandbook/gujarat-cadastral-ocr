#!/usr/bin/env python3
"""Human-in-the-Loop AnyROR CDP Recorder & Auto-Walk Collector (Zero CAPTCHA Bypass).

Attaches to your real visible Chrome window via Remote Debugging (http://127.0.0.1:9222).
- NEVER solves, reads, waits out, or bypasses CAPTCHAs.
- Whenever a CAPTCHA or login/error gate appears, it BEEPS and PAUSES so YOU solve it
  directly in Chrome, then press ENTER to resume.
- Mode 'r' (Learn): You open 2-3 entries; each ENTER captures the document element cleanly
  and learns the entry-table link pattern into `talati_archive/anyror_learned_flow.json`.
- Mode 'a' (Auto-Walk): Iterates through mutation/7-12 links on the current list page,
  auto-capturing each document into `talati_archive/<era>/<village>/`, running Stage-0 +
  word/akshar cropping, navigating back, and pausing ONLY when CAPTCHA or stall occurs.
"""
import hashlib
import io
import json
import os
import re
import sys
import time
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
sys.path.insert(0, os.path.join(ROOT, "tools"))

from PIL import Image
from playwright.sync_api import Page, sync_playwright

import anyror_manual_assist_collector as base_col

CDP_URL = "http://127.0.0.1:9222"
FLOW_PATH = os.path.join(base_col.ARCHIVE_ROOT, "anyror_learned_flow.json")

CAPTCHA_JS = """() => {
  const txt = (document.body && document.body.innerText || '').toLowerCase();
  const hasWord = txt.includes('captcha') || txt.includes('enter code') || txt.includes('કેપ્ચા');
  const hasInp = !!document.querySelector(
    'input[id*="captcha" i], input[name*="captcha" i], img[src*="captcha" i], img[id*="captcha" i], .g-recaptcha, iframe[src*="recaptcha"]'
  );
  return hasInp || (hasWord && !!document.querySelector('input[type="text"]'));
}"""

LIST_LINKS_JS = """() => {
  const links = Array.from(document.querySelectorAll('a, button, input[type="button"], input[type="submit"]'));
  return links
    .map((el, i) => ({
      i,
      tag: el.tagName.toLowerCase(),
      text: (el.innerText || el.value || '').trim().replace(/\\s+/g, ' ').slice(0, 80),
      href: el.getAttribute('href') || '',
      onclick: el.getAttribute('onclick') || '',
      id: el.id || '',
    }))
    .filter(x => x.text || x.href.includes('javascript') || x.onclick);
}"""


def beep() -> None:
    print("\a", end="", flush=True)


def pick_anyror_page(browser) -> Optional[Page]:
    pages: List[Page] = []
    for ctx in browser.contexts:
        for p in ctx.pages:
            pages.append(p)
    if not pages:
        return None
    for p in pages:
        if "anyror" in (p.url or "").lower() or "gujarat.gov" in (p.url or "").lower():
            return p
    return pages[-1]


def has_captcha(page: Page) -> bool:
    try:
        return bool(page.evaluate(CAPTCHA_JS))
    except Exception:
        return False


def wait_for_human_if_captcha(page: Page) -> str:
    if not has_captcha(page):
        return "ok"
    beep()
    print("\n  [CAPTCHA PAUSE] CAPTCHA detected in Chrome!")
    print("  -> Chrome ma CAPTCHA tame jate bharo & page khulva dyo.")
    ans = input("  -> Pachi ENTER dabavo (s=skip, q=quit): ").strip().lower()
    if ans in ("s", "q"):
        return ans
    return "ok"


def capture_best_document_png(page: Page) -> bytes:
    """Prefer main document container/table/image; fallback to viewport full-page."""
    selectors = [
        "div#divPrint",
        "div#ContentPlaceHolder1_pnlResult",
        "div#printArea",
        "table#GridView1",
        "form table",
        "main",
    ]
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                box = loc.bounding_box()
                if box and box["width"] >= 280 and box["height"] >= 180:
                    return loc.screenshot(timeout=15000)
        except Exception:
            continue
    return page.screenshot(full_page=True, timeout=20000)


def ingest_page(page: Page, era: str, village: str, label: str, idx: dict, seen: set) -> bool:
    png_bytes = capture_best_document_png(page)
    img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    sha = hashlib.sha256(img.tobytes()).hexdigest()
    if sha in seen:
        print(f"  [SKIP] Duplicate document already saved: {label}")
        return False
    base_col.ingest_image(img, era, village, label, idx, sha)
    seen.add(sha)
    return True


def record_mode(page: Page, era: str, village: str, idx: dict, seen: set) -> None:
    print("\n[LEARN / RECORD MODE]")
    print("  1. Chrome ma 2-3 nondh / 7-12 ek-ek open karo.")
    print("  2. Dar vakhte nondh screen par khule etle ahi label lakhi ENTER dabavo.")
    print("  3. Capture + crop auto thay jase & URL pattern save thay jase. ('q' = finish learn)")
    flow = {"samples": [], "list_url": page.url}
    while True:
        cmd = input(f"\n[LEARN | saved={len(flow['samples'])}] Label/ENTER (q=stop): ").strip()
        if cmd.lower() == "q":
            break
        if wait_for_human_if_captcha(page) == "q":
            break
        lbl = cmd or f"learn_{len(flow['samples']) + 1}"
        ok = ingest_page(page, era, village, lbl, idx, seen)
        flow["samples"].append({"url": page.url, "label": lbl, "saved": ok})
    os.makedirs(base_col.ARCHIVE_ROOT, exist_ok=True)
    with open(FLOW_PATH, "w", encoding="utf-8") as f:
        json.dump(flow, f, ensure_ascii=False, indent=2)
    print(f"  [LEARNED] Saved flow ({len(flow['samples'])} samples) -> {FLOW_PATH}")


def auto_walk_mode(page: Page, era: str, village: str, idx: dict, seen: set) -> None:
    print("\n[AUTO-WALK MODE — Human CAPTCHA Gate Active]")
    print("  Chrome ma e page open rakho jya badhi Nondh / Mutation links (table) dekhay che.")
    kw = input("  Filter keyword for link text (e.g. 'View' / 'જુઓ' / number regex, blank=all table links): ").strip()
    links = page.evaluate(LIST_LINKS_JS)
    matched = []
    for ln in links:
        txt = ln["text"]
        if kw:
            if kw.lower() in txt.lower() or re.search(kw, txt, re.I):
                matched.append(ln)
        elif re.match(r"^\d+(/[\d]+)?$", txt) or any(w in txt.lower() for w in ("view", "open", "જુઓ", "નં.", "નોંધ")):
            matched.append(ln)

    print(f"  Found {len(matched)} candidate mutation/entry links.")
    if not matched:
        print("  Preview of first 12 links on page:")
        for ln in links[:12]:
            print(f"    [{ln['i']}] {ln['tag']}: '{ln['text']}'")
        print("  Tip: Re-run 'a' with a matching keyword from above.")
        return

    for pos, ln in enumerate(matched, 1):
        print(f"\n[{pos}/{len(matched)}] Opening '{ln['text']}' ...")
        try:
            list_url = page.url
            page.evaluate(
                """(idx) => {
                  const all = Array.from(document.querySelectorAll('a, button, input[type="button"], input[type="submit"]'));
                  const el = all[idx];
                  if (el) el.click();
                }""",
                ln["i"],
            )
            page.wait_for_load_state("domcontentloaded", timeout=12000)
            time.sleep(0.9)
        except Exception as e:
            beep()
            print(f"  [STALL] Click/load issue: {e}")
            ans = input("  Chrome ma check karo, pachi ENTER (s=skip, q=quit): ").strip().lower()
            if ans == "q":
                break
            if ans == "s":
                continue

        gate = wait_for_human_if_captcha(page)
        if gate == "q":
            break
        if gate == "s":
            continue

        lbl = re.sub(r"[^a-zA-Z0-9_-]+", "_", ln["text"])[:32] or f"row_{pos}"
        ingest_page(page, era, village, f"auto_{pos:03d}_{lbl}", idx, seen)

        # Go back to list page cleanly
        try:
            if page.url != list_url:
                page.go_back(wait_until="domcontentloaded", timeout=10000)
                time.sleep(0.6)
        except Exception:
            beep()
            ans = input("  Back page nathi aavyu — Chrome ma list page open kari ENTER (q=quit): ").strip().lower()
            if ans == "q":
                break


def main() -> int:
    print("=" * 64)
    print("  ANYROR CDP RECORDER & AUTO-WALK BOT (Zero CAPTCHA Bypass)")
    print("=" * 64)
    era = input("Era/Year folder (default 1971_1975): ").strip() or "1971_1975"
    village = input("Village/Taluka tag (default ujalvav): ").strip().lower() or "ujalvav"
    idx = base_col.load_index()
    seen = set(idx.get("seen_sha", []))

    with sync_playwright() as p:
        try:
            browser = p.chromium.connect_over_cdp(CDP_URL)
        except Exception as e:
            print(f"\n[ERR] Chrome CDP {CDP_URL} reachable nathi: {e}")
            print("  Chrome ma chrome://inspect/#remote-debugging ON karo, pachi fari .bat chalavo.")
            return 1

        page = pick_anyror_page(browser)
        if not page:
            print("[ERR] Koi Chrome tab open nathi.")
            return 1
        print(f"CONNECTED TAB: {page.url}\n")

        while True:
            mode = input("Mode choose karo — r=Learn(2-3 demo), a=Auto-Walk, s=Single Capture, q=Quit: ").strip().lower()
            if mode == "q":
                print("Done! Index:", base_col.INDEX_PATH)
                break
            elif mode == "r":
                record_mode(page, era, village, idx, seen)
            elif mode == "a":
                auto_walk_mode(page, era, village, idx, seen)
            elif mode == "s":
                if wait_for_human_if_captcha(page) != "q":
                    lbl = input("Label (optional): ").strip() or "single"
                    ingest_page(page, era, village, lbl, idx, seen)
            else:
                print("  Valid options: r / a / s / q")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
