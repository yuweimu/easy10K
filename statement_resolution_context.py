"""Shared hierarchy scoping and explicit ambiguity diagnostics."""

from item_id_utils import is_item_descendant, item_id_parent


class AccountingSections:
    """Track nested chart parents using only independently identified rows."""

    def __init__(self, chart):
        self.parents = {
            parent_id for item_id in chart._items_by_id
            if (parent_id := item_id_parent(item_id)) is not None
            and parent_id in chart._items_by_id
        }
        self.stack = []

    def observe(self, item_id, *, can_open=True):
        if item_id is None:
            return
        while self.stack and item_id != self.stack[-1] and not is_item_descendant(item_id, self.stack[-1]):
            self.stack.pop()
        if can_open:
            # An unambiguous detail row is also evidence for its ancestors;
            # statements frequently omit repeated section headings.
            self.stack = sorted(
                (parent for parent in self.parents if item_id == parent or is_item_descendant(item_id, parent)),
                key=lambda parent: len(str(parent)),
            )

    def scope(self, candidates):
        for parent in reversed(self.stack):
            scoped = [item for item in candidates
                      if is_item_descendant(item.item_id, parent)]
            if scoped:
                return scoped
        return candidates


def ambiguity_message(label, candidates, context):
    choices = ", ".join(f"{item.item_id}({item.name})" for item in candidates)
    return f"Ambiguous item label {label!r}: candidates=[{choices}]; context={context}"
