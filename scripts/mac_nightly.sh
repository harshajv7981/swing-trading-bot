#!/bin/sh
# The Mac's half of the nightly NSE job (LaunchAgent com.swingbot.momentum), every hour from 18:00
# to 23:00 IST, so a run that fails is made good by the next. What is already saved is skipped. The steps that need
# the day's final files, or should come once a night, wait for the 21:00 run (or the first after it): see $late.
# The paper trial books on GitHub Actions at 20:00 IST (.github/workflows/nse-momentum.yml);
# this pulls its results from the nse-state branch, then runs what stays private or needs
# the Mac: the real-money check (data/state/real_position.json) and the reminders.
cd "$(dirname "$0")/.." || exit 1
caffeinate -i -w $$ &   # no idle sleep until this script ends; a closed lid still sleeps the Mac
V=.venv/bin
today=$(date +%F)   # the night this run belongs to, even if it ends after midnight
late=no; [ "$(date +%H)" -ge 21 ] && late=yes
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
# Nightly NSE download (Harsha's standing decision, 2026-12-03, accepting NSE's terms): the bhavcopies
# and index closes eod2_data lacks, then a month-end it hasn't reached is booked from them
# (docs/research/momentum-paper-trial.md, Deviations) and the state goes to nse-state for Actions.
$V/swingbot-momentum update --data data/raw/eod2_data/daily --fetch --accept-nse-terms
# Q20's month-end company figures and picks (docs/research/quality-screen-prereg.md); never stops the night.
$V/python -m swingbot.quality || true
sh scripts/push_nse_state.sh || $V/python -c "from swingbot.momentum import notify; notify('Could not push the Mac NSE booking to nse-state: the next Actions run will not have it')"
# nsequant: tonight's bhavcopy, delivery and index-close files (same standing decision), the ledger rebuilt, and
# the real-data gate rerun; a failure notifies, never stops the night. NSE's corporate actions come first, so a
# split that takes effect today is in the ledger the gate reads; without them the gate runs on last night's.
$V/python scripts/fetch_corp_actions.py --accept-nse-terms >/dev/null ||
  $V/python -c "from swingbot.momentum import notify; notify('Could not fetch the corporate actions from NSE tonight; it tries again at the next run. See ~/Library/Logs/swingbot/momentum.log')"
if $V/python scripts/backfill_bhavcopy.py --accept-nse-terms --deliverables --indices --resume --end "$(date +%F)" >/dev/null &&
   $V/nsq ingest data/raw/nse_archive data/bronze >/dev/null &&
   $V/nsq indices data/raw/nse_archive data/raw/indices data/bronze >/dev/null; then
  $V/nsq ledger data/raw/corp_actions data/bronze data/raw/ca_ledger.csv --corrections config/ca_corrections.csv >/dev/null &&
  $V/nsq check data/bronze --ledger data/raw/ca_ledger.csv --allow config/reconcile_allow.csv \
    --canary RELIANCE --canary INFY --canary HDFC=2023-07-12 --canary MINDTREE=2022-11-22 \
    --canary GRUH=2019-10-15 --canary DHFL --canary JETAIRWAYS > data/raw/nsq_gate.json ||
    $V/python -c "from swingbot.momentum import notify; notify('nsequant gate failed tonight (data/raw/nsq_gate.json): a corporate action missing from the NSE list or not understood?')"
else
  $V/python -c "from swingbot.momentum import notify; notify('nsequant could not fetch or ingest the NSE files tonight')"
fi
# Every raw file must still match the SHA256 recorded when it was saved (nsequant.ingest.raw). A file
# downloaded by hand shows as unrecorded until `nsq manifest <folder>` records it.
$V/nsq manifest data/raw/nse_archive data/raw/indices data/raw/corp_actions --verify > data/raw/nsq_manifest.json ||
  $V/python -c "from swingbot.momentum import notify; notify('nsequant raw files changed, vanished or unrecorded (data/raw/nsq_manifest.json); a hand download? record it with nsq manifest')"
# The holdings' closes in tonight's bhavcopy, checked against NSE's own MCP server (swingbot.nse_mcp);
# never stops the night. Exit 1: a close differs or is missing there; 2: the server or files couldn't be read.
rc=0; [ $late = yes ] && { $V/python -m swingbot.nse_mcp; rc=$?; }
if [ $rc -eq 1 ]; then
  $V/python -c "from swingbot.momentum import notify; notify('A holding close in the bhavcopy differs from NSE MCP: see data/raw/nse_mcp_check.json')"
elif [ $rc -ne 0 ]; then
  $V/python -c "from swingbot.momentum import notify; notify('NSE MCP cross-check could not run tonight: see ~/Library/Logs/swingbot/momentum.log')"
fi
$V/swingbot-real check
shown=data/raw/reminders_shown
if [ $late = yes ] && [ "$(cat $shown 2>/dev/null)" != "$today" ]; then
  $V/python -m swingbot.reminders && echo "$today" > $shown
fi
# Fridays (or the week's last session): the two TradingAgents paper tests on Harsha's Claude plan; notifies by itself.
# A later run tries only the stocks still without a call.
[ $late = yes ] && sh scripts/agents_weekly.sh
# What git ignores and can't be fetched again, copied to ~/swingbot-backup.
zsh scripts/backup_state.sh ||
  $V/python -c "from swingbot.momentum import notify; notify('The nightly backup to ~/swingbot-backup failed: see ~/Library/Logs/swingbot/momentum.log')"
# Last month's company results, their figures and today's sector lists, once a month; last, because it can take an hour.
if [ $late = yes ]; then sh scripts/monthly_filings.sh; fi
