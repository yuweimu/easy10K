#!/usr/bin/env bash

hash=$1

DRY_RUN="--dry-run"
DRY_RUN=""
EQUATION="--equation"
EQUATION=""

python digest_bs.py $DRY_RUN $EQUATION --hash "$hash"
python digest_is.py $DRY_RUN $EQUATION --hash "$hash"
python digest_cf.py $DRY_RUN $EQUATION --hash "$hash"


