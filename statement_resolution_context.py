"""Shared hierarchy scoping and explicit ambiguity diagnostics."""


class AccountingSections:
    """Track nested chart parents using only independently identified rows."""

    def __init__(self, chart):
        self.parents = {
            int(str(item_id)[:-2]) for item_id in chart._items_by_id
            if len(str(item_id)) > 2 and int(str(item_id)[:-2]) in chart._items_by_id
        }
        self.stack = []

    def observe(self, item_id, *, can_open=True):
        if item_id is None:
            return
        while self.stack and not str(item_id).startswith(str(self.stack[-1])):
            self.stack.pop()
        if can_open:
            # An unambiguous detail row is also evidence for its ancestors;
            # statements frequently omit repeated section headings.
            self.stack = sorted(
                (parent for parent in self.parents if str(item_id).startswith(str(parent))),
                key=lambda parent: len(str(parent)),
            )

    def scope(self, candidates):
        for parent in reversed(self.stack):
            scoped = [item for item in candidates
                      if item.item_id != parent and str(item.item_id).startswith(str(parent))]
            if scoped:
                return scoped
        return candidates


def ambiguity_message(label, candidates, context):
    choices = ", ".join(f"{item.item_id}({item.name})" for item in candidates)
    return f"Ambiguous item label {label!r}: candidates=[{choices}]; context={context}"
