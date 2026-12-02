#!/bin/bash
# Watcher jawaban Muse. Dijalankan launchd tiap 2 menit (selama fase aktif).
# Cek ringan: apakah HEAD GitHub berubah? Hanya pull kalau berubah.
# Branch default repo ini adalah master (bukan main).
cd "$(git rev-parse --show-toplevel)"
REMOTE_SHA=$(git ls-remote origin HEAD | awk '{print $1}')
LOCAL_SHA=$(cat .orchestration/last-seen-sha 2>/dev/null || echo "")

if [ "$REMOTE_SHA" != "$LOCAL_SHA" ]; then
  git pull origin master
  echo "$REMOTE_SHA" > .orchestration/last-seen-sha
  # Kalau ANSWERS.md berubah sejak terakhir dibaca, jalankan lagi
  # prompt yang berstatus blocked-butuh-jawaban:
  ./orchestration/run-phase.sh orchestration/prompts
fi
