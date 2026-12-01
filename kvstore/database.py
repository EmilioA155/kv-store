"""Command engine: parses a command line, updates the index, logs writes.

Value types:
    string -> str
    hash   -> LinkedIndex of field -> str
    list   -> Python list of str (an ordered sequence, not a map)

Transactions: after BEGIN, writes are applied in memory right away (so the
session can read its own writes) but their log records are buffered. COMMIT
appends the buffer to disk; ABORT throws it away and rebuilds state from the
log on disk.
"""

from __future__ import annotations

import shlex
import time

from kvstore.index import LinkedIndex, Node
from kvstore.storage import AppendLog

OK = "OK"
ERR = "ERR"
NIL = ""  # Missing values print as an empty line.


class CommandError(Exception):
    """Raised for bad arguments or wrong value types."""


class Database:
    """A persistent key-value store backed by an append-only log."""

    def __init__(self, path: str = "data.db", clock=time.time) -> None:
        self.log = AppendLog(path)
        self.clock = clock
        self.index = LinkedIndex()
        self.pending: list[list[str]] | None = None  # None = no transaction
        self._load()

    # ------------------------------------------------------------------
    # Recovery and logging
    # ------------------------------------------------------------------
    def _load(self) -> None:
        """Rebuild the in-memory index by replaying the log from the top."""
        self.index.clear()
        for record in self.log.replay():
            try:
                self._apply(record)
            except (IndexError, ValueError, CommandError):
                continue  # Skip a malformed record instead of crashing.

    def _write(self, record: list[str]) -> None:
        """Apply a write in memory, then persist it (or buffer it)."""
        self._apply(record)
        if self.pending is not None:
            self.pending.append(record)
        else:
            self.log.append(record)

    def _apply(self, record: list[str]) -> None:
        """Apply one log record to the index. Used by both replay and writes."""
        op, args = record[0], record[1:]
        if op == "SET":
            self.index.put(args[0], args[1])
        elif op == "DEL":
            self.index.remove(args[0])
        elif op == "EXPIREAT":
            node = self.index.find(args[0])
            if node is not None:
                node.expires_at = float(args[1])
        elif op == "HSET":
            self._hash_node(args[0], create=True).value.put(args[1], args[2])
        elif op in ("LPUSH", "RPUSH"):
            items = self._list_node(args[0], create=True).value
            if op == "LPUSH":
                items.insert(0, args[1])
            else:
                items.append(args[1])
        elif op in ("LPOP", "RPOP"):
            node = self._list_node(args[0])
            if node is not None and node.value:
                node.value.pop(0 if op == "LPOP" else -1)
                if not node.value:
                    self.index.remove(args[0])
        elif op == "FLUSHDB":
            self.index.clear()

    # ------------------------------------------------------------------
    # Lookup helpers
    # ------------------------------------------------------------------
    def _live(self, key: str) -> Node | None:
        """Find a key, lazily deleting it if its TTL has passed."""
        node = self.index.find(key)
        if node is not None and node.expires_at is not None and node.expires_at <= self.clock():
            self._write(["DEL", key])
            return None
        return node

    def _hash_node(self, key: str, create: bool = False) -> Node | None:
        node = self.index.find(key)
        if node is None:
            return self.index.put(key, LinkedIndex()) if create else None
        if not isinstance(node.value, LinkedIndex):
            raise CommandError("wrong type")
        return node

    def _list_node(self, key: str, create: bool = False) -> Node | None:
        node = self.index.find(key)
        if node is None:
            return self.index.put(key, []) if create else None
        if not isinstance(node.value, list):
            raise CommandError("wrong type")
        return node

    def _get_string(self, key: str) -> str:
        node = self._live(key)
        if node is None:
            return NIL
        if not isinstance(node.value, str):
            raise CommandError("wrong type")
        return node.value

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------
    def execute(self, line: str) -> list[str]:
        """Run one command line and return the output lines."""
        try:
            parts = shlex.split(line)
        except ValueError:
            parts = line.split()  # Unbalanced quotes: fall back to spaces.
        if not parts:
            return []
        op, args = parts[0].upper(), parts[1:]
        handler = getattr(self, "cmd_" + op.lower(), None)
        if handler is None:
            return [ERR]
        try:
            return handler(args)
        except (CommandError, IndexError, ValueError):
            return [ERR]

    # ------------------------------------------------------------------
    # Basic commands
    # ------------------------------------------------------------------
    def cmd_set(self, args: list[str]) -> list[str]:
        if len(args) < 2:
            raise CommandError("usage")
        # Unquoted multi-word values are joined back together.
        self._write(["SET", args[0], " ".join(args[1:])])
        return [OK]

    def cmd_get(self, args: list[str]) -> list[str]:
        return [self._get_string(args[0])]

    def cmd_del(self, args: list[str]) -> list[str]:
        removed = 0
        for key in args:
            if self._live(key) is not None:
                self._write(["DEL", key])
                removed += 1
        return [str(removed)]

    def cmd_exists(self, args: list[str]) -> list[str]:
        return [str(sum(1 for key in args if self._live(key) is not None))]

    # ------------------------------------------------------------------
    # Multi-key commands
    # ------------------------------------------------------------------
    def cmd_mset(self, args: list[str]) -> list[str]:
        if not args or len(args) % 2:
            raise CommandError("usage")
        for i in range(0, len(args), 2):
            self._write(["SET", args[i], args[i + 1]])
        return [OK]

    def cmd_mget(self, args: list[str]) -> list[str]:
        if not args:
            raise CommandError("usage")
        out = []
        for key in args:
            node = self._live(key)
            out.append(node.value if node is not None and isinstance(node.value, str) else NIL)
        return out

    # ------------------------------------------------------------------
    # Expiration
    # ------------------------------------------------------------------
    def cmd_expire(self, args: list[str]) -> list[str]:
        key, seconds = args[0], int(args[1])
        if self._live(key) is None:
            return ["0"]
        if seconds <= 0:
            self._write(["DEL", key])
        else:
            # Store an absolute deadline so it survives restarts correctly.
            self._write(["EXPIREAT", key, repr(self.clock() + seconds)])
        return ["1"]

    def cmd_ttl(self, args: list[str]) -> list[str]:
        node = self._live(args[0])
        if node is None:
            return ["-2"]
        if node.expires_at is None:
            return ["-1"]
        # Round up so a fresh "EXPIRE k 10" reports 10, not 9.
        remaining = node.expires_at - self.clock()
        return [str(max(0, int(remaining + 0.999)))]

    # ------------------------------------------------------------------
    # Range queries
    # ------------------------------------------------------------------
    def cmd_range(self, args: list[str]) -> list[str]:
        """List keys in [start, end] in sorted order, followed by END.

        An empty bound ("") means unbounded on that side.
        """
        start, end = args[0], args[1]
        keys = []
        for node in self.index:
            if self._live(node.key) is None:
                continue
            if (not start or node.key >= start) and (not end or node.key <= end):
                keys.append(node.key)
        keys.sort()
        return keys + ["END"]

    # ------------------------------------------------------------------
    # Transactions
    # ------------------------------------------------------------------
    def cmd_begin(self, args: list[str]) -> list[str]:
        if self.pending is not None:
            raise CommandError("nested transaction")
        self.pending = []
        return [OK]

    def cmd_commit(self, args: list[str]) -> list[str]:
        if self.pending is None:
            raise CommandError("no transaction")
        records, self.pending = self.pending, None
        self.log.append_many(records)  # Whole block lands in one write.
        return [OK]

    def cmd_abort(self, args: list[str]) -> list[str]:
        if self.pending is None:
            raise CommandError("no transaction")
        self.pending = None
        self._load()  # Disk still holds the pre-transaction state.
        return [OK]

    # ------------------------------------------------------------------
    # Hashes
    # ------------------------------------------------------------------
    def cmd_hset(self, args: list[str]) -> list[str]:
        if len(args) < 3:
            raise CommandError("usage")
        key, field, value = args[0], args[1], " ".join(args[2:])
        node = self._hash_node(key)
        is_new = node is None or node.value.find(field) is None
        self._write(["HSET", key, field, value])
        return ["1" if is_new else "0"]

    def cmd_hget(self, args: list[str]) -> list[str]:
        self._live(args[0])
        node = self._hash_node(args[0])
        if node is None:
            return [NIL]
        field = node.value.find(args[1])
        return [NIL if field is None else field.value]

    def cmd_hgetall(self, args: list[str]) -> list[str]:
        self._live(args[0])
        node = self._hash_node(args[0])
        if node is None:
            return []
        out = []
        for field in sorted(node.value, key=lambda n: n.key):
            out.extend([field.key, field.value])
        return out

    # ------------------------------------------------------------------
    # Lists
    # ------------------------------------------------------------------
    def _push(self, op: str, args: list[str]) -> list[str]:
        if len(args) < 2:
            raise CommandError("usage")
        self._live(args[0])
        self._list_node(args[0])  # Type check before writing.
        for value in args[1:]:
            self._write([op, args[0], value])
        return [str(len(self._list_node(args[0]).value))]

    def cmd_lpush(self, args: list[str]) -> list[str]:
        return self._push("LPUSH", args)

    def cmd_rpush(self, args: list[str]) -> list[str]:
        return self._push("RPUSH", args)

    def _pop(self, op: str, args: list[str]) -> list[str]:
        self._live(args[0])
        node = self._list_node(args[0])
        if node is None or not node.value:
            return [NIL]
        value = node.value[0] if op == "LPOP" else node.value[-1]
        self._write([op, args[0]])
        return [value]

    def cmd_lpop(self, args: list[str]) -> list[str]:
        return self._pop("LPOP", args)

    def cmd_rpop(self, args: list[str]) -> list[str]:
        return self._pop("RPOP", args)

    def cmd_lrange(self, args: list[str]) -> list[str]:
        """Inclusive range; negative indexes count from the end, like Redis."""
        self._live(args[0])
        node = self._list_node(args[0])
        if node is None:
            return []
        items = node.value
        start, stop = int(args[1]), int(args[2])
        if start < 0:
            start = max(0, len(items) + start)
        if stop < 0:
            stop = len(items) + stop
        return list(items[start : stop + 1])

    # ------------------------------------------------------------------
    # Counters
    # ------------------------------------------------------------------
    def _add(self, key: str, delta: int) -> list[str]:
        current = self._get_string(key)
        number = int(current) + delta if current != NIL else delta
        node = self.index.find(key)
        ttl = node.expires_at if node is not None else None
        self._write(["SET", key, str(number)])
        if ttl is not None:  # INCR keeps an existing TTL.
            self._write(["EXPIREAT", key, repr(ttl)])
        return [str(number)]

    def cmd_incr(self, args: list[str]) -> list[str]:
        return self._add(args[0], 1)

    def cmd_decr(self, args: list[str]) -> list[str]:
        return self._add(args[0], -1)

    # ------------------------------------------------------------------
    # Management
    # ------------------------------------------------------------------
    def cmd_flushdb(self, args: list[str]) -> list[str]:
        self._write(["FLUSHDB"])
        return [OK]
