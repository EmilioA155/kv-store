"""Append-only log file used for persistence.

Every write is stored as one JSON array per line, e.g. ``["SET", "a", "1"]``.
JSON keeps keys and values with spaces or quotes safe. Lines are only ever
appended, flushed and fsync'd so a write is on disk before we reply.
"""

from __future__ import annotations

import json
import os
from collections.abc import Iterator


class AppendLog:
    """Thin wrapper around the ``data.db`` log file."""

    def __init__(self, path: str = "data.db") -> None:
        self.path = path
        # Create the file up front so it exists even before the first write.
        with open(self.path, "a", encoding="utf-8"):
            pass

    def append_many(self, records: list[list[str]]) -> None:
        """Append records and force them to disk."""
        if not records:
            return
        with open(self.path, "a", encoding="utf-8") as fh:
            for record in records:
                fh.write(json.dumps(record) + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def append(self, record: list[str]) -> None:
        """Append a single record."""
        self.append_many([record])

    def replay(self) -> Iterator[list[str]]:
        """Yield every valid record in write order.

        A torn final line (e.g. a crash mid-write) is skipped instead of
        stopping recovery.
        """
        with open(self.path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(record, list) and record:
                    yield [str(part) for part in record]
