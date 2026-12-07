#!/usr/bin/env bash
set -e

hash=$1

DRY_RUN="--dry-run"
DRY_RUN=""

python extract.py $DRY_RUN --hash "$hash"
python autit_extraction.py $DRY_RUN --hash "$hash"


