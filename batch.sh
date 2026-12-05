#!/usr/bin/env bash

stocks="601398 688256 688506 600570 600585 002304 002371"
# 600104 
stocks="601318 300661 300760 300803 300832 300866 601456 601607 601618 601658 600061 600089 688041 688047 688072"

for stock_code in $stocks ; do
	echo ------ $stock_code ------------
	# python sina_download.py --delay 5,10 --fetch "$stock_code" && sleep 10
	# python sina_download.py "$stock_code"
	python run.py "$stock_code"
done

