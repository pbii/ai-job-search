# Prompt Fase 2.2 — Apply dengan persetujuan dulu (approve-first, tanpa auto-apply)

## Konteks (terverifikasi ke repo, HEAD 2756d8c)

- Alur apply sudah ada: CLI `apply` (`jobsearch/commands.py:33`, AgentCommand ke `.claude/commands/apply.md`); workflow drafter-reviewer memakai skill `job-application-assistant` (SKILL.md + 10 file: profil kandidat, gaya tulis, evaluasi, template CV, template cover letter, interview prep, form, web research, echo traps). Alur itu: evaluasi fit → tailor CV (`cv/main_<company>_<role>.tex`) → tulis cover letter (`cover_letters/cover_<company>_<role>.tex`) → compile + inspeksi PDF (Step 5, wajib) → checklist verifikasi (Step 6) → catat lamaran (Step 6b, ada field `decision`).
- Portal: `GET /apply` + `POST /apply` (`portal/app.py:811-829`) → `pipeline.run_apply` (`portal/pipeline.py:120`) → `_execute("apply", [url])`. Template `apply.html:8` sudah menyatakan: "Lamaran dikirim manual oleh Anda. Portal ini tidak memiliki tombol kirim otomatis dan tidak mengirim email atau aplikasi apa pun." Tombolnya "Siapkan lamaran"; setelah job selesai, tampil tautan unduh CV + cover letter.
- **Keputusan pengguna (3 Des 2026): APPROVE DULU, jangan auto-apply.** Keputusan kirim tetap di tangan pengguna; sistem hanya memudahkan mempertajam CV ke masing-masing perusahaan.
- Gap yang diisi prompt ini (bukan drafting ulang):
  1. Tidak ada aksi "Siapkan lamaran" dari lowongan yang sudah di-rank/shortlist — halaman Rank tidak punya tautan apply; `/apply` hanya menerima URL yang ditempel manual.
  2. Tidak ada status approve-first yang terstruktur. Tracker (`jobsearch/finalize.py:92-93`) hanya mengenal status `{"new", "skipped", "expired"}`; tidak ada status lamaran `drafted` → `approved` → `applied` / `skipped` di portal, dan tidak ada UI untuk me-review draf yang sudah di-tailor lalu menyetujuinya secara eksplisit.

## Yang dibangun

1. **Siapkan lamaran dari lowongan yang di-rank:** dari halaman Rank (atau lowongan shortlist), aksi "Siapkan lamaran" memulai alur apply untuk URL lowongan itu — tanpa tempel URL manual. Tetap bisa juga lewat `/apply` dengan URL seperti sekarang.
2. **Review + approve di portal:** setelah draf siap, portal menampilkan CV + cover letter yang sudah di-tailor (pratinjau/unduh) beserta ringkasan 3–5 keputusan tailoring-nya, dan pengguna secara eksplisit menyetujui (Approve) atau melewati (Skip) / minta perubahan. Status lamaran terlacak: `drafted` → `approved` → `applied` (setelah pengguna mengirim manual) / `skipped`.
3. **Tandai terkirim manual:** setelah pengguna mengirim lamaran sendiri lewat form/email perusahaan, ia bisa menandai lamaran itu `applied` di portal. Portal TIDAK PERNAH mengirim lamaran atau email sendiri.
4. Status lamaran harus bertahan setelah restart (state di file, bukan memori).

## Batasan

- **JANGAN tambahkan auto-send / auto-submit dalam bentuk apa pun.** Portal tidak boleh mengirim lamaran atau email atas nama pengguna. Ini batas keras dari keputusan pengguna. Kalau ada jalur kode yang mengirim, hapus.
- Jangan ubah logika drafting di `.claude/` (skill sudah men-tailor CV + cover letter). Prompt ini tentang workflow approval di portal + pelacakan status, bukan menulis ulang drafting. Bila butuh command CLI baru, ikuti pola command yang sudah ada (`commands.py` + file `.claude/commands/`). Jangan duplikasi spesifikasi workflow ke tempat lain (AGENTS.md: `.claude/` adalah single source of truth).
- CLI tetap stdlib-only (tanpa dependensi baru). Bila butuh dependensi baru untuk portal, tambahkan ke `portal/requirements.txt` dan dokumentasikan.
- Jangan tulis data pribadi apa pun (nama, email, API key) ke file state/log.
- Ikuti guideline form/layout yang berlaku (`docs/form-layout-guideline.md`): tombol aksi utama tetap pakai FAB bila ada di halaman yang disentuh; ukuran tombol standar 11rem.
- Persetujuan harus eksplisit (aksi sadar pengguna, bukan otomatis). Draf tidak boleh berstatus `approved` secara default.

## Kriteria terima

- `python -m unittest discover -s tests -t .` lolos penuh; tambah test: siapkan lamaran dari lowongan rank memanggil apply dengan URL lowongan itu; status draf `drafted` setelah run; approve mengubah status jadi `approved`; skip mengubah status jadi `skipped`; tandai `applied` setelah kirim manual jalan; tidak ada jalur kode yang mengirim email/lamaran.
- Dari lowongan yang di-rank, "Siapkan lamaran" memulai alur apply tanpa tempel URL.
- Portal menampilkan CV + cover letter hasil tailor beserta keputusan tailoring, dan kontrol approve/skip berfungsi.
- Status lamaran bertahan setelah restart.
- Perbarui `portal/README.md` (bagian apply/approval) dan `docs/form-layout-guideline.md` bila ada aturan baru.
