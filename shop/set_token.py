"""Save your Square token in one step, straight from the clipboard.

1. In Square Developer Console → your app → Credentials, click the copy icon
   next to the access token.
2. Run:  python -m shop.set_token

It checks whether the token is a Sandbox (test) or Production (real shop)
token and saves it in the private .env file. The token is never printed.
"""
import re
import subprocess
import sys
import urllib.error
import urllib.request

from shop.config import ENV_PATH, save_env, ssl_context

SERVERS = {
    "sandbox": "https://connect.squareupsandbox.com/v2/locations",
    "production": "https://connect.squareup.com/v2/locations",
}


def read_clipboard() -> str:
    try:
        raw = subprocess.run(["pbpaste"], capture_output=True, text=True, check=True).stdout
    except (FileNotFoundError, subprocess.CalledProcessError):
        raw = input("Paste the token here and press Enter: ")
    return re.sub(r"[^A-Za-z0-9_-]", "", raw)


def works_on(token: str, url: str) -> bool:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}", "Square-Version": "2026-08-19"})
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl_context()):
            return True
    except urllib.error.HTTPError:
        return False
    except urllib.error.URLError as e:
        sys.exit(f"❌ No internet connection to Square ({e.reason}). Check Wi-Fi and try again.")


def main():
    token = read_clipboard()
    if not token.startswith("EAAA") or len(token) < 40:
        sys.exit(
            "❌ The clipboard doesn't hold a Square token.\n"
            "   In Square → Credentials, click the copy icon next to the Access token, then run this again."
        )
    if works_on(token, SERVERS["sandbox"]):
        save_env({"SQUARE_ACCESS_TOKEN": token, "SQUARE_ENV": "sandbox"})
        print("✅ Sandbox (test) token saved. Next:  python -m shop.connectors.square_seed")
    elif works_on(token, SERVERS["production"]):
        sys.exit(
            "⚠️  This is a PRODUCTION token (your real Square account). Not saved.\n"
            "   In Square → Credentials, click 'Sandbox' at the top, copy the Sandbox Access token,\n"
            "   then run this again."
        )
    else:
        sys.exit(
            "❌ Square rejected this token (expired or replaced).\n"
            "   Copy the current token again from Square → Credentials (Sandbox), then run this again."
        )


if __name__ == "__main__":
    main()
