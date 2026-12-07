#!/usr/bin/env bash

stock=$1

DRY_RUN="--dry-run"
DRY_RUN=""
EQUATION="--equation"
EQUATION=""

python run.py "$stock"


