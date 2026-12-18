# Panduan & Inventarisasi Microcopy Portal

Dokumen ini menetapkan standar microcopy dan hierarki tipografi untuk seluruh
antarmuka web `lamarin.ai` (`portal/templates/*.html` dan pesan tampilan di
`portal/*.py`). Setiap perubahan atau penambahan fitur baru wajib mengikuti
panduan ini.

---

## 1. Bahasa dan Tata Bahasa

1. **Bahasa utama:** Bahasa Indonesia yang jelas, lugas, dan tidak bertele-tele.
2. **Sapaan pengguna:** Selalu gunakan **"Anda"** di seluruh layar (banner,
   penjelasan, label bantuan, pesan error, dan FAQ). Hindari campuran "kamu"
   atau kata ganti orang pertama kecuali pada tautan menu yang dikunci
   kontrak uji (`Profil saya`).
3. **Kapitalisasi & Nama Brand:** Gunakan **sentence case** untuk judul bagian, label field,
   opsi pilihan, placeholder, dan teks tombol. Huruf kapital hanya dipakai di
   awal kalimat, nama diri, merek/produk (`Notion`, `GitHub`, `Gmail`),
   serta singkatan baku (`CV`, `PDF`, `URL`, `HTML`, `LLM`, `SERP`, `API`, `ATS`,
   `STAR`, `ToS`, `CSRF`). Penulisan nama brand produk selalu **`lamarin.ai`**
   (huruf kecil semua, dengan `.ai`, tanpa variasi lain).
4. **Tanda baca:**
   - Kalimat lengkap (bantuan field, alert, empty state, catatan penjelasan)
     diakhiri titik (`.`).
   - Label singkat, judul halaman/bagian, header tabel, dan teks tombol
     **tidak** diakhiri titik.

### Istilah Teknis Umum yang Diterima

Istilah teknis berikut dipertahankan konsisten bila belum memiliki padanan
singkat yang lebih akrab di lingkungan kerja pengembangan perangkat lunak:
`Dashboard`, `Scrape`, `Rank`, `Apply`, `Interview`, `Outcome`, `Report`,
`Salary`, `Verify`, `Portals`, `Templates`, `Integrations`, `Settings`,
`Pricing`, `URL`, `CV`, `cover letter`, `PDF`, `HTML`, `STAR`, `ATS`, `LLM`,
`SERP`, `API`, `Bearer`, `CSRF`, `GitHub`, `Gmail`, `Notion`, `Dummy`,
`Approve-first`, `Shortlist`, `Tier`, `ToS`.

---

## 2. Kamus Istilah Baku (Satu Konsep, Satu Istilah)

| Konsep | Istilah Baku | Istilah yang Dihindari |
|---|---|---|
| Pengguna portal | Anda | kamu, user (pada teks UI) |
| Tautan web lowongan / portal | `URL lowongan` / `URL portal` | `Alamat lowongan`, `Alamat halaman portal` |
| Surat pengantar lamaran | `cover letter` | surat lamaran kerja (campuran) |
| Halaman tinjau persetujuan | `Tinjau` (`Tinjau & setujui`) | `Review` (pada tautan/aksi UI) |
| Daftar hasil pemindaian lowongan | `Lowongan ditemukan` | `Kandidat` (pada daftar lowongan `scrape.html`) |
| Status favorit pada pemeringkatan | `Shortlist` | `Shortlisted` |
| Kembali ke pemeriksaan PDF | `Periksa PDF` | `Verifikasi file` |
| Mode persetujuan sebelum melamar | `Approve-first` (tinjau & setujui dulu) | `Auto-apply` |
| Nilai boolean di tabel | `Ya` / `Tidak` | `ya` / `tidak` |
| Penanda mode simulasi | `Dummy` (`(Dummy)` pada tombol/teks) | `Fake`, `Mock gateway` (pada UI publik) |

---

## 3. Skala dan Hierarki Teks (`portal/static/style.css`)

Seluruh template wajib memakai kelas CSS standar dari `portal/static/style.css`
agar hierarki visual seragam dan teks bantuan selalu lebih kecil dari teks isi:

| Tingkat | Elemen / Kelas CSS | Ukuran | Bobot |
|---|---|---|---|
| Judul hero (landing) | `.hero h1` | `clamp(2rem, 6vw, 3.8rem)` | `700` |
| Judul halaman aplikasi | `.topbar-title` (`h1`), `.auth-card h1` | `clamp(1.24rem, 2.3vw, 1.52rem)` / `clamp(1.55rem, 5vw, 2.1rem)` | `700` |
| Judul bagian | `.section h2`, `.stat-section-head h2` | `clamp(1.06rem, 1.9vw, 1.24rem)` | `700` |
| Judul kartu / fieldset | `.card-head h2`, `.form legend` | `1.04rem` / `1rem` | `700` |
| Sub-judul kartu | `.card-head h3`, `.section h3` | `0.98rem` | `700` |
| Sub-bagian item | `.section h4` / `.review-subhead` | `0.9rem` / `0.86rem` | `700` |
| Teks isi utama | `body`, `p`, `td`, `li` | `0.925rem` | `500` |
| Tombol aksi | `.button` | `0.86rem` | `600` |
| Label form | `.form label` | `0.82rem` | `600` |
| Teks bantuan & metadata | `.field-help`, `.source-note`, `.card-meta`, `small` | `0.78rem` | `500` |
| Penanda field wajib | `.field-flag` | `0.9em` | `700` |

Aturan ketetapan skala: `.topbar-title (h1) > .section h2 > .card-head h3 > body > .field-help / .card-meta / small` pada semua ukuran viewport.

---

## 4. Pola Sistemik

1. **Pesan error (`.alert--error`):** Mengikuti pola dua bagian:
   `<Apa yang terjadi>. <Apa yang harus dilakukan pengguna>.`
   Contoh: `URL portal wajib diisi. Tempel URL halaman pencarian portal terlebih dahulu.`
2. **Penanda field wajib:** Gunakan `<span class="field-flag" title="Wajib diisi" aria-hidden="true">*</span>` tepat
   di sebelah teks `<label>` (tanpa spasi pemisah) untuk setiap `<input required>`, `<select required>`,
   atau `<textarea required>`. Field tidak wajib tidak perlu memakai akhiran `(opsional)`.
3. **Tombol aksi (CTA):** Selalu diawali kata kerja imperatif yang konsisten
   untuk aksi sejenis (`Simpan`, `Masuk`, `Daftar`, `Keluar`, `Unduh`, `Periksa PDF`,
   `Siapkan lamaran`, `Setujui draf`, `Tandai terkirim`, `Lewati`, `Tinjau`,
   `Hubungkan Notion (Dummy)`, `Putuskan Notion`, `Sinkronkan data lamaran (Dummy)`).
   Sertakan `data-busy-label="…"` bila memicu aksi form asinkron/navigasi.
4. **Empty state (`.empty`):** Gunakan satu kalimat singkat dan faktual tanpa
   pengantar menggurui (mis. `Belum ada riwayat lamaran.`, `Belum ada lowongan yang dinilai.`).
5. **Format tanggal dan angka:** Tanggal memakai format ISO `YYYY-MM-DD` (atau
   `YYYY-MM-DD HH:MM` bila menyertakan jam). Angka memakai digit standar (mis.
   `5/5`, `8 jam`, `1–2 menit`).

---

## 4B. Tata Letak, Spasi, dan Proporsi Komponen

Aturan spasi, pembungkus kartu, penyelarasan form, dan proporsi tabel berikut wajib diterapkan secara seragam pada seluruh template menu portal di `portal/templates/` serta kelas utilitas di `portal/static/style.css`:

1. **Ritme section dan card halaman (`.section`, `.card`):**
   - Section tingkat atas pertama pada `.content-inner` tidak boleh memiliki jarak atas ganda (`margin-top: 0`).
   - Jarak vertikal antar section tingkat atas seragam menggunakan token `--space-section` (`clamp(1.25rem, 2.5vw, 1.5rem)`), termasuk `.card--result` dan `.card--job` (sertakan kelas `.section` pada kartu hasil).
   - Section bersarang di dalam `.card` (`.card .section`) memakai ritme internal lebih rapat (`margin-top: 1.25rem`) agar tidak terasa lebih renggang daripada jarak antar-card di luarnya.
   - Seluruh `.card` memakai padding standar `--space-card` dan `.card-head` memakai `margin-bottom: 1rem` sebagai pemisah baku ke isi kartu.
2. **Simetri card-first untuk seluruh form menu:**
   - Setiap form utama di halaman menu terautentikasi wajib dibungkus di dalam `<section class="section card">` dengan `<div class="card-head"><h2>...</h2></div>` (kecuali pemicu aksi cepat `.fab`). Form utama tidak boleh diletakkan telanjang di atas latar kanvas halaman.
   - `<form class="form">` tidak menambahkan `margin-top` saat menjadi anak pertama kontainer atau berada tepat setelah `.card-head` / `.alert`.
   - Untuk form 1-field + 1 tombol aksi utama (mis. `URL halaman portal`, `URL lowongan`, `Label token`, `Database ID`, `Ketik HAPUS AKUN`), gunakan tata letak baris horizontal simetris `.form-row--inline` (`1fr auto` sejajar di desktop, otomatis penuh/bertumpuk di layar `<= 768px`) sehingga tidak menyisakan ruang kosong lebar di sebelah tombol submit.
   - Grid 2 atau 3 kolom (`.field-grid`, `.field-grid--3`) bersifat independen terhadap `.form`, menggunakan `align-items: start` dan `gap: 1rem 1.25rem`, serta memastikan seluruh `.field` memiliki `min-width: 0; align-content: start;`.
   - Jangan menggabungkan `.field` dengan `.form-actions` dalam satu elemen; gunakan `.form-row--inline` untuk tombol sejajar input atau `.form-actions` sebagai baris aksi tersendiri di bawah grid.
   - Baris tombol sekunder tepat setelah form di dalam kartu memakai `.actions` atau `.actions.actions--end` dengan jarak `margin-top: 0.75rem` saat berurutan langsung setelah `.form`.
3. **Proporsi tabel & pembungkusan teks:**
   - Tabel me-reset `overflow-wrap: normal` agar tidak mematahkan kata secara paksa di tengah kata akibat `body { overflow-wrap: anywhere; }`.
   - Header kolom (`th`) memakai `white-space: nowrap` agar judul kolom tidak terpotong ke bawah. Sel prose (`td` / `.col-prose`) memakai `overflow-wrap: break-word` dan `vertical-align: top`.
   - Setiap tabel wajib menentukan kelas proporsi kolom melalui `<colgroup>` atau `<th>`:
     - `.col-fit`: lebar mengikuti konten singkat (`width: 1%; white-space: nowrap;`) untuk adapter, tingkat, skor, tipe, versi, tanggal, atau tautan pendek.
     - `.col-status`: lebar terukur untuk status teks beserta catatan singkat (`min-width: 9rem; width: 15%;`).
     - `.col-meta`: lebar menengah untuk nama portal/file/perusahaan/invoice (`width: 22%`).
     - `.col-prose`: kolom deskripsi/catatan/alasan terluas yang menyerap ruang tersisa (`overflow-wrap: break-word`).
     - `.col-actions`: kolom aksi inline di ujung tabel (`width: 1%; white-space: nowrap;`), seluruh `<form>` di dalamnya wajib memakai kelas `.table-action-form`.
   - Gunakan varian kontainer tabel sesuai kepadatan kolom: `.table--compact` untuk tabel 2–3 kolom (`min-width: 0` di desktop agar memenuhi card tanpa scroll horizontal palsu), tabel default (`min-width: 42rem`) untuk 4–6 kolom, dan `.table--wide` (`min-width: 58rem`) untuk tabel padat 7–8 kolom (`rank.html`, `billing.html`).
   - Catatan tambahan di bawah teks status di dalam sel tabel (mis. alasan penguncian paket atau sumber tambahan) wajib memakai `<div class="table-subnote">` agar tipografi dan spasi atasnya seragam.

---

## 5. Inventarisasi Seluruh 32 Template & Modul Python

Daftar inventarisasi per berkas untuk audit menyeluruh:

| # | Berkas | Peran Layar / Komponen | String Diubah pada Audit |
|---|---|---|---|
| 1 | `portal/templates/base.html` | Kerangka utama, sidebar 3 grup (14 menu), topbar, menu pengguna | 0 (terkunci kontrak navigasi) |
| 2 | `portal/templates/404.html` | Layar 404 saat rute atau resource tidak ditemukan | 0 (sudah konsisten & diuji) |
| 3 | `portal/templates/_action_modal.html` | Dialog modal aksi cepat setup/expand/upskill | 0 |
| 4 | `portal/templates/_csrf.html` | Input hidden token CSRF (tanpa teks tampilan) | 0 |
| 5 | `portal/templates/_icons.html` | Kumpulan ikon SVG navigasi (tanpa teks tampilan) | 0 |
| 6 | `portal/templates/_job.html` | Panel status background job (`Status proses`) | 1 (`Proses` → `Status proses`) |
| 7 | `portal/templates/index.html` | Landing page publik (hero, alur 5 langkah, fitur, paket, FAQ, CTA) | 0 |
| 8 | `portal/templates/pricing.html` | Halaman publik perbandingan paket Gratis vs Pro | 2 (`Perbandingan Paket` → `Perbandingan paket`, `Fitur & Kuota` → `Fitur & kuota`) |
| 9 | `portal/templates/login.html` | Form masuk akun portal / pemilik | 2 (`section-copy` + `Email` + `.field-help`) |
| 10 | `portal/templates/register.html` | Form registrasi akun baru (profil & kriteria kosong) | 0 (dirapikan di Prompt 60) |
| 11 | `portal/templates/dashboard.html` | Pusat ringkasan read-only (4 KPI, antrean persetujuan, status scrape ringkas, tabel lamaran terbaru beserta tautan unduh CV/cover letter) | 6 (`Antrean persetujuan`, `Tinjau`, `Tinjau Gmail Sync`, 3 empty state 2 bagian) |
| 12 | `portal/templates/profile.html` | Form profil kandidat, kriteria pencarian, dokumen, hapus akun | 1 (empty state dokumen `.empty` 2 bagian) |
| 13 | `portal/templates/expand.html` | Alur 6 langkah `/expand` (discovery, tinjau peta kompetensi, laporan) | 4 (sentence case judul bagian & sub-bagian) |
| 14 | `portal/templates/scrape.html` | Trigger scrape, penjadwal otomatis, adapter paket, daftar lowongan | 4 (`Ubah di pengaturan`, sentence case adapter, `Lowongan ditemukan`, empty state 2 bagian) |
| 15 | `portal/templates/rank.html` | Penilaian kecocokan lowongan, alasan penilaian, tombol siapkan lamaran | 4 (`Alasan tidak lolos`, `Shortlist`, `Ya`/`Tidak`, `Tinjau`, empty state 2 bagian) |
| 16 | `portal/templates/salary.html` | Pencarian acuan gaji perusahaan | 1 (pesan error 2 bagian) |
| 17 | `portal/templates/verify.html` | Verifikasi PDF CV / cover letter | 3 (`-- Pilih PDF --`, status lolos/gagal 2 bagian) |
| 18 | `portal/templates/apply.html` | Penyiapan lamaran & antrean tinjau/approve draf | 5 (`URL lowongan`, `Hasil penyiapan lamaran`, `Tinjau & setujui`, `Tinjau & setujui lamaran`, empty state 2 bagian) |
| 19 | `portal/templates/interview.html` | Materi interview 4.1a, latihan jawab 4.1b, & mock interview | 5 (`wajib` flag x2, CTA `Kirim jawaban & dapatkan umpan balik`, 2 empty state 2 bagian) |
| 20 | `portal/templates/skill_gaps.html` | Analisis celah skill 4.2a & rekomendasi belajar 4.2b | 5 (empty state 2 bagian, sentence case judul & tombol rekomendasi) |
| 21 | `portal/templates/outcome.html` | Catat perubahan status tracker & riwayat lamaran | 2 (placeholder kapital, empty state 2 bagian) |
| 22 | `portal/templates/report.html` | Generate report Phase 2 & unduh HTML dashboard offline 4.5 | 2 (tanda baca empty state, sentence case judul) |
| 23 | `portal/templates/portals.html` | Pengelolaan portal, tabel adapter paket & ToS | 4 (`URL halaman portal`, sentence case judul/kolom, empty state 2 bagian) |
| 24 | `portal/templates/templates.html` | Pendaftaran & daftar template CV / cover letter | 3 (placeholder kapital, `Ya`/`Tidak`, empty state 2 bagian) |
| 25 | `portal/templates/integrations.html` | Sinkronisasi Gmail/Notion & tinjau proposal Gmail Sync | 2 (`Perlu tinjauan manual`, empty state 2 bagian) |
| 26 | `portal/templates/billing.html` | Detail paket, kuota bulanan, upgrade/downgrade/cancel, invoice | 1 (empty state 2 bagian) |
| 27 | `portal/templates/settings.html` | Koneksi model, pencarian, penjadwal, notifikasi, profil, token, Notion, reset | 3 (empty state `.empty` token, sentence case heading & tombol Notion) |
| 28 | `portal/templates/forgot_password.html` | Permintaan tautan reset kata sandi via email SMTP | 0 (baru di Prompt 66, sesuai panduan microcopy) |
| 29 | `portal/templates/reset_password.html` | Pembuatan kata sandi baru melalui token reset sekali pakai | 0 (baru di Prompt 66, sesuai panduan microcopy) |
| 30 | `portal/templates/terms.html` | Halaman ketentuan layanan publik (`/terms`) | 0 (baru di Prompt 67, sesuai panduan microcopy) |
| 31 | `portal/templates/dev_oauth.html` | Simulasi masuk OAuth lokal khusus mode development (`JOBSEARCH_PORTAL_DEV_MODE=1`) | 0 (baru, khusus development lokal) |
| 32 | `portal/templates/admin.html` | Pengaturan secret global khusus administrator (API key, token, app password) | 0 (baru, akses owner-only) |

### Modul Python yang Merender Teks Pengguna
- `portal/app.py`: 9 pesan error/status (menambahkan konteks tindakan pada pesan validasi `/portals`, `/templates`, `/integrations`, `/interview`, `/skill-gaps`, `/outcome`, `/report`, `/apply`).
- `portal/state_views.py`, `portal/billing.py`, `portal/approvals.py`, `portal/interview_prep.py`, `portal/interview_practice.py`, `portal/upskill_gap.py`, `portal/upskill_plan.py`, `portal/profile_expand.py`, `portal/notion_sync.py`, `portal/offline_report.py`, `portal/gmail_proposals.py`: memakai pola error/status konsisten tanpa mengubah perilaku fungsional.

---

## 6. Penyimpangan yang Sengaja Dibiarkan

| Item | Lokasi | Alasan Dibiarkan |
|---|---|---|
| 14 label menu sidebar berbahasa Inggris (`Dashboard`, `Scrape`, `Rank`, `Salary`, `Verify`, `Apply`, `Interview`, `Outcome`, `Report`, `Portals`, `Templates`, `Integrations`, `Settings`, `Admin`) | `portal/templates/base.html` | Dikunci oleh kontrak uji integrasi di `tests/jobsearch/test_portal.py::test_sidebar_has_three_groups_fourteen_menus_and_profile_link` serta sejajar dengan nama rute/command CLI. `Admin` hanya tampil untuk owner. |
| Label tautan `Profil saya` di menu akun | `portal/templates/base.html` | Ditegaskan persis oleh `tests/jobsearch/test_portal.py::test_sidebar_has_three_groups_fourteen_menus_and_profile_link`. |
| Label tautan `Pricing` di menu pengguna | `portal/templates/base.html` | Konsisten dengan rute `/pricing` dan diuji langsung oleh `test_portal_microcopy.py`. |
| Slug status berbahasa Inggris (`drafted`, `approved`, `applied`, `skipped`, `interview`, `offer`, `hired`, `rejected`, `no_response`) pada kolom status tabel dan `<select>` Outcome | `apply.html`, `outcome.html`, `dashboard.html`, `billing.html` | Status disimpan konsisten dengan skema CSV `outcome.md`. |
| Judul sub-bagian berhuruf besar tertentu pada modul Fase 3 & 4 (`Halaman Tidak Ditemukan`, `Ringkasan Riset Perusahaan`, `Pertanyaan Teknis`, `Pertanyaan Behavioral`, `Pertanyaan Sulit`, `Pertanyaan untuk Ditanyakan ke Interviewer`, `Ringkasan Mock Interview`, `Skill yang Sudah Cocok`, `Rekomendasi Belajar per Celah`, `Tinjau Peta Kompetensi Usulan`, `Kelola Paket & Kuota`, `Pemeriksaan sistem`) | `404.html`, `interview.html`, `skill_gaps.html`, `expand.html`, `pricing.html`, `settings.html` | Ditegaskan secara eksplisit oleh suite unit/integrasi masing-masing fase agar tidak mematahkan kontrak pengujian lintas fase. |
