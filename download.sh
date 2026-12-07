#!/usr/bin/env bash

stock_code=$1

python enroll.py --delay 5,10 --fetch "$stock_code"

