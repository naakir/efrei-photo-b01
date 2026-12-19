#!/usr/bin/env python3
"""Smoke test the deployed V3 service against real cloud storage.

Checks /health (v3, GenAI enabled), uploads the synthetic sample, reads the
metadata back and retrieves the thumbnail. It deliberately does NOT call the
paid GenAI model: run one real analysis manually for the evidence.

Environment:
  PHOTO_LAB_URL     base Function URL (or pass it as the first argument)
  LAB_ACCESS_TOKEN  application lab token (required)
"""
import base64
import json
import os
import sys
import urllib.request
from pathlib import Path

SAMPLE = Path(__file__).resolve().parent.parent / "app" / "samples" / "test_picture.png"


def call(base: str, path: str, token: str | None = None, payload: dict | None = None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base.rstrip("/") + path, data=data)
    if payload is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("X-Lab-Token", token)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.status, response.headers.get_content_type(), response.read()


def main() -> int:
    base = sys.argv[1] if len(sys.argv) > 1 else os.getenv("PHOTO_LAB_URL", "")
    token = os.getenv("LAB_ACCESS_TOKEN", "")
    if not base:
        sys.exit("Set PHOTO_LAB_URL or pass the V3 Function URL as argument.")
    if len(token) < 24:
        sys.exit("LAB_ACCESS_TOKEN must be set (at least 24 characters).")

    status, _, body = call(base, "/health")
    health = json.loads(body)
    print(f"health: HTTP {status} {health}")
    assert status == 200 and health["version"] == "v3", health
    assert health["backend"] == "aws" and health["genai_enabled"] is True, health

    encoded = base64.b64encode(SAMPLE.read_bytes()).decode()
    status, _, body = call(
        base, "/upload", token, {"image_base64": encoded, "grayscale": True}
    )
    record = json.loads(body)
    print(f"upload: HTTP {status} id={record['id']} version={record['version']}")
    assert status == 201 and record["version"] == "v3" and record["status"] == "ready"

    status, _, body = call(base, f"/photos/{record['id']}", token)
    metadata = json.loads(body)
    print(f"metadata: HTTP {status} sha256={metadata['sha256'][:12]}...")
    assert status == 200 and metadata["sha256"] == record["sha256"]

    status, content_type, body = call(base, f"/photos/{record['id']}/thumbnail", token)
    print(f"thumbnail: HTTP {status} {content_type} {len(body)} bytes")
    assert status == 200 and body[:8] == b"\x89PNG\r\n\x1a\n"

    print("SMOKE OK (GenAI not called automatically, by design).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
