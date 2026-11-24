"""Give the interface Dropbox web API credentials (paths.DROPBOX_TOKEN_FILE).

    python dev/dropbox_auth.py

For a Dropbox app (dropbox.com/developers/apps: Scoped access, Full Dropbox,
permissions account_info.read + files.metadata.read + files.content.read): asks for its app key and
secret, opens the page where you allow it, takes the code that page shows,
swaps it for a refresh token (never expires) and writes {"app_key",
"app_secret", "refresh_token"} to the token file. Then checks both things the
interface asks of the API: the account's space, and listing the Dropbox content
folder. Nothing secret is printed.
"""

import getpass
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

sys.path.insert(0, os.getcwd())

import paths  # noqa: E402

DROPBOX_ROOT = paths.HOME / "cloud/Proton Drive"


def _post(url: str, data: bytes, headers: dict | None = None) -> dict:
    req = urllib.request.Request(url, data, method="POST", headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit(f"Dropbox refused: {e.read().decode(errors='replace')[:500]}")


def _api(token: str, endpoint: str, body) -> dict:
    return _post(f"https://api.dropboxapi.com/2/{endpoint}", json.dumps(body).encode(),
                 {"Authorization": f"Bearer {token}", "Content-Type": "application/json"})


def main():
    app_key = input("App key: ").strip()
    app_secret = getpass.getpass("App secret (not shown): ").strip()
    url = "https://www.dropbox.com/oauth2/authorize?" + urllib.parse.urlencode(
        {"client_id": app_key, "response_type": "code", "token_access_type": "offline"})
    print(f"\nAllow the app on this page (opening it in your browser):\n{url}\n")
    webbrowser.open(url)
    code = input("Code shown after Allow: ").strip()

    tokens = _post("https://api.dropboxapi.com/oauth2/token", urllib.parse.urlencode(
        {"code": code, "grant_type": "authorization_code", "client_id": app_key,
         "client_secret": app_secret}).encode())
    if "refresh_token" not in tokens:
        sys.exit("No refresh token in Dropbox's answer (was token_access_type=offline dropped?)")

    target = paths.DROPBOX_TOKEN_FILE
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump({"app_key": app_key, "app_secret": app_secret, "refresh_token": tokens["refresh_token"]}, f)
    tmp.replace(target)
    print(f"\nWritten: {target}")

    token = tokens["access_token"]
    space = _api(token, "users/get_space_usage", None)
    print(f"Account space: OK ({space['used'] / 1e9:.1f} GB used)")
    content = "/" + str(Path(paths.DROPBOX_CONTENT).relative_to(DROPBOX_ROOT))
    listing = _api(token, "files/list_folder", {"path": content})
    print(f"Listing {content}: OK ({len(listing['entries'])} entries)")


if __name__ == "__main__":
    main()
