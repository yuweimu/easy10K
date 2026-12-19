#!/usr/bin/env bash
set -e

if [[ "$1" =~ ^[0-9]{6}$ ]]; then
    python extract.py -v --stock_code "$1" "${@:2}"
    python audit_extraction.py --stock_code "$1"
else
    python extract.py -v --hash "$1" "${@:2}"
    python audit_extraction.py --hash "$1"
fi
