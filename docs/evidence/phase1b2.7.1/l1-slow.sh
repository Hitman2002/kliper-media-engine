#!/bin/sh
trap "sleep 1; exit 0" TERM
sleep 30 & wait
