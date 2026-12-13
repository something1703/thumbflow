"""Thumbflow UI host: a stand-in for CloudFront while the distribution is off (ADR-035, ADR-038).

Same routing as the distribution:
  /api/*                      -> the HTTP API (prefix stripped, as the CloudFront function does)
  /config.json, /build.json   -> the site bucket
  /runs/*                     -> the runs bucket
  /t/*                        -> the thumbnails bucket
  anything else               -> the built UI in /app/dist (SPA fallback to index.html)
Bucket names and the API endpoint come from the environment, which ECS fills from Parameter Store.
"""

from __future__ import annotations

import json
import mimetypes
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import boto3
from botocore.exceptions import ClientError

DIST = Path(os.environ.get("DIST_DIR", "/app/dist")).resolve()
API = os.environ["API_ENDPOINT"].rstrip("/")
BUCKETS = {
    "site": os.environ["SITE_BUCKET"],
    "runs": os.environ["RUNS_BUCKET"],
    "thumbnails": os.environ["THUMBNAILS_BUCKET"],
}
PORT = int(os.environ.get("PORT", "8080"))
S3 = boto3.client("s3")
TYPES = {
    ".json": "application/json",
    ".csv": "text/csv",
    ".webp": "image/webp",
    ".js": "text/javascript",
}


def log(**fields: object) -> None:
    sys.stdout.write(json.dumps(fields) + "\n")
    sys.stdout.flush()


def content_type(path: str) -> str:
    ext = Path(path).suffix
    return TYPES.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


class Handler(BaseHTTPRequestHandler):
    server_version = "thumbflow-host"

    def log_message(
        self, fmt: str, *args: object
    ) -> None:  # structured logs instead of stderr lines
        log(event="request", line=fmt % args)

    def send(
        self, status: int, body: bytes, ctype: str, cache: str = "no-cache"
    ) -> None:
        self.send_response(status)
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        self.send_header("cache-control", cache)
        self.send_header("x-content-type-options", "nosniff")
        self.send_header("referrer-policy", "strict-origin-when-cross-origin")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def from_s3(self, bucket: str, key: str, cache: str) -> None:
        try:
            obj = S3.get_object(Bucket=BUCKETS[bucket], Key=key)
        except ClientError as exc:
            code = exc.response.get("Error", {}).get("Code", "")
            self.send(
                404 if code in ("NoSuchKey", "404", "AccessDenied") else 502,
                b"",
                "text/plain",
            )
            return
        self.send(
            200, obj["Body"].read(), obj.get("ContentType") or content_type(key), cache
        )

    def proxy(self) -> None:
        length = int(self.headers.get("content-length") or 0)
        body = self.rfile.read(length) if length else None
        req = urllib.request.Request(  # noqa: S310 - fixed https endpoint from Parameter Store
            API + self.path[len("/api") :],
            data=body,
            method=self.command,
            headers={
                "content-type": self.headers.get("content-type", "application/json")
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:  # noqa: S310
                self.send(
                    resp.status,
                    resp.read(),
                    resp.headers.get("content-type", "application/json"),
                    "no-store",
                )
        except urllib.error.HTTPError as err:
            self.send(
                err.code,
                err.read(),
                err.headers.get("content-type", "application/json"),
                "no-store",
            )

    def static(self, path: str) -> None:
        file = (DIST / path.lstrip("/")).resolve()
        if not file.is_relative_to(DIST) or not file.is_file():
            file = DIST / "index.html"
        cache = (
            "public, max-age=31536000, immutable"
            if "/assets/" in str(file)
            else "no-cache"
        )
        self.send(200, file.read_bytes(), content_type(str(file)), cache)

    def route(self) -> None:
        path = self.path.split("?", 1)[0]
        if path == "/healthz":
            self.send(200, b"ok", "text/plain")
        elif path.startswith("/api/"):
            self.proxy()
        elif path in ("/config.json", "/build.json"):
            self.from_s3("site", path[1:], "no-cache")
        elif path.startswith("/runs/"):
            self.from_s3("runs", path[1:], "no-cache")
        elif path.startswith("/t/"):
            self.from_s3("thumbnails", path[1:], "public, max-age=31536000, immutable")
        else:
            self.static(path)

    do_GET = do_HEAD = do_POST = route  # noqa: N815 - http.server naming


if __name__ == "__main__":
    log(event="started", port=PORT, api=API)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()  # noqa: S104 - container listens on all interfaces
