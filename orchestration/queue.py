#!/usr/bin/env python3
"""Helper QUEUE.md orkestrasi: baca/ubah status prompt. Stdlib only.

Penggunaan (dari root repo):
  python3 orchestration/queue.py status <nama-prompt>
      -> cetak status (pending/in_progress/blocked-butuh-jawaban/done/reviewed)
         atau "missing" kalau barisnya belum ada. Selalu exit 0.
  python3 orchestration/queue.py set <nama-prompt> <status> [branch] [commit]
      -> ubah baris yang ada, atau tambah baris baru (nomor lanjut) kalau
         belum ada. Branch/commit kosong ditulis "—" seperti format QUEUE.md.
         Hanya Muse yang boleh mengubah done menjadi reviewed (aturan QUEUE.md).
"""
import sys
from pathlib import Path

QUEUE = Path(__file__).resolve().parent / "QUEUE.md"
STATUSES = {"pending", "in_progress", "blocked-butuh-jawaban", "done", "reviewed"}


def parse_row(line):
    # "| 1 | `fase-2-1-cron-refresh` | pending | — | — | catatan |"
    if not line.startswith("|"):
        return None
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) < 6 or not cells[0].isdigit():
        return None
    return cells


def find(lines, name):
    for i, line in enumerate(lines):
        cells = parse_row(line)
        if cells and cells[1].strip("`") == name:
            return i, cells
    return None, None


def main(argv):
    if len(argv) < 3 or argv[1] not in ("status", "set"):
        print("pakai: queue.py status <nama> | queue.py set <nama> <status> [branch] [commit]",
              file=sys.stderr)
        return 1
    cmd, name = argv[1], argv[2]
    lines = QUEUE.read_text().splitlines() if QUEUE.exists() else []
    idx, cells = find(lines, name)
    if cmd == "status":
        print(cells[2] if cells else "missing")
        return 0
    # set
    status = argv[3]
    if status not in STATUSES:
        print(f"status tidak dikenal: {status} (harus salah satu: {', '.join(sorted(STATUSES))})",
              file=sys.stderr)
        return 1
    branch = argv[4] if len(argv) > 4 and argv[4] else "—"
    commit = argv[5] if len(argv) > 5 and argv[5] else "—"
    if cells is not None:
        notes = cells[5]
        lines[idx] = f"| {cells[0]} | `{name}` | {status} | {branch} | {commit} | {notes} |"
    else:
        n = 1
        for line in lines:
            c = parse_row(line)
            if c:
                n = max(n, int(c[0]) + 1)
        lines.append(f"| {n} | `{name}` | {status} | {branch} | {commit} | — |")
    QUEUE.write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
