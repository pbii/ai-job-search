#!/bin/bash
# Watcher jawaban Muse. Dijalankan launchd tiap 2 menit (selama fase aktif).
# Cek ringan: apakah HEAD GitHub berubah? Hanya pull kalau berubah.
# Branch default repo ini adalah master (bukan main).
# Dijalankan dari mana saja: pindah dulu ke root repo (lokasi script ini),
# karena launchd tidak menjamin working directory di dalam repo.
cd "$(dirname "$0")/.." || { echo "watch-answers: repo tidak ketemu di $(dirname "$0")/.."; exit 1; }
# PATH eksplisit: launchd punya PATH minimal tanpa Homebrew, jadi git/agy
# bisa tidak ketemu saat watcher jalan otomatis (dugaan penyebab exit 126).
export PATH="/opt/homebrew/bin:/opt/homebrew/sbin:/usr/local/bin:$HOME/.local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
# Log supaya kegagalan berikutnya kelihatan (bukan diam-diam gagal lagi).
LOG_FILE="$HOME/Library/Logs/orchestration-watch.log"
mkdir -p "$(dirname "$LOG_FILE")"
exec >>"$LOG_FILE" 2>&1
echo "[$(date '+%Y-%m-%d %H:%M:%S %Z')] watch-answers jalan, HEAD lokal: $(git rev-parse --short HEAD 2>/dev/null || echo '?')"
REMOTE_SHA=$(git ls-remote origin HEAD | awk '{print $1}')
# .orchestration/ tidak ada di repo dan tidak di-track git — buat dulu,
# kalau tidak file last-seen-sha tidak pernah tertulis dan watcher akan
# menjalankan ulang run-phase.sh tiap 2 menit selamanya.
mkdir -p .orchestration
LOCAL_SHA=$(cat .orchestration/last-seen-sha 2>/dev/null || echo "")

if [ "$REMOTE_SHA" != "$LOCAL_SHA" ]; then
  git pull origin master
  echo "$REMOTE_SHA" > .orchestration/last-seen-sha
  # Kalau ANSWERS.md berubah sejak terakhir dibaca, jalankan lagi
  # prompt yang berstatus blocked-butuh-jawaban:
  ./orchestration/run-phase.sh orchestration/prompts
fi
