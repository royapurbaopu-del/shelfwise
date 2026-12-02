"""Send the daily summary to the owner's phone via Telegram.

Why Telegram: free, no business approval needed, works on any phone.
(WhatsApp needs a verified Meta Business account and a paid number.)

Setup once (≈3 min):
    python -m shop.notify --setup          # saves the bot token + your chat id in .env
Send now:
    python -m shop.notify                  # sync (if Square is set up), then send
    python -m shop.notify --dry-run        # just print the message
Every morning automatically (Mac):
    python -m shop.notify --schedule 07:30
    python -m shop.notify --unschedule
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import plistlib
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from shop import config  # loads .env
from shop.config import save_env, ssl_context

API = "https://api.telegram.org/bot{token}/{method}"
PROJECT_DIR = Path(__file__).resolve().parent.parent
LAUNCH_LABEL = "com.shelfwise.dailymessage"
PLIST_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_LABEL}.plist"
LOG_PATH = PROJECT_DIR / "data" / "notify.log"


class NotifyError(RuntimeError):
    pass


# --------------------------------------------------------------------------- Telegram
def _telegram(token: str, method: str, params: dict | None = None) -> dict:
    data = urllib.parse.urlencode(params or {}).encode()
    req = urllib.request.Request(API.format(token=token, method=method), data=data)
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl_context()) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as e:
        detail = json.loads(e.read() or b"{}").get("description", "")
        raise NotifyError(f"Telegram {e.code}: {detail}") from None
    except urllib.error.URLError as e:
        raise NotifyError(f"No internet connection to Telegram ({e.reason})") from None


def send_telegram(text: str, token: str | None = None, chat_id: str | None = None) -> None:
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        raise NotifyError("Telegram is not set up. Run: python -m shop.notify --setup")
    try:
        # *bold* formatting; a product name with a stray * or _ can break it…
        _telegram(token, "sendMessage", {"chat_id": chat_id, "text": text, "parse_mode": "Markdown"})
    except NotifyError as e:
        if "parse" not in str(e).lower():
            raise
        # …so fall back to plain text rather than not sending at all
        _telegram(token, "sendMessage", {"chat_id": chat_id, "text": text.replace("*", "")})


def find_chat_id(token: str) -> str | None:
    """The chat id of the last person who messaged the bot."""
    updates = _telegram(token, "getUpdates").get("result", [])
    for u in reversed(updates):
        chat = (u.get("message") or {}).get("chat")
        if chat:
            return str(chat["id"])
    return None


# --------------------------------------------------------------------------- build the message
def build_message(sync_first: bool = True) -> str:
    from shop import analytics, db
    from shop.batches import recompute_batches

    con = db.connect()
    if sync_first and os.environ.get("SQUARE_ACCESS_TOKEN"):
        from shop.connectors.square import SquareError, sync

        try:
            sync(con, days=3)
        except SquareError as e:  # still send yesterday's data rather than nothing
            print(f"⚠️  Square sync failed, sending last saved data: {e}")
    recompute_batches(con)
    return analytics.daily_summary(con)


# --------------------------------------------------------------------------- setup + schedule
def setup() -> None:
    print("1. In Telegram, open a chat with @BotFather and send:  /newbot")
    print("2. Pick a name (e.g. 'My Shop ShelfWise'). BotFather replies with a token like 123456:ABC-…")
    token = getpass.getpass("3. Paste the token here (hidden) and press Enter: ").strip()
    try:
        me = _telegram(token, "getMe")["result"]
    except NotifyError:
        sys.exit("❌ Telegram rejected that token. Copy it again from BotFather and retry.")
    print(f"\n4. Now open t.me/{me['username']} on the owner's phone, press START and send 'hi'.")
    input("   Then press Enter here… ")
    chat_id = find_chat_id(token)
    if not chat_id:
        sys.exit("❌ No message found yet. Send 'hi' to the bot, then run --setup again.")
    save_env({"TELEGRAM_BOT_TOKEN": token, "TELEGRAM_CHAT_ID": chat_id})
    send_telegram("✅ ShelfWise is connected. You'll get the shop summary here.", token, chat_id)
    print("✅ Saved and test message sent. Next:  python -m shop.notify --schedule 07:30")


def schedule(hhmm: str) -> None:
    """Install a macOS LaunchAgent. If the Mac is asleep at that time, it runs on wake."""
    try:
        hour, minute = (int(x) for x in hhmm.split(":"))
        assert 0 <= hour < 24 and 0 <= minute < 60
    except (ValueError, AssertionError):
        sys.exit("❌ Use 24-hour time, e.g. --schedule 07:30")
    if sys.platform != "darwin":
        sys.exit(f"Add this line with `crontab -e`:\n{minute} {hour} * * * cd {PROJECT_DIR} && {sys.executable} -m shop.notify")
    PLIST_PATH.parent.mkdir(parents=True, exist_ok=True)
    plist = {
        "Label": LAUNCH_LABEL,
        # Retry up to 3 times, 1 minute apart: right after the Mac wakes, Wi-Fi or
        # even Python's start-up can fail once. Stops as soon as one send works.
        "ProgramArguments": [
            "/bin/sh", "-c",
            f'for i in 1 2 3; do "{sys.executable}" -m shop.notify && exit 0; sleep 60; done; exit 1',
        ],
        "WorkingDirectory": str(PROJECT_DIR),
        "StartCalendarInterval": {"Hour": hour, "Minute": minute},
        "StandardOutPath": str(LOG_PATH),
        "StandardErrorPath": str(LOG_PATH),
    }
    subprocess.run(["launchctl", "unload", str(PLIST_PATH)], capture_output=True)
    PLIST_PATH.write_bytes(plistlib.dumps(plist))
    subprocess.run(["launchctl", "load", str(PLIST_PATH)], check=True)
    print(f"✅ Daily message scheduled at {hour:02d}:{minute:02d}. Log: {LOG_PATH}")


def unschedule() -> None:
    if PLIST_PATH.exists():
        subprocess.run(["launchctl", "unload", str(PLIST_PATH)], capture_output=True)
        PLIST_PATH.unlink()
    print("✅ Daily message stopped.")


def main():
    ap = argparse.ArgumentParser(description="Send the ShelfWise daily summary to Telegram.")
    ap.add_argument("--setup", action="store_true", help="connect a Telegram bot (once)")
    ap.add_argument("--dry-run", action="store_true", help="print the message, don't send")
    ap.add_argument("--no-sync", action="store_true", help="don't pull from Square first")
    ap.add_argument("--schedule", metavar="HH:MM", help="send automatically every day at this time")
    ap.add_argument("--unschedule", action="store_true", help="stop the daily send")
    args = ap.parse_args()

    if args.setup:
        return setup()
    if args.schedule:
        return schedule(args.schedule)
    if args.unschedule:
        return unschedule()

    text = build_message(sync_first=not args.no_sync)
    if args.dry_run:
        print(text)
        return
    try:
        send_telegram(text)
    except NotifyError as e:
        sys.exit(f"❌ {e}")
    print("✅ Daily message sent.")


if __name__ == "__main__":
    main()
