#!/bin/bash
# Double-click in Finder: opens Terminal and runs the daily scan.
DIR="$(cd "$(dirname "$0")" && pwd)"
"$DIR/scripts/pa"
echo
read -r -p "Press Enter to close..."
