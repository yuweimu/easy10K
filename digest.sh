#!/usr/bin/env bash
set -e

hash=$1

DRY_RUN="--dry-run"
DRY_RUN=""
EQUATION=""
EQUATION="--equation"

if [[ "$hash" =~ ^[0-9]{6}$ ]]; then
    # python line_item_remove.py $hash
    python digest_bs.py $DRY_RUN $EQUATION --stock_code "$hash"
    # python digest_is.py $DRY_RUN $EQUATION --stock_code "$hash"
    # python digest_cf.py $DRY_RUN $EQUATION --stock_code "$hash"
else
    python digest_bs.py $DRY_RUN $EQUATION --hash "$hash"
    python digest_is.py $DRY_RUN $EQUATION --hash "$hash"
    python digest_cf.py $DRY_RUN $EQUATION --hash "$hash"
fi


