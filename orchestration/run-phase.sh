#!/bin/bash
# Loop utama orkestrasi (versi agy). Cara pakai, dari root repo:
#   ./orchestration/run-phase.sh orchestration/prompts
# Satu run = satu prompt. Berhenti di prompt pertama yang gagal / blocked.
# Branch default repo ini adalah master (bukan main).
# Worker: agy (Antigravity CLI) headless, bukan lagi OpenCode + DeepSeek.
set -e
mkdir -p logs orchestration
cd "$(git rev-parse --show-toplevel)"

# Model agy — isi dengan alias dari `agy models` (contoh: "gemini-3-pro").
# Bisa juga diisi lewat environment: AGY_MODEL="..." ./orchestration/run-phase.sh ...
AGY_MODEL="${AGY_MODEL:-gemini-4-hydrogen-high}"
if [ -z "$AGY_MODEL" ]; then
  echo "AGY_MODEL belum diisi. Jalankan 'agy models', pilih alias model, lalu isi AGY_MODEL di script ini atau export AGY_MODEL=<alias>."
  exit 1
fi
command -v agy >/dev/null 2>&1 || { echo "agy tidak ditemukan di PATH. Pastikan Antigravity CLI terinstall dan sudah login (sesi interaktif sekali)."; exit 1; }

for prompt in "$1"/*.md; do
  [ -e "$prompt" ] || { echo "Tidak ada prompt di $1, berhenti."; exit 0; }
  name=$(basename "$prompt" .md)
  # Lewati prompt yang sudah done/reviewed di QUEUE.md — supaya prompt lama
  # tidak dijalankan ulang tiap kali master berubah (pengganti hapus manual).
  # Hanya done/reviewed yang dilewati: blocked tetap berhenti (butuh jawaban),
  # in_progress/pending tetap dijalankan (boleh retry).
  QSTATUS=$(python3 orchestration/queue.py status "$name" 2>/dev/null || echo missing)
  if [ "$QSTATUS" = "done" ] || [ "$QSTATUS" = "reviewed" ]; then
    echo "=== Lewati $name — sudah $QSTATUS di QUEUE.md ==="
    continue
  fi
  echo "=== Menjalankan $name ==="
  git pull origin master

  branch="auto/$name"
  git checkout -B "$branch"
  # Tandai in_progress di QUEUE.md (tambah baris baru kalau belum ada).
  python3 orchestration/queue.py set "$name" in_progress "$branch" "" 2>/dev/null || true

  # Suntikkan jawaban Muse terakhir sebagai konteks
  CONTEXT=$(cat orchestration/ANSWERS.md 2>/dev/null || echo "(belum ada jawaban)")

  PROMPT_TEXT="$CONTEXT

---
Kerjakan prompt berikut:
$(cat "$prompt")"

  # agy headless: -p = satu prompt lalu keluar. Jangan jalankan `agy` polos
  # (itu membuka TUI interaktif dan akan menggantung otomatisasi).
  # --dangerously-skip-permissions = setujui semua tool (termasuk tulis file
  # dan jalanin command) tanpa minta izin — perlu untuk loop tanpa pengawasan.
  # --output-format json = hasil machine-readable (status + response + error).
  # Tanpa --print-timeout: default agy headless tidak ada batas waktu (0s),
  # jadi run coding yang lama tidak akan dipotong di tengah jalan.
  agy -p "$PROMPT_TEXT" \
    --model "$AGY_MODEL" \
    --dangerously-skip-permissions \
    --output-format json \
    > "logs/$name.json" 2> "logs/$name.err"
  RUN_EXIT=$?

  # Nilai hasil agy dari JSON (status resmi: SUCCESS/ERROR/CANCELED/
  # INTERRUPTED/INVALID/WAITING/RUNNING). Response teks disimpan ke
  # logs/$name.log (terbaca manusia).
  # WAITING = agent menunggu input (blocked, butuh jawaban) -> exit 2.
  # denied_actions dicek defensif (tidak ada di dok resmi, tapi kalau
  # field itu muncul dan tidak kosong, anggap blocked).
  AGY_CHECK=$(python3 - "logs/$name.json" "logs/$name.log" <<'PYEOF'
import json, sys
json_path, log_path = sys.argv[1], sys.argv[2]
try:
    with open(json_path) as f:
        data = json.load(f)
except Exception:
    print("BADJSON")
    sys.exit(0)
status = data.get("status", "")
denied = data.get("denied_actions") or []
response = data.get("response", "")
try:
    with open(log_path, "w") as f:
        f.write(response if isinstance(response, str) else str(response))
except Exception:
    pass
if status == "SUCCESS" and not denied:
    print("OK")
elif denied:
    print("BLOCKED:denied:" + str(len(denied)))
elif status == "WAITING":
    print("BLOCKED:waiting")
else:
    print("FAIL:" + str(status))
PYEOF
) || AGY_CHECK="BADJSON"

  if [ "$RUN_EXIT" -ne 0 ]; then
    echo "agy gagal di $name (exit $RUN_EXIT). Lihat logs/$name.err, berhenti."
    exit 1
  fi
  case "$AGY_CHECK" in
    OK)
      ;;
    BLOCKED:*)
      echo "AGENT BLOCKED di $name (${AGY_CHECK#BLOCKED:}) — lihat orchestration/INBOX.md, berhenti."
      # Catat blocked di QUEUE.md (hanya file kerja, tanpa commit/push:
      # run berikutnya tetap menjalankan ulang prompt ini setelah ada jawaban).
      python3 orchestration/queue.py set "$name" blocked-butuh-jawaban "$branch" "" 2>/dev/null || true
      exit 2
      ;;
    FAIL:*)
      echo "agy di $name selesai dengan status ${AGY_CHECK#FAIL:}. Lihat logs/$name.log dan logs/$name.err, berhenti."
      exit 1
      ;;
    BADJSON)
      echo "agy di $name tidak menghasilkan JSON valid. Lihat logs/$name.json, berhenti."
      exit 1
      ;;
    *)
      echo "Hasil agy di $name tidak dikenali ($AGY_CHECK), berhenti."
      exit 1
      ;;
  esac

  # Gate cepat (prototype): cek syntax file Python yang berubah + jalankan
  # hanya test yang berubah di run ini. Full suite (~27 mnt) sengaja
  # tidak dijalankan — jalankan manual bila perlu sebelum merge ke master.
  CHANGED_PY=$(git diff --name-only master...HEAD -- '*.py' 2>/dev/null)
  if [ -n "$CHANGED_PY" ]; then
    echo "$CHANGED_PY" | xargs python -m py_compile || { echo "SYNTAX GAGAL di $name, berhenti"; exit 1; }
  fi
  CHANGED_TESTS=$(git diff --name-only master...HEAD -- 'tests/**/*.py' 2>/dev/null)
  if [ -n "$CHANGED_TESTS" ]; then
    for f in $CHANGED_TESTS; do
      echo "Gate cepat: $f"
      python -m unittest discover -s "$(dirname "$f")" -p "$(basename "$f")" -t . || { echo "TEST GAGAL di $name ($f), berhenti"; exit 1; }
    done
  else
    echo "Gate cepat: tidak ada test yang berubah."
  fi

  git add -A
  git diff --cached --quiet || git commit -m "auto: $name"
  git push -u origin "$branch"
  # Tandai done di QUEUE.md beserta commit-nya, lalu push perubahan status itu.
  COMMIT_SHA=$(git rev-parse HEAD)
  python3 orchestration/queue.py set "$name" done "$branch" "$COMMIT_SHA" 2>/dev/null || true
  git add orchestration/QUEUE.md
  git diff --cached --quiet || git commit -m "chore(orchestration): mark $name done in QUEUE.md"
  git push origin "$branch"
  echo "=== Selesai $name — kirim commit hash ke Muse untuk review ==="
done
echo "=== Semua prompt di $1 selesai ==="
