#!/usr/bin/env python3

import os
import signal
import sys
import threading
import webbrowser
from urllib.parse import urlencode

import requests

REDIRECT_URI = "http://localhost:8080/"
GITTER_AUTHORIZE_URL = "https://gitter.im/login/oauth/authorize"
GITTER_TOKEN_URL = "https://gitter.im/login/oauth/token"


def build_authorize_url(client_id: str, redirect_uri: str = REDIRECT_URI) -> str:
    """Build the Gitter OAuth2 authorization URL."""
    init_payload = {
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
    }
    return f"{GITTER_AUTHORIZE_URL}?{urlencode(init_payload)}"


def exchange_code_for_token(
    client_id: str,
    client_secret: str,
    code: str,
    redirect_uri: str = REDIRECT_URI,
) -> dict:
    """Exchange an OAuth2 authorization code for an access token payload."""
    payload = {
        "client_id": client_id,
        "client_secret": client_secret,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "expires_in": 86400 * 365,
    }
    headers = {"Accept": "application/json"}
    response = requests.post(GITTER_TOKEN_URL, data=payload, headers=headers)
    return response.json()


def main() -> None:
    import bottle

    print("Welcome to the gitter oauth 2 authenticator for err.")
    print()
    print("Go to https://developer.gitter.im/apps.")
    print("For `Name` any name: errbot, err....")
    print(f"For `Redirect URL` copy paste: {REDIRECT_URI}")
    print("The site will give you back the necessary information.")
    print()

    client_id = input("Enter the OAUTH KEY:")
    client_secret = input("Enter the OAUTH SECRET:")

    app = bottle.Bottle()

    @app.route("/")
    def oauth_callback():
        code = bottle.request.query.code
        print(f"Receive code {code} from gitter")
        content = exchange_code_for_token(client_id, client_secret, code)
        if "error" in content:
            print("There has been a problem, gitter responded:")
            print(content.get("error_description", content["error"]))
            sys.exit(-1)
        token = content["access_token"]
        print(f"Full response (debug purposes): {content!r}")
        print()
        print()
        print(f"You need to put:\n'token': '{token}'\nin your BOT_IDENTITY section of your config.py.")
        threading.Timer(3.0, lambda: os.kill(os.getpid(), signal.SIGTERM)).start()
        return (
            "<html><body>You need to put:<br/>"
            f"'token': '{token}'<br/>"
            "in your BOT_IDENTITY section of your config.py.</body></html>"
        )

    url = build_authorize_url(client_id)
    print(
        f"Now point your browser to:\n{url}\n"
        "to authorize Err to use gitter. I'll try to spawn your browser locally if possible."
    )
    webbrowser.open_new_tab(url)
    bottle.run(app, host="localhost", port=8080)


if __name__ == "__main__":
    main()
