#!/usr/bin/env python3
"""Command-line interface: read commands on STDIN, print results to STDOUT.

Usage:
    python3 main.py            # uses ./data.db
    python3 main.py other.db   # optional custom log path
"""

from __future__ import annotations

import sys

from kvstore import Database


def main(argv: list[str]) -> int:
    path = argv[1] if len(argv) > 1 else "data.db"
    db = Database(path)
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        if line.split()[0].upper() == "EXIT":
            break
        for out in db.execute(line):
            # Flush every line so a piped tester sees output immediately.
            print(out, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
