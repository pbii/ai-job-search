#!/bin/bash
# Loop utama orkestrasi. Cara pakai, dari root repo:
#   ./orchestration/run-phase.sh orchestration/prompts
# Satu run = satu prompt. Berhenti di prompt pertama yang gagal / blocked.
# Branch default repo ini adalah master (bukan main).
set -e
mkdir -p logs orchestration
cd "$(git rev-parse --show-toplevel)"

for prompt in "$1"/*.md; do
  [ -e "$prompt" ] || { echo "Tidak ada prompt di $1, berhenti."; exit 0; }
  name=$(basename "$prompt" .md)
  echo "=== Menjalankan $name ==="
  git pull origin master

  branch="auto/$name"
  git checkout -B "$branch"

  # Suntikkan jawaban Muse terakhir sebagai konteks
  CONTEXT=$(cat orchestration/ANSWERS.md 2>/dev/null || echo "(belum ada jawaban)")

  opencode run --auto \
    --model 9router/oc/deepseek-v4.1-flash-free \
    --format json \
    "$CONTEXT

---
Kerjakan prompt berikut:
$(cat "$prompt")" | tee "logs/$name.log"
  RUN_EXIT=${PIPESTATUS[0]}

  if [ "$RUN_EXIT" -eq 2 ]; then
    echo "AGENT BLOCKED di $name — lihat orchestration/INBOX.md, berhenti."
    exit 2
  fi
  if [ "$RUN_EXIT" -ne 0 ]; then
    echo "opencode run gagal di $name (exit $RUN_EXIT), berhenti."
    exit 1
  fi

  # Gate independen: test harus hijau, dicek script — bukan kata agent
  python -m unittest discover -s tests -t . || { echo "TEST GAGAL di $name, berhenti"; exit 1; }

  git add -A
  git diff --cached --quiet || git commit -m "auto: $name"
  git push -u origin "$branch"
  echo "=== Selesai $name — kirim commit hash ke Muse untuk review ==="
done
echo "=== Semua prompt di $1 selesai ==="
