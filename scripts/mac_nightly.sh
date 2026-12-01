#!/bin/sh
# The Mac's half of the nightly NSE job (LaunchAgent com.swingbot.momentum, 21:00 IST).
# The paper trial books on GitHub Actions at 20:00 IST (.github/workflows/nse-momentum.yml);
# this pulls its results from the nse-state branch, then runs what stays private or needs
# the Mac: the real-money check (data/state/real_position.json) and the reminders.
cd "$(dirname "$0")/.." || exit 1
V=.venv/bin
before=$(ls runs/momentum-trial/brief-*.md 2>/dev/null)
if git fetch -q origin nse-state && git archive FETCH_HEAD | tar -x; then
  after=$(ls runs/momentum-trial/brief-*.md 2>/dev/null)
  if [ "$before" != "$after" ]; then
    $V/python -c "import sys; from swingbot.momentum import notify; notify('New monthly stock list for your adviser: ' + sys.argv[1])" "$(echo "$after" | tail -1)"
  fi
else
  $V/python -c "from swingbot.momentum import notify; notify('Could not fetch the nse-state branch: the paper results here are stale')"
fi
# Fresh closes for the real-money check; a failed pull notifies by itself.
$V/python -c "from pathlib import Path; from swingbot.momentum import pull; pull(Path('data/raw/eod2_data/daily'))"
$V/swingbot-real check
$V/python -m swingbot.reminders
