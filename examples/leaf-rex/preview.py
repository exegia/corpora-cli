"""Serve a generated Core preview for the lifetime of its Leaf browser pane."""

import subprocess
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread


class PreviewHandler(SimpleHTTPRequestHandler):
    def end_headers(self):
        # Sandbox stays script-free for every book-controlled response. The parent
        # needs same-origin frame access to mirror selections with DOM Range.
        is_parent = self.path.split("?", 1)[0] in ("/", "/index.html")
        scripts = "'unsafe-inline'" if is_parent else "'none'"
        frames = "'self'" if is_parent else "'none'"
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; script-src {scripts}; frame-src {frames}; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "font-src 'self'; media-src 'self'; base-uri 'none'; form-action 'none'",
        )
        self.send_header("X-DNS-Prefetch-Control", "off")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, format, *args):
        # HTTP access logs would overwrite Leaf's terminal graphics.
        pass


def open_preview(leaf: str, directory: str) -> int:
    handler = partial(PreviewHandler, directory=directory)
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/index.html"
            return subprocess.call([leaf, "browser", url])
        finally:
            server.shutdown()


if __name__ == "__main__":
    sys.exit(open_preview(*sys.argv[1:]))
