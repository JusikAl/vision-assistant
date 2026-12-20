#!/bin/sh
# Runs on the phone (adb shell sh ...): starts and stops detection so that the
# camera setups of a CAMERA_SETUP=a,b,c,d build take turns, and measures who
# uses the cores in each run. The app must be in front, detection off.
#   camera_setup_run.sh <runs> <seconds per run> <folder with cpu_use>
i=0
while [ $i -lt "$1" ]; do
  input tap 360 1452
  sleep 7
  echo "run $i $(date +%H:%M:%S) $(dumpsys battery | grep temperature | tr -d ' ')"
  "$3/cpu_use" 8 400 > "$3/cpu_$i.txt"
  sleep $(($2 - 16))
  input tap 360 1452
  sleep 5
  i=$((i + 1))
done
echo finished
