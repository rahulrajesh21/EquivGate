#!/usr/bin/env python3
"""Signs EquivGate Pilot in to a browser-only provider (River), as River Pilot's desktop window does.

    python3 sign_in.py [account]        # default account: river

River's sign-in has no copy-a-code page, and EquivGate Pilot has no window. This does the window's part of the
relayed sign-in: it listens on a free loopback port, asks the daemon for the sign-in page that redirects there
(`sign_in_relay_begin`), opens it in your browser, and hands the daemon only the code and state the redirect
carries (`sign_in_relay_finish`, the code through stdin). The daemon exchanges the code and keeps the tokens in
its own keychain item; nothing is printed or written here. Run it where the daemon runs, with the daemon running.
"""

import json
import os
import subprocess
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
DAEMON = os.environ.get("EQUIVGATE_PILOT", os.path.join(HERE, "dist", "equivgate-pilot-daemon"))
ACCOUNT = sys.argv[1] if len(sys.argv) > 1 else "river"
TIMEOUT = 600


def backend(method: str, *fields: str, stdin: str | None = None) -> object:
    out = subprocess.run([DAEMON, "cli", "--json", "backend", method, *fields], input=stdin, capture_output=True, text=True)
    if out.returncode != 0:
        raise RuntimeError(f"{method}: {out.stderr.strip() or out.stdout.strip()}")
    return json.loads(out.stdout) if out.stdout.strip() else None


class Callback(BaseHTTPRequestHandler):
    result: dict[str, str] | None = None

    def log_message(self, *args: object) -> None:
        pass

    def do_GET(self) -> None:
        query = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query).items()}
        if "state" not in query or not ("code" in query or "error" in query):
            self.send_response(404)
            self.end_headers()
            return
        Callback.result = query
        ok = "code" in query
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        text = "Signed in. You can close this tab." if ok else "Sign-in was not completed. You can close this tab."
        self.wfile.write(f"<!doctype html><title>EquivGate Pilot</title><p>{text}</p>".encode())


def main() -> int:
    status = backend("sign_in_status", f"account={ACCOUNT}")
    if isinstance(status, dict) and status.get("ready"):
        print(f"{ACCOUNT}: already signed in")
        return 0

    server = HTTPServer(("127.0.0.1", 0), Callback)
    server.timeout = TIMEOUT
    port = server.server_address[1]
    url = backend("sign_in_relay_begin", f"account={ACCOUNT}", f"port:={port}")
    if not isinstance(url, str) or not url.startswith("https://"):
        backend("sign_in_cancel", f"account={ACCOUNT}")
        print(f"The daemon returned no https sign-in page: {url!r}")
        return 1

    print(f"Opening the sign-in page in your browser. If it does not open, open this link:\n\n{url}\n")
    webbrowser.open(url)
    while Callback.result is None:
        server.handle_request()  # returns after one request, or after TIMEOUT seconds with none
        if Callback.result is None:
            print("Still waiting for the browser (Ctrl-C to give up)...")
    result = Callback.result
    try:
        if "code" not in result:
            backend("sign_in_relay_fail", f"account={ACCOUNT}", f"state={result['state']}",
                    f"error={result.get('error_description') or result.get('error')}")
            print(f"Sign-in failed: {result.get('error_description') or result.get('error')}")
            return 1
        fields = [f"account={ACCOUNT}", f"state={result['state']}", "code=@-"]
        if result.get("iss"):
            fields.append(f"iss={result['iss']}")
        backend("sign_in_relay_finish", *fields, stdin=result["code"])
    except RuntimeError as error:
        print(error)
        return 1
    status = backend("sign_in_status", f"account={ACCOUNT}")
    signed_in = isinstance(status, dict) and (status.get("ready") or status.get("signedIn"))
    print(f"{ACCOUNT}: {'signed in' if signed_in else 'not signed in'}")
    return 0 if signed_in else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        subprocess.run([DAEMON, "cli", "backend", "sign_in_cancel", f"account={ACCOUNT}"], capture_output=True)
        sys.exit(130)
