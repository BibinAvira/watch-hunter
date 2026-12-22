"""Record real responses as test fixtures (run by hand; tests never touch the network).

    python -m tools.record_fixture <fixture-dir-name> <url> [<url> ...]

Uses the same polite client as production (robots.txt, 3 s per host, honest
User-Agent). Each response is saved byte-for-byte next to a manifest.json that
records the URL, fetch time, HTTP status and SHA-256, so a fixture can always
be traced back to a real response and checked for tampering.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from intel.http import PoliteClient

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"


def fixture_name(url: str) -> str:
    parts = urlparse(url)
    ext = ".xml" if re.search(r"feed|rss|sitemap|\.xml", parts.path, re.I) else (
        ".json" if "json" in parts.path else ".html")
    stem = re.sub(r"[^A-Za-z0-9]+", "_", f"{parts.hostname}{parts.path}_{parts.query}").strip("_")[:90]
    return stem + ext


def record(name: str, urls: list[str]) -> None:
    out = FIXTURES / name
    out.mkdir(parents=True, exist_ok=True)
    manifest_path = out / "manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    with PoliteClient() as client:
        for url in urls:
            result = client.get(url)
            file = fixture_name(url)
            (out / file).write_bytes(result.content)
            manifest[file] = {
                "url": url,
                "fetched_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "status": result.status,
                "bytes": len(result.content),
                "sha256": hashlib.sha256(result.content).hexdigest(),
            }
            print(f"saved {name}/{file} ({len(result.content)} bytes)")
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    record(sys.argv[1], sys.argv[2:])
