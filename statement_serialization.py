"""Serialization of statement amounts and per-share units."""



def serialize_items(amounts, items_by_id, original_names, multiplier, *,
                    per_share_ids=(), excluded_ids=(), include_amount_unit=True,
                    zero_multiplier_is_missing=False):
    """Serialize shared amount state with explicit output-schema policies."""
    items = []
    valid_multiplier = bool(multiplier) if zero_multiplier_is_missing else multiplier is not None
    for item_id, amount in amounts.items():
        if amount is None or item_id in excluded_ids:
            continue
        item = items_by_id[item_id]
        value = {
            "item_id": item_id,
            "original_name": original_names.get(item_id, item.name),
            "matched_name": item.name, "statement_amount": str(amount),
            "amount": str(amount if item_id in per_share_ids else amount * multiplier) if valid_multiplier else None,
        }
        if include_amount_unit:
            value["amount_unit"] = "元/股" if item_id in per_share_ids else "元"
        items.append(value)
    return items


def serialize_statement_items(state, chart, statement, multiplier):
    """Serialize a shared parsed state using the statement family's existing schema."""
    balance_sheet = statement == "balance_sheet"
    excluded_ids = state.derived_items.copy()
    if not balance_sheet:
        excluded_ids.update(('is.NetProfit.Continuity', 'is.NetProfit.Ownership', 'is.EPS'))
    items = serialize_items(
        state.amounts, chart._items_by_id, state.original_names, multiplier,
        per_share_ids={'is.EPS.Basic', 'is.EPS.Diluted'} if statement == "income_statement" else (),
        excluded_ids=excluded_ids,
        include_amount_unit=not balance_sheet, zero_multiplier_is_missing=not balance_sheet,
    )
    for item in items:
        item_id = item["item_id"]
        source = state.markdown_sources.get(item_id)
        item["md_line"], item["md_item_name"] = source or (0, None)
    return items
