"""Print the iOS app's request fingerprint from a mitmproxy capture.

Usage:
    mitmdump -nr <capture file> -q -s tools/ios_fingerprint.py

Prints the values that `ButterflyMXClient` copies from the iOS app (User-Agent,
GraphQL Accept header, Apollo client library, OAuth client ID) next to the ones
the library currently uses, so you can see what to update. It never prints
tokens, passwords or other request bodies.
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse

CLIENT_PY = Path(__file__).resolve().parent.parent / "butterflymx" / "client.py"


def _library_constants() -> dict[str, object]:
    """Read ButterflyMXClient's literal class constants without importing it.

    mitmproxy's bundled Python doesn't have aiohttp, so the package can't be imported here.
    """
    tree = ast.parse(CLIENT_PY.read_text())
    cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "ButterflyMXClient")
    out: dict[str, object] = {}
    for node in cls.body:
        if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name):
            try:
                out[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
    return out


seen: dict[str, Counter[str]] = {
    "USER_AGENT": Counter(),
    "LOGIN_USER_AGENT": Counter(),
    "GRAPHQL_ACCEPT": Counter(),
    "APOLLO_CLIENT_LIBRARY": Counter(),
    "CLIENT_ID": Counter(),
    "REDIRECT_URI": Counter(),
    "Alamofire User-Agent (app version and build)": Counter(),
}


def request(flow) -> None:  # mitmproxy hook
    req = flow.request
    if "butterflymx.com" not in req.pretty_host:
        return
    ua = req.headers.get("user-agent", "")
    if "Alamofire" in ua:
        seen["Alamofire User-Agent (app version and build)"][ua] += 1
    elif "CFNetwork" in ua:
        seen["USER_AGENT"][ua] += 1
    elif "Safari" in ua and req.pretty_host.startswith("accounts."):
        seen["LOGIN_USER_AGENT"][ua] += 1
    if req.path.split("?")[0].endswith("/graphql"):
        seen["GRAPHQL_ACCEPT"][req.headers.get("accept", "")] += 1
        try:
            lib = json.loads(req.get_text() or "{}").get("extensions", {}).get("clientLibrary")
        except ValueError:
            lib = None
        if lib:
            seen["APOLLO_CLIENT_LIBRARY"][json.dumps(lib, sort_keys=True)] += 1
    if req.path.startswith("/oauth/authorize"):
        query = parse_qs(urlparse(req.url).query)
        for key, name in (("client_id", "CLIENT_ID"), ("redirect_uri", "REDIRECT_URI")):
            for value in query.get(key, []):
                seen[name][value] += 1


def done() -> None:  # mitmproxy hook
    lib = _library_constants()
    names = ("USER_AGENT", "LOGIN_USER_AGENT", "GRAPHQL_ACCEPT", "CLIENT_ID", "REDIRECT_URI")
    current = {name: str(lib.get(name)) for name in names}
    current["APOLLO_CLIENT_LIBRARY"] = json.dumps(lib.get("APOLLO_CLIENT_LIBRARY"), sort_keys=True)
    for name, counts in seen.items():
        print(f"\n{name}")
        if not counts:
            print("    (not in capture)")
        for value, n in counts.most_common():
            mark = ""
            if name in current:
                mark = "  [same as library]" if value == current[name] else "  [DIFFERENT]"
            print(f"    {value}  (x{n}){mark}")
        if name in current and counts and current[name] not in counts:
            print(f"    library has: {current[name]}")
