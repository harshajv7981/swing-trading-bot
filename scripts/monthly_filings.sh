#!/bin/sh
# Once a month, from mac_nightly.sh: last month's results lists, the XBRL results files they name, and today's
# sector lists, then the two tables built from the first two. A step that fails notifies and the whole is
# tried again the next night; what was already saved is skipped. The night after a results month takes
# about an hour (one request at a time). Only collects: no study reads any of it by itself.
# The sector map is not rebuilt: a study does that, so an old one is not changed under it.
cd "$(dirname "$0")/.." || exit 1
V=.venv/bin
done=data/raw/monthly_filings_done
month=$(date +%Y-%m)
[ "$(cat "$done" 2>/dev/null)" = "$month" ] && exit 0
if $V/python scripts/fetch_results.py --accept-nse-terms --list Integrated &&
   $V/python scripts/fetch_results.py --accept-nse-terms --list BoardMeeting &&
   $V/python scripts/fetch_sector_lists.py --accept-nse-terms --today &&
   $V/python scripts/fetch_xbrl.py --accept-nse-terms --start "$(date -v-3m +%Y-%m-01)" --end "$(date +%F)" &&
   $V/nsq filings data/raw/results data/bronze --ledger data/raw/ca_ledger.csv &&
   $V/nsq fundamentals data/raw/results data/raw/xbrl data/bronze --ledger data/raw/ca_ledger.csv &&
   $V/nsq manifest data/raw/results data/raw/xbrl data/raw/sectors --verify >/dev/null; then
  echo "$month" > "$done"
else
  $V/python -c "from swingbot.momentum import notify; notify('The monthly results and sector download failed; it tries again tomorrow night. See ~/Library/Logs/swingbot/momentum.log')"
fi
