#!/usr/bin/env python
"""Convert saved Gmail-connector search results into the JSONL refresh.py ingests.

Useful for a first look before the Gmail API is set up: an assistant's mail
search results can be dropped in as-is and turned into a real dataset.

Snippets are truncated mid-sentence, which is fine for bank alerts -- the
amount, VPA, merchant and date all appear before the cut. It is *not* enough
for Swiggy receipts, whose bill tables never survive truncation, so those need
the full bodies the Gmail API returns.

    python scripts/mcp_dump_to_jsonl.py <dump.txt> [more.txt ...] -o data/dump.jsonl
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def extract(path: Path) -> list[dict]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    out = []
    for thread in raw.get("threads", []) or []:
        for msg in thread.get("messages", []) or []:
            body = msg.get("snippet") or ""
            if not body:
                continue
            out.append(
                {
                    "id": msg["id"],
                    "subject": msg.get("subject", ""),
                    "sender": msg.get("sender", ""),
                    "date": msg.get("date", "").replace("Z", ""),
                    "html": body,
                }
            )
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("inputs", nargs="+", type=Path)
    ap.add_argument("-o", "--out", type=Path, required=True)
    args = ap.parse_args()

    seen: set[str] = set()
    records = []
    for path in args.inputs:
        if not path.exists():
            print(f"  skip (missing): {path}")
            continue
        for rec in extract(path):
            if rec["id"] in seen:
                continue
            seen.add(rec["id"])
            records.append(rec)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        for rec in records:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")

    # Surface the page token so pagination can continue without opening the file.
    for path in args.inputs:
        if path.exists():
            token = json.loads(path.read_text(encoding="utf-8")).get("nextPageToken")
            if token:
                print(f"nextPageToken({path.name}): {token}")

    print(f"wrote {len(records)} messages -> {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
