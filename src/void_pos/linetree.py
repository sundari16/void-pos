"""Order lines as a tree: an item, its modifiers, and a modifier's own choices.

A line's ``parent_line_id`` is the line it sits under. An item line has none; a modifier
points at its item; a sub-modifier (the spice level of the curry in a thali) points at its
modifier's line. Three levels is the limit (``MAX_LINE_DEPTH``), checked when the event is
validated. Everything that removes, prints or lists lines walks the tree through here, so
"with everything under it" means the same thing everywhere.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from typing import Protocol, TypeVar

MAX_LINE_DEPTH = 3  # item -> modifier -> sub-modifier


class TreeLine(Protocol):
    @property
    def id(self) -> str: ...
    @property
    def parent_line_id(self) -> str | None: ...


L = TypeVar("L", bound=TreeLine)


def subtree_ids(lines: Iterable[TreeLine], roots: Iterable[str]) -> set[str]:
    """``roots`` and every line under them, however deep."""
    children: dict[str, list[str]] = defaultdict(list)
    for line in lines:
        if line.parent_line_id is not None:
            children[line.parent_line_id].append(line.id)
    found: set[str] = set()
    stack = list(roots)
    while stack:
        line_id = stack.pop()
        if line_id in found:
            continue
        found.add(line_id)
        stack.extend(children[line_id])
    return found


def walk(lines: Iterable[L], *, orphans_as_roots: bool = False) -> list[tuple[L, int]]:
    """The lines in reading order with how deep each sits: every item (depth 0) followed
    by its modifiers (1), each modifier followed by its own choices (2). Siblings keep the
    order they came in. A line whose parent isn't among ``lines`` is left out, or with
    ``orphans_as_roots`` heads a tree of its own."""
    lines = list(lines)
    ids = {line.id for line in lines}
    children: dict[str, list[L]] = defaultdict(list)
    roots: list[L] = []
    for line in lines:
        if line.parent_line_id is None:
            roots.append(line)
        elif line.parent_line_id in ids:
            children[line.parent_line_id].append(line)
        elif orphans_as_roots:
            roots.append(line)
    ordered: list[tuple[L, int]] = []
    seen: set[str] = set()

    def visit(line: L, depth: int) -> None:
        if line.id in seen:  # a loop can't pass validation; never spin on one
            return
        seen.add(line.id)
        ordered.append((line, depth))
        for child in children[line.id]:
            visit(child, depth + 1)

    for root in roots:
        visit(root, 0)
    return ordered
