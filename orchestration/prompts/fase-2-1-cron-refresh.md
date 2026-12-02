# Prompt Fase 2.1 — Penjadwalan scrape otomatis (cron refresh lowongan)

## Konteks (terverifikasi ke repo, HEAD e2e293d)

- Belum ada scheduler di repo: tidak ada referensi cron/apscheduler di `jobsearch/` maupun `portal/`.
- Alur scrape yang sudah ada: CLI `jobsearch` punya command `scrape` (`jobsearch/commands.py:22`, AgentCommand ke `.claude/skills/job-scraper/SKILL.md`); state dedup di `seen_jobs.json` (ditulis finalizer, `jobsearch/finalize.py`); portal punya `JobRunner` (`portal/jobs.py`) dengan `submit/get/latest` dan endpoint `GET /api/jobs/{job_id}`.
- Rencana (§4 Fase 2): cron 2–4 jam untuk refresh lowongan. Auto-apply, notifikasi email, dan gmail-sync adalah prompt terpisah sesudah ini — JANGAN dikerjakan di sini.

## Yang dibangun

1. Penjadwal scrape otomatis: jalankan alur `scrape` yang sudah ada secara berkala, tanpa menduplikasi logika scrape. Interval default 3 jam, bisa diubah pengguna (rentang 1–12 jam) lewat Settings portal.
2. Status penjadwal terlihat di portal: terakhir jalan, berikutnya kapan, hasil run terakhir (jumlah lowongan baru), dan tombol "Jalankan sekarang" + "Hentikan".
3. Penjadwal harus bertahan setelah restart (state di file, bukan memori), dan tidak boleh menjalankan dua scrape bersamaan (lock/skip bila run sebelumnya masih jalan).
4. HANYA scrape. Jangan tambahkan rank, apply, kirim, atau notifikasi email di prompt ini.

## Batasan

- Jangan ubah logika scrape, dedup, atau scoring yang sudah ada; panggil jalur yang sama dengan command `scrape`.
- CLI tetap stdlib-only (tanpa dependensi baru). Bila butuh dependensi baru untuk portal, tambahkan ke `portal/requirements.txt` dan dokumentasikan.
- Jangan ubah `.claude/` kecuali bila command CLI baru ditambahkan — ikuti pola command yang sudah ada (`commands.py` + file `.claude/commands/`). Jangan duplikasi spesifikasi workflow ke tempat lain (AGENTS.md: `.claude/` adalah single source of truth).
- Jangan tulis data pribadi apa pun (nama, email, API key) ke file state/log.
- Hormati rate limit sumber pencarian: interval minimum 1 jam; bila scrape gagal karena rate limit, jadwalkan ulang tanpa membanjiri (backoff, jangan retry rapat).
- Ikuti guideline form/layout yang berlaku (`docs/form-layout-guideline.md`): tombol aksi utama tetap pakai FAB bila ada di halaman yang disentuh; ukuran tombol standar 11rem.

## Kriteria terima

- `python -m unittest discover -s tests -t .` lolos penuh; tambah test: interval di-parse benar, tidak ada dua run bersamaan, scrape dipanggil tepat sekali per tick, state bertahan setelah restart, tombol manual trigger jalan.
- Scrape terjadwal menghasilkan lowongan baru di `seen_jobs.json` tanpa duplikat (verifikasi manual 1 run).
- Portal menampilkan status penjadwal (terakhir/berikutnya/hasil) dan tombol jalan/henti berfungsi.
- Perbarui `portal/README.md` (bagian penjadwal) dan `docs/form-layout-guideline.md` bila ada aturan baru.
