#!/usr/bin/env bash

stock_code=$1

python sina_download.py --delay 5,10 --fetch "$stock_code"

