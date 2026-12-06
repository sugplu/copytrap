#!/bin/bash
# Double-click to start CopyTrap and open the teacher library. Close the window to stop it.
cd "$(dirname "$0")" || exit 1
( sleep 2; open "http://127.0.0.1:7410/" ) &
exec python3 server.py --classroom
