#!/usr/bin/env bash

stock=$1

DRY_RUN="--dry-run"
DRY_RUN=""
EQUATION="--equation"
EQUATION=""

# python run.py --reextract "$stock"

# python line_item_remove.py $stock
python run.py "$stock"


