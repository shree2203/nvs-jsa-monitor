"""Watch NVS Important Notices. Python 3.10+, Playwright and lxml. See README.md."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlsplit, urlunsplit

from lxml import html
from playwright.sync_api import sync_playwright

HOME = "https://navodaya.gov.in/nvs/"
HERE = Path(__file__).resolve().parent
IST = timezone(timedelta(hours=5, minutes=30))
JSA = re.compile(
    r"(?<![a-z])(?:j[.\s-]*s[.\s-]*a|"
    r"(?:junior|jr)\.?[\s-]*(?:secretariat|secretarial|sectt?|secretariate)"
    r"\.?[\s-]*(?:assistant|asstt?|ast)s?)(?![a-z])"
    r"|कनिष्ठ\s*सचिवालय\s*सहायक|जे[.\s-]*एस[.\s-]*ए"
    r"|जूनियर\s*सेक्रेटेरिएट\s*असिस्टेंट",
    re.I,
)


def clean(value: str) -> str:
    value = unicodedata.normalize("NFKC", value)
    value = re.sub(r"[\u200b-\u200f\ufeff]", "", value)
    return " ".join(value.split())


def is_jsa(item: dict) -> bool:
    label = clean(item["title"] + " " + unquote(item["url"]))
    return bool(JSA.search(re.sub(r"[_–—/]+", " ", label)))


def identity(item: dict) -> str:
    """Ignore spacing, case, fragments and common tracking/cache parameters."""
    parsed = urlsplit(item["url"])
    query = sorted((k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
                   if k.lower() not in {"_", "ts", "timestamp", "cachebust", "fbclid"}
                   and not k.lower().startswith(("utm_", "x-amz-")))
    link = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))
    key = clean(item["title"]).casefold() + "\n" + link
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def stamp() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")


def log(message: str) -> None:
    print(f"[{stamp()}] {message}", flush=True)


# Read the rendered popup, keeping the parser independent of browser I/O.
HEADING = re.compile(r"(?:important notices?|महत्वपूर्ण (?:सूचनाएं|सूचनाएँ|सूचनायें|सूचना))\s*[:：]?", re.I)
IGNORE = re.compile(
    r"^(?:click (?:on )?the links? below|red\s*:|blue\s*:|external link|pdf document|"
    r"loading\b|please wait|no (?:data|notices?|records?)|unable to|failed to|"
    r"something went wrong|error\b|close\b|ok$|dismiss\b|नीचे दिए|लाल\s*:|नीला\s*:)", re.I)
ACTION = re.compile(r"(?:view|open|download|pdf|read more|click here)(?: pdf)?", re.I)
BLOCKS = {"div", "section", "article", "li", "ul", "ol", "p", "table", "tr", "td",
          "a", "button", "header", "footer", "h1", "h2", "h3", "h4", "h5", "h6"}


def label(node) -> str:
    return clean(" ".join(node.itertext()))


def dialog(node) -> bool:
    return node.tag == "dialog" or node.get("role") == "dialog" or node.get("aria-modal") == "true"


def link(node, base: str) -> str:
    for el in node.iter():
        raw = (el.get("href") or el.get("data-url") or el.get("data-href") or "").strip()
        if raw and not raw.startswith("#"):
            url = urljoin(base, raw)
            if urlsplit(url).scheme in {"http", "https"}:
                return url
    return ""


def rows_in(box, base: str) -> list[dict]:
    rows = []

    def visit(node):
        if not isinstance(node.tag, str) or node.tag in {"nav", "footer"}:
            return
        text = label(node) or clean(node.get("aria-label") or node.get("title") or "")
        action = (node.tag in {"a", "button"} or node.get("role") in {"button", "link"}
                  or node.get("data-url") or node.get("data-href"))
        children = [child for child in node if isinstance(child.tag, str)]
        blocks = [child for child in children if child.tag in BLOCKS or child.get("role") in {"link", "button"}]
        # A notice may be a clickable div, a heading beside a PDF icon, or plain text.
        unit = action or node.tag in {"li", "p", "tr"} or not blocks
        if unit:
            if not text or HEADING.fullmatch(text) or IGNORE.match(text) or ACTION.fullmatch(text):
                return
            if not any(c.isalpha() for c in text):
                return
            url = link(node, base)
            if len(text) >= 10 or is_jsa({"title": text, "url": url}) or (url and len(text) >= 3):
                rows.append({"title": text, "url": url})
        else:
            for child in children:
                visit(child)
            # Some clickable containers put the text directly beside a block icon.
            for part in [node.text, *(child.tail for child in children)]:
                title = clean(part or "")
                if title and not HEADING.fullmatch(title) and not IGNORE.match(title) and (
                    len(title) >= 15 or JSA.search(title)
                ):
                    rows.append({"title": title, "url": ""})

    visit(box)
    return rows


def parse_board(markup: str, base=HOME) -> list[dict]:
    """Find the smallest populated container around Important Notices."""
    if not markup.strip():
        return []
    root = html.document_fromstring(markup)
    for element in root.xpath("//script|//style|//noscript|//template|//svg|//*[@hidden]"):
        element.drop_tree()
    for element in root.xpath("//*[@style]"):
        if re.search(r"(?:display\s*:\s*none|visibility\s*:\s*hidden)\b", element.get("style"), re.I):
            element.drop_tree()
    headings = root.xpath("//h1|//h2|//h3|//h4|//h5|//h6|//strong|//span|//b|//p|//div|//*[@role='heading']")
    for heading in headings:
        if len(heading) > 5 or not HEADING.fullmatch(clean(heading.text_content())):
            continue
        for box in heading.iterancestors():
            if box.tag in {"body", "html", "nav"}:
                break
            if not dialog(box) and box.xpath(".//nav|.//main|.//*[@role='navigation']"):
                break
            entries = rows_in(box, base)
            if entries:
                return list({identity(row): row for row in entries}.values())
            if dialog(box):
                break
    return []


def read_board(page, timeout=40.0) -> list[dict]:
    deadline = time.monotonic() + timeout
    previous, stable_since = [], time.monotonic()
    while time.monotonic() < deadline:
        current = parse_board(page.content(), page.url)
        if current != previous:
            previous, stable_since = current, time.monotonic()
        elif current and time.monotonic() - stable_since >= 2:
            return current
        page.wait_for_timeout(500)
    raise RuntimeError("Could not confirm a populated Important Notices popup. "
                       "Try --once --show --list and check the page layout or connection.")


def fetch(show: bool = False) -> list[dict]:
    from urllib.request import Request, urlopen

    base = "https://navodaya.gov.in"
    relay = os.getenv("NVS_RELAY_URL", "").strip()
    key = os.getenv("NVS_RELAY_KEY", "").strip()
    if not relay or not key:
        raise RuntimeError("Configure NVS_RELAY_URL and NVS_RELAY_KEY in GitHub Actions secrets.")
    parsed = urlsplit(relay)
    if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
        raise RuntimeError("NVS_RELAY_URL must be an HTTPS endpoint without a query or fragment.")
    notices = []
    page_number = 1

    while True:
        query = urlencode({"page": page_number})
        request = Request(
            relay + "?" + query,
            headers={
                "Accept": "application/json",
                "Authorization": "Bearer " + key,
                "User-Agent": "NVS-JSA-Monitor/1.0"
            }
        )

        log(f"Fetching NVS notices via Cloudflare relay, page {page_number}")

        with urlopen(request, timeout=60) as response:
            log(f"Relay returned HTTP {response.status}")
            payload = json.load(response)

        if payload.get("success") is not True:
            raise RuntimeError("NVS API returned an unsuccessful response.")

        data = payload["data"]
        items = data["items"]
        meta = data["meta"]

        if not isinstance(items, list) or not items:
            raise RuntimeError("NVS API returned an empty or invalid notice list.")

        for item in items:
            english = (item.get("title_english") or "").strip()
            hindi = (item.get("title_hindi") or "").strip()
            title = english or hindi

            raw_url = (
                item.get("external_url")
                if item.get("source_type") == "EXTERNAL"
                else item.get("download_url") or item.get("hindi_download_url")
            )
            url = urljoin(base, raw_url) if raw_url else HOME
            if not title or urlsplit(url).scheme not in {"http", "https"}:
                raise RuntimeError("Invalid notice title or link.")

            if hindi and not is_jsa({"title": title, "url": url}):
                if is_jsa({"title": hindi, "url": url}):
                    title = f"{title} | {hindi}"

            notices.append({"title": title, "url": url})

        if meta["hasNextPage"] is False:
            break
        if meta["hasNextPage"] is not True or page_number >= 20:
            raise RuntimeError("NVS API pagination could not be completed.")
        page_number += 1

    log(f"Retrieved {len(notices)} notices from NVS API")
    return notices


def popup(title: str, body: str, wait: bool) -> None:
    """A Windows message box. The regular watcher continues while it is open."""
    if sys.platform != "win32":
        return
    import ctypes
    import winsound

    def display():
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        ctypes.windll.user32.MessageBoxW(0, body[:1800], title, 0x40 | 0x10000)

    if wait:
        display()
    else:
        threading.Thread(target=display, daemon=True).start()


def record(items: list[dict], folder: Path, watch_all=False, show_list=False) -> list[dict]:
    """Save only successful checks. First sighting is a baseline, including after restarts."""
    if not items:
        raise ValueError("Empty notice list. Check failed.")
    state_file = folder / "seen.json"
    first = not state_file.exists()
    seen = {} if first else json.loads(state_file.read_text(encoding="utf-8"))
    if not isinstance(seen, dict):
        raise ValueError("Invalid seen.json. Restore the saved state or rename it to start over.")
    rows = {identity(item): item for item in items}
    matches = [item for item in rows.values() if is_jsa(item)]
    fresh = [item for key, item in rows.items() if key not in seen
             and (watch_all or is_jsa(item))]
    if show_list or first:
        for item in rows.values():
            tag = "JSA" if is_jsa(item) else "other"
            print(f"  [{tag}] {item['title']}\n        {item['url'] or HOME}", flush=True)
    if first:
        fresh = []
    if fresh:
        with (folder / "alerts.txt").open("a", encoding="utf-8") as history:
            for item in fresh:
                tag = "JSA" if is_jsa(item) else "General"
                message = f"[{stamp()}] {tag} | {item['title']}\n{item['url'] or HOME}\n"
                history.write(message + "\n")
                print(message, flush=True)
    for key, item in rows.items():
        seen.setdefault(key, {**item, "first_seen": stamp()})
    temporary = state_file.with_suffix(".tmp")
    temporary.write_text(json.dumps(seen, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temporary, state_file)
    if first:
        log(f"Baseline saved for {len(rows)} entries. {len(matches)} existing JSA match(es). "
            "Only future changes will trigger alerts.")
    else:
        log(f"Checked {len(rows)} entries. {len(matches)} JSA match(es) on the board. "
            f"{len(fresh)} new or updated match(es) for your filter.")
    return fresh


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--minutes", type=int, default=30, help="Interval in minutes (default 30, min 5)")
    parser.add_argument("--once", action="store_true", help="Check once and exit")
    parser.add_argument("--list", action="store_true", help="Print all detected notice titles and links")
    parser.add_argument("--show", action="store_true", help="Show Chromium during the check")
    parser.add_argument("--all-notices", action="store_true", help="Alert on every new notice, including generic titles")
    parser.add_argument("--no-popup", action="store_true", help="Use console and log only")
    parser.add_argument("--test-alert", action="store_true", help="Test alerts without opening NVS or saving state")
    args = parser.parse_args()
    if args.minutes < 5:
        parser.error("Use --minutes 5 or higher.")
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(errors="replace")
    if args.test_alert:
        log("TEST ONLY | NVS alert check. No site request was made.")
        if not args.no_popup:
            popup("NVS monitor test", "Test successful. This is a sample alert.", wait=True)
        return 0
    mode = "all notices" if args.all_notices else "JSA titles and links"
    log(f"Watching {HOME} | {mode} | {'one check' if args.once else f'every {args.minutes} minutes'}")
    failures = 0
    while True:
        try:
            entries = fetch(args.show)
            fresh = record(entries, HERE, args.all_notices, args.list)
            if fresh and not args.no_popup:
                body = "\n\n".join(item["title"] for item in fresh)
                popup("NVS | New or updated notice", "See alerts.txt for links.\n\n" + body, args.once)
            failures = 0
        except Exception as error:
            failures += 1
            log(f"CHECK FAILED | Status unknown. {error}")
            if failures == 3 and not args.no_popup:
                popup("NVS monitor | Check failed", "Three checks failed in a row. Check the terminal.", False)
        if args.once:
            return int(failures > 0)
        delay = min(240, args.minutes * 2 ** min(max(failures - 1, 0), 3)) if failures else args.minutes
        delay = max(delay, args.minutes)
        log(f"Next check in {delay} minutes. Press Ctrl+C to stop.")
        time.sleep(delay * 60)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nStopped.")
