"""Browse a Text-Fabric corpus in Leaf. Run inside a Rex pane using Core's Python."""

import argparse
import json
import secrets
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread
from uuid import UUID

from make_tf_fixture import make_fixture
from tf_account import Account
from tf_package import load_tf, prepare


class Browser:
    def __init__(self, api, view, account):
        self.api = api
        self.account = account
        self.sections = {0: "Whole corpus"}
        for level in api.T.sectionTypes:
            for node in api.F.otype.s(level):
                parts = api.T.sectionFromNode(node)
                self.sections[int(node)] = " / ".join(str(p) for p in parts if p is not None)
        self.view = {
            "section": next((node for node in self.sections if node), 0),
            "offset": 0,
            "selected": [],
            "query": "",
            "hits": [],
            "inspected": [],
            **view,
        }

    def node(self, node):
        if type(node) is not int or not 1 <= node <= self.api.F.otype.maxNode:
            raise ValueError("Unknown node")
        slot = self.api.F.otype.v(node) == self.api.F.otype.slotType
        return {
            "node": node,
            "type": self.api.F.otype.v(node),
            "slots": [node] if slot else list(map(int, self.api.E.oslots.s(node))),
            "features": {
                f: v for f in self.api.Fall() if (v := self.api.Fs(f).v(node)) is not None
            },
        }

    def page(self):
        api, view = self.api, self.view
        section = view["section"]
        if section == 0:
            slots = range(1, api.F.otype.maxSlot + 1)
        elif section <= api.F.otype.maxSlot:
            slots = [section]
        else:
            slots = api.E.oslots.s(section)
        start = view["offset"]
        runs = []
        for slot in slots[start : start + 500]:
            slot = int(slot)
            text = api.T.text(slot)
            # Character-slot corpora have no implicit word IDs. Group adjacent
            # characters for clicking while retaining every contributing slot.
            if (
                runs
                and api.F.otype.slotType in ("char", "character")
                and text
                and not text.isspace()
                and not runs[-1]["text"][-1:].isspace()
            ):
                runs[-1]["ids"].append(slot)
                runs[-1]["text"] += text
            else:
                runs.append({"ids": [slot], "text": text})
        return {
            "sections": list(self.sections.items()),
            "view": view,
            "runs": runs,
            "total": len(slots),
            "signed": bool(self.account),
            "inspection": [self.node(n) for n in view["inspected"]],
        }

    def action(self, cmd):
        view = self.view
        match cmd["action"]:
            case "section":
                if cmd["id"] not in self.sections:
                    raise ValueError("Unknown section")
                view.update(section=cmd["id"], offset=0)
            case "page":
                offset = cmd["offset"]
                if type(offset) is not int or offset < 0:
                    raise ValueError("Invalid page")
                view["offset"] = offset
            case "inspect" | "select":
                ids = cmd["ids"]
                for n in ids:
                    self.node(n)
                if cmd["action"] == "select":
                    current = set(view["selected"])
                    if current.issuperset(ids):
                        current.difference_update(ids)
                    else:
                        current.update(ids)
                    view["selected"] = sorted(current)
                view["inspected"] = ids
            case "search":
                query = cmd["query"]
                if not query.strip() or len(query) > 2000:
                    raise ValueError("Enter a query between 1 and 2000 characters")
                hits = self.api.S.search(query, limit=51)
                view.update(query=query, hits=[list(map(int, h)) for h in hits][:51])
            case "save" if self.account:
                self.account.save_view(view)
            case _:
                raise ValueError("Unknown action")


def serve(browser, headless):
    path = "/" + secrets.token_urlsafe(24) + "/"
    html = Path(__file__).with_name("tf_browser.html").read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, code, kind, body):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; connect-src 'self'; "
                "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                "frame-ancestors 'none'; base-uri 'none'",
            )
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            if self.path == path:
                self.reply(200, "text/html; charset=utf-8", html)
            elif self.path == path + "page":
                self.reply(200, "application/json", json.dumps(browser.page()).encode())
            else:
                self.send_error(404)

        def do_POST(self):  # noqa: N802
            if (
                self.path != path + "action"
                or self.headers.get("Origin") != origin
                or self.headers.get("Content-Type") != "application/json"
            ):
                self.send_error(403)
                return
            try:
                length = int(self.headers.get("Content-Length", "-1"))
                if not 0 < length <= 16384:
                    raise ValueError("Invalid action size")
                browser.action(json.loads(self.rfile.read(length)))
                self.reply(200, "application/json", json.dumps(browser.page()).encode())
            except Exception as error:
                self.reply(400, "text/plain; charset=utf-8", str(error).encode())

        def log_message(self, format, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        url = origin + path
        print(url, flush=True)
        if headless:
            server.serve_forever()
        else:
            Thread(target=server.serve_forever, daemon=True).start()
            try:
                subprocess.run(["leaf", "browser", url], check=True)
            finally:
                server.shutdown()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="command", required=True)
    demo = subs.add_parser("demo", help="Open the bundled two-section fixture")
    demo.add_argument("--serve", action="store_true")
    build = subs.add_parser("prepare")
    build.add_argument("source", type=Path)
    build.add_argument("package", type=Path)
    for command in ("open", "publish", "reopen"):
        p = subs.add_parser(command)
        p.add_argument("target", type=UUID if command == "reopen" else Path)
        p.add_argument("--serve", action="store_true", help="serve without launching Leaf")
    args = parser.parse_args()
    if args.command == "prepare":
        prepare(args.source, args.package)
        return
    view, account = {}, None
    if args.command == "demo":
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            make_fixture(root / "fixture")
            prepare(root / "fixture", root / "package")
            data = (root / "package/dataset.corpus").read_bytes()
    elif args.command == "open":
        if (args.target / "package.json").is_file() and (args.target / "dataset.corpus").is_file():
            data = (args.target / "dataset.corpus").read_bytes()
        elif args.target.is_file() and args.target.suffix.lower() == ".corpus":
            data = args.target.read_bytes()
        else:
            with tempfile.TemporaryDirectory() as temporary:
                package = Path(temporary) / "package"
                prepare(args.target, package)
                data = (package / "dataset.corpus").read_bytes()
    else:
        corpus = (
            json.loads((args.target / "package.json").read_text())["corpus"]
            if args.command == "publish"
            else args.target
        )
        account = Account(corpus)
        if args.command == "publish":
            account.publish(args.target)
        data, view = account.reopen()
        print(f"Corpora corpus {corpus}", file=sys.stderr)
    with tempfile.TemporaryDirectory() as directory:
        api = load_tf(data, "dataset.corpus", Path(directory))
        serve(Browser(api, view, account), args.serve)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
