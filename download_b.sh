#!/usr/bin/env bash

stocks="601211 601229 601238 601688 601689 601727 601788 601800 601816 601818 601825 601838 601872"
for stock_code in $stocks; do
	echo ""
	echo "------------ $stock_code --------------"
	echo "---------------------------------"
	python enroll.py --delay 5,10 --fetch "$stock_code"
done


