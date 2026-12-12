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
        """Require the immediate parent, including for unique caption matches.

        Root rows start a new statement section. An already-open section can
        also match its closing subtotal; neither case permits an unrelated
        detail row to infer or switch its own parent.
        """
        active = self.stack[-1] if self.stack else None
        scoped = [item for item in candidates
                  if item.item_id == "0"
                  or item_id_parent(item.item_id) is None
                  or item.item_id in self.stack
                  or item_id_parent(item.item_id) == active
                  or item_id_parent(item.item_id) in self.stack]
        direct = [item for item in scoped
                  if active is not None and item_id_parent(item.item_id) == active]
        return direct or scoped


def ambiguity_message(label, candidates, context):
    choices = ", ".join(f"{item.item_id}({item.name})" for item in candidates)
    return f"Ambiguous item label {label!r}: candidates=[{choices}]; context={context}"
