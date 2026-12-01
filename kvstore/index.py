"""Custom in-memory index structures.

The project rules forbid using the language's built-in dictionary/map types
for the index, so keys are stored in a singly linked list and found with a
linear scan. This is O(n) per lookup, which is fine for a teaching database.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


class Node:
    """One key/value pair in the linked list."""

    __slots__ = ("key", "value", "expires_at", "next")

    def __init__(self, key: str, value: Any, expires_at: float | None = None) -> None:
        self.key = key
        self.value = value
        # Absolute UNIX time when the key expires, or None for no TTL.
        self.expires_at = expires_at
        self.next: Node | None = None


class LinkedIndex:
    """A linked-list map with "last write wins" semantics."""

    def __init__(self) -> None:
        self.head: Node | None = None
        self.size = 0

    def find(self, key: str) -> Node | None:
        """Return the node for ``key`` or None, scanning linearly."""
        node = self.head
        while node is not None:
            if node.key == key:
                return node
            node = node.next
        return None

    def put(self, key: str, value: Any) -> Node:
        """Insert or overwrite ``key``. Overwriting clears any old TTL."""
        node = self.find(key)
        if node is not None:
            node.value = value
            node.expires_at = None
            return node
        node = Node(key, value)
        node.next = self.head
        self.head = node
        self.size += 1
        return node

    def remove(self, key: str) -> bool:
        """Unlink ``key``. Returns True if it was present."""
        prev: Node | None = None
        node = self.head
        while node is not None:
            if node.key == key:
                if prev is None:
                    self.head = node.next
                else:
                    prev.next = node.next
                self.size -= 1
                return True
            prev, node = node, node.next
        return False

    def clear(self) -> None:
        """Drop every key."""
        self.head = None
        self.size = 0

    def __iter__(self) -> Iterator[Node]:
        # Snapshot first so callers may remove nodes while iterating.
        nodes = []
        node = self.head
        while node is not None:
            nodes.append(node)
            node = node.next
        return iter(nodes)

    def __len__(self) -> int:
        return self.size
