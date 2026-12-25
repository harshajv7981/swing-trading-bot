#!/bin/sh
# The two weekly TradingAgents paper tests, from mac_nightly.sh, through the Anthropic API: the engine both
# preregs count (change notes of 2026-11-13). Paper only, no orders. Does nothing on other nights.
#   Mid-cap: every Friday, a market holiday too, because its decision dates must be 7 days apart.
#   Large-cap: the week's last session, normally Friday. It goes first: it only accepts today's date.
# Each run stops at $3 (--max-usd). It never falls back to the skill: a week the API can't run is a missed week.
# The key is one line in .env (git-ignored), ANTHROPIC_API_KEY=...; never export it in the shell.
cd "$(dirname "$0")/.." || exit 1
V=.venv/bin
say() { $V/python -c "import sys; from swingbot.momentum import notify; notify(sys.argv[1])" "$1"; }
large=no; mid=no
$V/python -c "import sys; from datetime import date; from swingbot.risk.calendar import NSECalendar
sys.exit(not NSECalendar.load().is_last_of_week(date.today()))" && large=yes
[ "$(date +%u)" = 5 ] && mid=yes
[ $large$mid = nono ] && exit 0
if ! grep -Eq '^(export )?ANTHROPIC_API_KEY=.+' .env 2>/dev/null; then
  say 'TradingAgents tests did not run: no ANTHROPIC_API_KEY line in .env. This week is missed unless it is added and scripts/agents_weekly.sh is run before midnight.'
  exit 1
fi
rc=0
if [ $large = yes ]; then
  $V/swingbot-refresh --only prices news --tickers $($V/python -c "from swingbot.agent_calls import WATCHLIST; print(*WATCHLIST)") \
    NIFTY50 NIFTYFMCG GOLDBEES USDINR INDIAVIX || echo "large-cap refresh failed; a stock without prices gets no call"
  $V/swingbot-agent-calls run --any-day || { rc=1; say 'Large-cap TradingAgents test: a stock got no call today. See ~/Library/Logs/swingbot/momentum.log; scripts/agents_weekly.sh run before midnight tries only the missing ones.'; }
fi
if [ $mid = yes ]; then
  $V/swingbot-refresh --only news --tickers $($V/python -c "from swingbot.agents_trial import STOCKS; print(*STOCKS)") || echo "mid-cap news refresh failed; the fallback news is what is on disk"
  $V/swingbot-agents run || { rc=1; say 'Mid-cap TradingAgents test: a stock got no rating this week. See ~/Library/Logs/swingbot/momentum.log; scripts/agents_weekly.sh run before midnight tries only the missing ones.'; }
fi
zsh scripts/backup_state.sh || echo "backup failed: is iCloud Drive reachable from this job?"
exit $rc
