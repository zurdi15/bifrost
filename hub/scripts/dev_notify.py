"""Publish catalogue samples through a dev hub's bus — never a real one.

Needs the hub started with BIFROST_DEV=1 (./dev.sh sets it), which registers
POST /api/v1/dev/publish. Every sample goes through
the real path: rules engine → inbox → deliveries.

Usage:
    cd hub && uv run python scripts/dev_notify.py --all
    cd hub && uv run python scripts/dev_notify.py deploy.finished node.status
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.notify.samples import SAMPLES  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("topics", nargs="*", help="topics to publish (every sample of each)")
    parser.add_argument("--all", action="store_true", help="publish every sample")
    parser.add_argument("--hub", default="http://localhost:8000")
    args = parser.parse_args()
    if not args.all and not args.topics:
        parser.error("give topics or --all")
    chosen = [(t, d) for t, d in SAMPLES if args.all or t in args.topics]
    if not chosen:
        print(f"no samples for {args.topics}; known: {sorted({t for t, _ in SAMPLES})}")
        return 1
    with httpx.Client(base_url=args.hub, timeout=10) as client:
        for topic, data in chosen:
            response = client.post("/api/v1/dev/publish", json={"topic": topic, "data": data})
            if response.status_code == 404:
                print("the hub has no dev endpoints: start it with BIFROST_DEV=1")
                return 1
            response.raise_for_status()
            print(f"published {topic}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
