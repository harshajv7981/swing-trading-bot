#!/bin/zsh
# Copy the forward-test records that git ignores (and so exist once) to a second folder on this Mac.
#
#   scripts/backup_state.sh              # to ~/swingbot-backup
#   SWINGBOT_BACKUP_DIR=/some/dir scripts/backup_state.sh
#
# Not iCloud Drive: macOS refuses it to scheduled jobs ("Operation not permitted", 2026-12-25). This copy
# saves a deleted or overwritten file, not a lost Mac or a dead disk. For a copy off the Mac, run by hand:
#   SWINGBOT_BACKUP_DIR="$HOME/Library/Mobile Documents/com~apple~CloudDocs/swingbot-backup" zsh scripts/backup_state.sh
#
# What: data/state (M6 and paper ledgers, agent calls, Dhan books), runs (every study's results and the
# trial registry; not kronos and weekly-rules, 250 MB of old outputs), and the inputs made or exported by
# hand: corporate-action exports, index files, the ledger and the sector map. About 45 MB. Not the NSE and
# eod2 downloads (2.5 GB, can be fetched again), nor alpaca_raw.jsonl (account details; the US trial
# keeps its state on the us-trial-state branch). Nothing is published.
#
# <dest>/latest is a mirror that never deletes. A file that changed or was removed here keeps its
# older copy in <dest>/changed/<date-time>/, one per run, so a bad overwrite is not copied over the only good one.
# The Mac's nightly job runs it (scripts/mac_nightly.sh).
set -eu
REPO=${0:A:h:h}
DEST=${SWINGBOT_BACKUP_DIR:-$HOME/swingbot-backup}
[[ -d ${DEST:h} ]] || { echo "backup: ${DEST:h} does not exist; set SWINGBOT_BACKUP_DIR" >&2; exit 1; }
cd "$REPO"
now=$(date +%F-%H%M%S)
mkdir -p "$DEST/latest" "$DEST/changed/$now"
rsync -ac --backup --backup-dir="$DEST/changed/$now" \
  --exclude alpaca_raw.jsonl --exclude .DS_Store \
  --exclude /runs/kronos --exclude /runs/weekly-rules --exclude /runs/momentum-trial/code \
  data/state runs data/raw/corp_actions data/raw/indices data/raw/ca_ledger.csv data/raw/sector_map.csv "$DEST/latest/"
rmdir "$DEST/changed/$now" 2>/dev/null || true
echo "backup: $(find "$DEST/latest" -type f | wc -l | tr -d ' ') files in $DEST/latest"
