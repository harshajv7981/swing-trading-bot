#!/bin/sh
# Push the Mac's NSE paper state to the nse-state branch, the way nse-momentum.yml's save step does,
# so a month the Mac booked from bhavcopies is what the next Actions run starts from. Commits only
# when something changed. The bhavcopies themselves stay in git-ignored data/raw/.
# A push still waiting after five minutes is stopped (on 2026-12-25 one held up the night for 87):
# the script fails, the nightly job notifies, and the next night starts from the branch's copy, so it
# books and pushes the same again.
cd "$(dirname "$0")/.." || exit 1
W="$(mktemp -d)/state"
git fetch -q origin nse-state && git worktree add -q --detach "$W" FETCH_HEAD || exit 1
for p in data/state/momentum_trial.json data/state/markets/nse runs/momentum-trial/report.md \
         runs/momentum-trial/scorecard.html runs/momentum-trial/brief-*.md; do
  [ -e "$p" ] || continue
  mkdir -p "$W/$(dirname "$p")"
  rsync -a --delete "$p" "$W/$(dirname "$p")/"
done
(cd "$W" && git add -A && { git diff --cached --quiet ||
  { git commit -q -m "nse-m6 Mac bhavcopy $(date -u +%Y-%m-%dT%H:%MZ)" &&
    perl -e 'alarm shift; exec @ARGV' "${PUSH_LIMIT:-300}" git push -q origin HEAD:nse-state; }; })
rc=$?
git worktree remove --force "$W"
exit $rc
