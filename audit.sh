#!/usr/bin/env bash
set -e

if [[ "$1" =~ ^[0-9]{6}$ ]]; then
    python audit_extraction.py --stock_code "$1"
else
    python audit_extraction.py --hash "$1"
    # python audit_extraction.py --verbose --hash "$1"
fi
