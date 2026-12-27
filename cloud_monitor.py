"""Single scheduled NVS check, with Telegram notifications and persistent public state."""
import argparse
import json
import os
from pathlib import Path
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from nvs_jsa import fetch, identity, is_jsa, HOME, log, stamp

STATE = Path(__file__).resolve().with_name("seen.json")


def telegram(message):
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        raise RuntimeError("Configure TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in GitHub Actions secrets.")
    data = json.dumps({"chat_id": chat, "text": message[:3900],
                       "link_preview_options": {"is_disabled": True}}).encode()
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
        if result.get("ok") is not True:
            raise RuntimeError("Telegram rejected the message. Check bot and chat settings.")
    except HTTPError as exc:
        raise RuntimeError(f"Telegram returned HTTP {exc.code}. Check your secrets and that you started the bot.") from None
    except (URLError, TimeoutError, ValueError, OSError):
        raise RuntimeError("Telegram connection failed or response was invalid.") from None


def load_state():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    if not isinstance(state.get("seen"), list) or not isinstance(state.get("initialized"), bool):
        raise RuntimeError("Invalid seen.json; refusing to overwrite history.")
    return state


def save(state):
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, STATE)


def describe(item):
    return f"{item['title']}\n{item['url'] or HOME}"


def scan(mode):
    state = load_state()
    known = set(state["seen"])
    try:
        entries = fetch(False)
        if not entries:
            raise RuntimeError("No populated notice list")
    except Exception as exc:
        log(f"CHECK FAILED. Status unknown. {str(exc)[:500]}")
        state["failures"] = state.get("failures", 0) + 1
        save(state)
        if state["failures"] >= 3 and not state.get("failure_alerted", False):
            telegram(f"⚠️ NVS monitor: {state['failures']} consecutive checks failed. "
                     f"Please check the GitHub Actions logs.\n{HOME}")
            state["failure_alerted"] = True
            save(state)
        return 1

    rows = {identity(item): item for item in entries}
    matches = [item for item in rows.values() if is_jsa(item)]
    for item in rows.values():
        log(f"{'[JSA]' if is_jsa(item) else '[Other]'} {describe(item)}")

    if not state["initialized"]:
        telegram(f"✅ NVS monitoring started. Checked {len(rows)} notices. "
                 f"Found {len(matches)} existing JSA matches.\nMode: {mode}\n"
                 f"{stamp()}\n{HOME}")
        for item in matches:
            time.sleep(1.1)
            telegram(f"Existing JSA notice (first successful check)\n\n{describe(item)}")
        state["initialized"] = True
        known.update(rows)
        state["seen"] = sorted(known)
        state["failures"] = 0
        state["failure_alerted"] = False
        save(state)
        return 0

    if state.get("failure_alerted"):
        telegram(f"✅ NVS monitoring recovered.\n{stamp()}\n{HOME}")
        time.sleep(1.1)
    state["failures"] = 0
    state["failure_alerted"] = False
    save(state)
    for key, item in rows.items():
        if key in known:
            continue
        if is_jsa(item) or mode == "all":
            category = "🚨 New JSA notice" if is_jsa(item) else "🔔 New general notice — review for JSA"
            telegram(f"{category}\n\n{describe(item)}\n\nChecked: {stamp()}")
            time.sleep(1.1)
        # Store only after any required message was accepted by Telegram.
        known.add(key)
        state["seen"] = sorted(known)
        save(state)
    log(f"Checked {len(rows)} notices. {len(matches)} JSA matches. Complete.")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test-alert", action="store_true")
    args = parser.parse_args()
    mode = (os.getenv("NOTICE_MODE") or "all").strip().lower()
    if mode not in {"all", "jsa"}:
        log("NOTICE_MODE must be all or jsa.")
        return 1
    try:
        if not all(os.environ.get(k, "").strip() for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")):
            raise RuntimeError("Missing Telegram secrets. Add both to GitHub Actions settings.")
        if args.test_alert:
            telegram("✅ NVS monitor test message. Telegram configuration works.")
            return 0
        return scan(mode)
    except Exception as exc:
        log(f"ERROR: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
