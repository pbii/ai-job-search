# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Pencari kerja remote di Indonesia dan ASEAN yang mengelola pencarian kerja secara serius, terstruktur, dan selektif. Saat ini `lamarin.ai` digunakan secara pribadi/self-hosted terlebih dahulu, sambil dipersiapkan untuk menjadi layanan SaaS publik multi-pengguna.

## Product Purpose

Membantu kandidat menyaring lowongan kerja remote lintas portal, menilai kecocokan terhadap profil dan kriteria secara objektif, menyiapkan draf CV ATS serta cover letter yang disesuaikan, dan melacak seluruh progres lamaran hingga wawancara dan penawaran dalam satu workspace. Keberhasilan berarti kandidat fokus pada peluang paling relevan dengan kontrol penuh atas setiap lamaran yang dikirim.

## Positioning

Pendekatan **approve-first**: `lamarin.ai` mengotomatiskan kurasi, deduplikasi, penilaian kecocokan, dan penyusunan draf dokumen, namun **tidak pernah** mengirim lamaran sebelum disetujui kandidat secara eksplisit. Pengambilan data lowongan tetap menghormati ToS dan `robots.txt` melalui adapter bertingkat dan opsi impor HTML manual.

## Operating Context

- Portal web lokal/self-hosted (`portal/`) yang menjadi antarmuka di atas mesin CLI dan state `jobsearch/` (`tracker`, `workflow_state`, `config.toml`, `saas.db`).
- Alur kerja berurutan: `setup`/profil → `scrape` → `rank` → `verify` PDF → `apply` (tinjau & setujui) → `interview` → `outcome` → `report` (termasuk laporan HTML offline mandiri).
- Integrasi pendukung: sinkronisasi proposal Gmail, Notion (dummy/adapter), ekstensi browser, dan notifikasi email opt-in.
- Ruang lingkup multi-tenant (SQLite per user id) dan akses pengaturan rahasia global khusus pemilik (`is_owner`) di `/admin`.

## Capabilities and Constraints

- **Dashboard read-only:** `/dashboard` adalah pusat ringkasan read-only (4 KPI, antrean persetujuan, status scrape, corong pipeline, tabel lamaran terbaru beserta tautan unduh CV/cover letter). Tidak ada tombol mutasi atau tautan navigasi lain di dalam konten utama dashboard sesuai kontrak `portal/MICROCOPY.md` dan `tests/jobsearch/test_portal_dashboard_ux.py`.
- **Keamanan & CSP ketat:** seluruh respons aplikasi menerapkan `Content-Security-Policy` `'self'` (`portal/headers.py`) — tanpa CDN eksternal, font jarak jauh, atau inline `<script>`/`style="..."`.
- **Kontrak struktur & microcopy:**
  - Wajib mengikuti `portal/MICROCOPY.md` (Bahasa Indonesia, sapaan `Anda`, istilah teknis baku dipertahankan, sentence case).
  - Tanpa tag `<footer>` atau kelas `.badge` / `data-status=` di template maupun CSS portal.
  - Navigasi sidebar tetap 3 grup (`Pipeline`, `Lamaran`, `Pengaturan`) dengan tautan teruji (`tests/jobsearch/test_portal.py`), dan tautan `Admin` hanya tampil untuk pemilik.
- **Paket & harga (belum final):** `portal/plans.json` menetapkan paket **Gratis** (Rp 0, 5 lamaran/bulan, 1 sumber lowongan, scrape tiap 8 jam) dan paket **Pro** (trial 7 hari, 50 lamaran/bulan, semua sumber, scrape tiap 2 jam). Harga bulanan Pro sengaja belum ditetapkan (`null` / TBD) dan tidak boleh dikarang.
- **Keterbatasan faktual yang masih terbuka:** gateway pembayaran/Notion masih menyediakan mode simulasi `(Dummy)`; klaim harga Pro dan testimoni pengguna publik belum tersedia.

## Brand Commitments

- **Nama produk:** selalu **`lamarin.ai`** (huruf kecil semua, dengan `.ai`). Nama lama `Job Search` tidak boleh muncul pada UI maupun notifikasi email.
- **Suara & bahasa:** Bahasa Indonesia yang jelas, lugas, dan tidak menggurui, menyapa pengguna dengan `Anda`. Pesan error mengikuti pola dua bagian: `<Apa yang terjadi>. <Apa yang harus dilakukan pengguna>.`
- **Panduan kanonik:** `portal/MICROCOPY.md` adalah sumber tunggal kebenaran untuk istilah, tanda baca, kapitalisasi, dan tata letak portal.

## Evidence on Hand

- `portal/plans.json` — definisi paket Gratis dan Pro yang aktif saat ini.
- `portal/templates/index.html` — copy landing page dan alur 5 langkah publik.
- `portal/MICROCOPY.md` — panduan microcopy dan inventarisasi 33 template portal.
- `portal/headers.py` — konfigurasi CSP dan security headers.
- `tests/jobsearch/test_portal*.py` — kontrak uji navigasi, dashboard read-only, microcopy, keamanan, dan multi-user.
- **Tidak ada (jangan dikarang):** harga final paket Pro, testimoni pelanggan, statistik konversi/pengguna nyata, atau logo/studi kasus klien.

## Product Principles

1. **Kendali penuh di tangan kandidat:** otomatisasi menyiapkan draf dan bukti, keputusan mengirim selalu milik pengguna.
2. **Transparansi & anti-klaim palsu:** tampilkan status, angka, dan batasan paket apa adanya dari data nyata; jangan menyembunyikan simulasi `(Dummy)` atau mengarang metrik.
3. **Kepatuhan & isolasi data:** hormati ToS/robots.txt portal lowongan, jaga isolasi workspace antar pengguna, dan pertahankan CSP ketat `'self'`.
4. **Satu konsep, satu istilah:** jaga konsistensi label, status, dan alur antara CLI `jobsearch` dan portal web.

## Accessibility & Inclusion

- **Perangkat:** desktop dan mobile web responsif tanpa overflow horizontal.
- **Standar:** target kontras WCAG AA (`>=4.5:1` teks isi/placeholder, `>=3:1` teks besar), navigasi keyboard penuh dengan `:focus-visible` jelas, urutan tab logis, label eksplisit, dan `prefers-reduced-motion`.
