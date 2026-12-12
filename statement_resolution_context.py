"""Shared hierarchy scoping and explicit ambiguity diagnostics."""



class AccountingSections:
    """Rank caption candidates against the latest resolved item's ID path."""

    def __init__(self, chart, statement_prefix=None):
        self.stack = [statement_prefix] if statement_prefix else []

    def observe(self, item_id):
        """Replace the path after every resolution, including detail items."""
        if item_id is not None and item_id != "0":
            self.stack = item_id.split(".")

    def scope(self, candidates):
        """Prefer the longest shared prefix, then the shortest remaining path.

        A direct sibling beats a sibling's child when both share the same
        prefix. Candidates tied on both criteria remain ambiguous.
        """
        if not candidates:
            return []

        def score(item):
            segments = item.item_id.split(".")
            length = 0
            for active, candidate in zip(self.stack, segments):
                if active != candidate:
                    break
                length += 1
            return length, -(len(segments) - length)

        best = max(map(score, candidates))
        return [item for item in candidates if score(item) == best]


def ambiguity_message(label, candidates, context):
    choices = ", ".join(f"{item.item_id}({item.name})" for item in candidates)
    return f"Ambiguous item label {label!r}: candidates=[{choices}]; context={context}"
