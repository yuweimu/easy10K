"""Remove all digested statement items for one stock code.

Usage: python line_item_remove.py STOCK_CODE
"""

import argparse
import re

from line_item_storage import LineItemStorage


STATEMENT_ITEM_TABLES = (
    "balance_sheet_items",
    "income_statement_items",
    "cash_flow_statement_items",
)


def remove_statement_items(stock_code: str) -> dict[str, int]:
    """Delete a stock's rows from all three statement-item tables."""
    stock_code = stock_code.strip()
    if not re.fullmatch(r"\d{6}", stock_code):
        raise ValueError("stock code must be exactly six digits")

    with LineItemStorage() as storage:
        connection = storage._connect()
        try:
            with connection.cursor() as cursor:
                deleted = {}
                for table in STATEMENT_ITEM_TABLES:
                    cursor.execute(
                        f"DELETE FROM {table} WHERE stock_code = %s",
                        (stock_code,),
                    )
                    deleted[table] = cursor.rowcount
            connection.commit()
        except Exception:
            connection.rollback()
            raise
    return deleted


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Remove all statement items for a stock code from the database."
    )
    parser.add_argument("stock_code", help="Six-digit stock code")
    args = parser.parse_args()
    try:
        deleted = remove_statement_items(args.stock_code)
    except (RuntimeError, ValueError) as error:
        parser.error(str(error))
    for table, count in deleted.items():
        print(f"{table}: deleted {count} row(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
