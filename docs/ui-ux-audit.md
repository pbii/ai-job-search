# Audit UI/UX Portal

## Ruang lingkup

Audit ini menilai dua versi:

- **Baseline:** `HEAD` `242751d`, yaitu UI yang sesuai bukti screenshot dan
  `.apply-form`.
- **Working tree:** perubahan reskin Prompt 18 yang belum di-commit.

Status working tree ditulis sebagai **fixed**, **partial**, atau **open**. Audit
ini tidak mengubah template, CSS, JS, atau Python.

Cakupan: 18 halaman portal dan 6 dimensi:

1. Layout dan proporsi
2. Penamaan field dan microcopy
3. Navigasi dan arsitektur informasi
4. Konsistensi komponen
5. Aksesibilitas
6. Feedback dan state

Halaman: Landing, Login, Dashboard, Scrape, Rank, Apply, Interview, Outcome,
Report, Salary, Verify, Setup, Expand, Upskill, Portals, Templates, Integrations,
Settings.

Severity:

- **Kritis:** membingungkan atau menghalangi tugas utama.
- **Besar:** menambah friksi nyata, tetapi tugas masih bisa diselesaikan.
- **Kecil:** polish, konsistensi, atau aksesibilitas tambahan.

## Ringkasan lintas halaman

Temuan berikut berlaku di banyak halaman dan tidak diulang detailnya di setiap
halaman.

| ID | Prinsip | Temuan baseline | Status working tree |
|---|---|---|---|
| P1 | Lebar field harus mengikuti isi dan field terkait harus dikelompokkan | Semua form memakai satu kolom penuh; select boolean selebar URL; tidak ada fieldset | **Partial** — visual card membaik, tetapi `.form` tetap satu kolom `max-width: 42rem` dan semua `input/select/textarea` tetap `width: 100%` (`portal/static/style.css:658-693`) |
| P2 | Label harus lugas, berbahasa Indonesia, berorientasi tugas, tanpa nama config/API | Settings, Interview, Outcome, Verify, Setup, Templates masih memakai jargon Inggris dan snake_case | **Open** — label tidak berubah |
| P3 | Wajib/opsional harus konsisten dan field yang tidak jelas butuh bantuan satu baris | Hanya beberapa label memakai “(opsional)”; field wajib tidak ditandai; hampir tidak ada help text | **Open** |
| P4 | Pesan error harus menjelaskan masalah dan tindakan | Beberapa error meneruskan istilah config/teknis dari backend | **Partial** — error template sudah seragam secara visual, tetapi isi pesan belum diterjemahkan |
| P5 | Menu dan tombol aksi harus dipisah, dikelompokkan, dan punya penanda aktif | 16 link horizontal bercampur dengan tombol Keluar/Masuk, tanpa grup dan active state | **Fixed** — sidebar bergrup, topbar aksi terpisah, `aria-current` |
| P6 | Satu sistem komponen untuk kartu, tabel, badge, tombol, form, notice, empty | `panel` vs `card`, `count` vs statistik, `notice` vs `form-error`, badge tanpa warna status | **Fixed** — kelas kanonik sudah dipakai; sisa kerja ada di form, microcopy, dan state |
| P7 | Pengguna harus selalu tahu state: loading, sukses, error, disabled | Tombol submit tetap aktif saat job berjalan; tidak ada disabled state; sebagian notice tidak punya `role` | **Open/partial** |
| P8 | Aksesibilitas dasar: target sentuh, focus, role, kontras | Target sentuh beberapa kontrol kecil; role status/error belum konsisten | **Partial** — focus terlihat dan kontras membaik, ukuran target belum konsisten |

## Matriks cakupan halaman × dimensi

Nilai menunjukkan severity tertinggi di baseline, lalu status working tree.

| Halaman | Layout | Penamaan/microcopy | Navigasi/IA | Komponen | Aksesibilitas | Feedback/state |
|---|---|---|---|---|---|---|
| Landing | Besar → fixed | Kecil → open | Besar → fixed | Kecil → fixed | Kecil → partial | Tidak ada |
| Login | Kecil → fixed | Besar → open | Besar → fixed | Kecil → fixed | Kecil → partial | Kecil → partial |
| Dashboard | Besar → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Kecil → partial |
| Scrape | Kecil → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Rank | Kecil → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Apply | Kecil → fixed | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Interview | Besar → partial | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Outcome | Besar → partial | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Kecil → partial |
| Report | Kecil → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Kecil → partial |
| Salary | Besar → partial | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Kecil → partial |
| Verify | Besar → partial | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Kecil → partial |
| Setup | Besar → partial | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Expand | Kecil → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Upskill | Kecil → fixed | Kecil → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Portals | Kecil → fixed | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Templates | Kecil → fixed | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Integrations | Kecil → fixed | Besar → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |
| Settings | Kritis → partial | Kritis → open | Besar → fixed | Besar → fixed | Kecil → partial | Besar → open |

## Temuan per halaman

### 1. Landing

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Navigasi publik di header** — `HEAD:portal/templates/base.html:14-36`.
  **Masalah:** link Beranda dan tombol Masuk berada dalam satu deret navigasi;
  saat login, 16 link dan tombol Keluar bercampur.
  **Kaidah:** P5. **Rekomendasi:** pisahkan brand, navigasi halaman, dan aksi
  masuk/keluar; jangan taruh tombol aksi di dalam daftar link.
  **Working tree:** fixed.

**Kecil**
- **CTA hero** — `portal/templates/index.html` `.actions`.
  **Masalah:** dua CTA memakai label jelas, tetapi tidak ada hierarki visual yang
  membedakan aksi utama dari aksi sekunder pada baseline.
  **Kaidah:** hierarki visual. **Rekomendasi:** pertahankan satu tombol primer
  (Masuk) dan satu tombol sekunder (Lihat cara kerja), dengan gaya yang berbeda.
  **Working tree:** fixed.
- **Istilah “Copilot”** — `portal/templates/index.html` hero/eyebrow.
  **Masalah:** istilah Inggris yang tidak menjelaskan tugas. **Kaidah:** P2.
  **Rekomendasi:** pertimbangkan “Asisten pencarian kerja pribadi” bila copy
  boleh disesuaikan. **Working tree:** open.

### 2. Login

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “Password”** — `portal/templates/login.html:15`.
  **Masalah:** istilah Inggris di halaman berbahasa Indonesia; tidak ada
  penanda wajib atau bantuan. **Kaidah:** P2, P3.
  **Rekomendasi:** ubah label menjadi **“Kata sandi”**, tambahkan penanda
  “(wajib)” secara konsisten. **Working tree:** open.
- **Kartu auth baseline** — `HEAD:portal/templates/login.html`.
  **Masalah:** kartu auth sudah terpusat, tetapi belum memakai sistem komponen
  yang sama dengan form halaman lain. **Kaidah:** P6.
  **Rekomendasi:** gunakan komponen kartu dan form yang sama; pertahankan satu
  aksi utama “Masuk”. **Working tree:** fixed.

**Kecil**
- **Error login** — `portal/templates/login.html:11`.
  **Masalah:** error sudah memakai `role="alert"` dan tidak membocorkan
  password, tetapi ukuran/posisi pesan belum konsisten dengan alert halaman
  lain. **Kaidah:** P6, P8.
  **Rekomendasi:** gunakan alert error yang sama dengan halaman lain; jangan
  mengubah teks “Password salah.” **Working tree:** fixed secara visual.

### 3. Dashboard

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Hitungan pipeline/lamaran** — `HEAD:portal/templates/dashboard.html:13-37`.
  **Masalah:** angka ditampilkan sebagai daftar polos di dalam panel, tanpa
  kartu statistik dan tanpa hierarki angka besar/label.
  **Kaidah:** hierarki visual, P6.
  **Rekomendasi:** jadikan setiap hitungan kartu statistik dengan label, angka
  besar, dan teks konteks sumber. **Working tree:** fixed.
- **Tabel lamaran terbaru** — `HEAD:portal/templates/dashboard.html:42-73`.
  **Masalah:** tabel berada di section terbuka, bukan di dalam kartu; status
  semua memakai badge abu-abu yang sama. **Kaidah:** P6.
  **Rekomendasi:** bungkus dalam kartu dan beri badge warna status berbasis
  nilai status. **Working tree:** fixed.

**Kecil**
- **Label status pipeline** — `portal/templates/dashboard.html`.
  **Masalah:** label New/Ranked/Shortlisted dan Applied/Interview/Offer/Hired/
  Rejected/No response masih Inggris. **Kaidah:** P2.
  **Rekomendasi:** tetap boleh dipertahankan sebagai nama status workflow, tetapi
  tetapkan aturan konsisten: status teknis tetap Inggris, label tampilan diberi
  terjemahan. **Working tree:** open.
- **Statistik delta** — `portal/templates/dashboard.html`.
  **Masalah:** working tree mengulang teks “dari seen_jobs.json” di setiap kartu.
  **Kaidah:** efisiensi visual. **Rekomendasi:** tampilkan sumber sekali di
  heading grup, atau gunakan delta yang benar-benar informatif.
  **Working tree:** partial.

### 4. Scrape

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Form aksi tanpa state disabled** — `portal/templates/scrape.html:10`.
  **Masalah:** tombol “Jalankan scrape” tetap aktif saat job berjalan; pengguna
  bisa menekan ulang dan membuat job ganda. **Kaidah:** P7.
  **Rekomendasi:** nonaktifkan tombol selama `job.status` queued/running,
  tampilkan label “Menjalankan…” atau status yang setara.
  **Working tree:** open.
- **Panel job baseline** — `HEAD:portal/templates/_job.html`.
  **Masalah:** panel job/log memakai komponen panel yang berbeda dari kartu
  halaman lain. **Kaidah:** P6. **Rekomendasi:** gunakan kartu yang sama dan
  pertahankan log sebagai blok kode gelap. **Working tree:** fixed.

**Kecil**
- **Badge fit/status** — `HEAD:portal/templates/scrape.html:33-34`.
  **Masalah:** semua badge abu-abu sehingga fit tinggi dan status gagal sulit
  dibedakan. **Kaidah:** P6. **Rekomendasi:** badge warna status + teks netral.
  **Working tree:** fixed.

### 5. Rank

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Filter dan tabel dalam section terbuka** — `HEAD:portal/templates/rank.html:19-58`.
  **Masalah:** filter dan tabel tidak berada dalam satu kartu; badge verdict dan
  shortlisted memakai gaya yang sama. **Kaidah:** P6.
  **Rekomendasi:** bungkus filter+tabel dalam kartu, bedakan badge verdict dan
  badge boolean. **Working tree:** fixed.
- **Submit rank saat job aktif** — `portal/templates/rank.html:10`.
  **Masalah:** tombol tetap aktif selama job berjalan. **Kaidah:** P7.
  **Rekomendasi:** disabled state + teks progres. **Working tree:** open.

**Kecil**
- **Label filter** — `portal/templates/rank.html`.
  **Masalah:** “Hanya shortlisted” mencampur Bahasa Indonesia dan istilah
  Inggris. **Kaidah:** P2. **Rekomendasi:** “Hanya kandidat pilihan” atau
  pertahankan istilah “shortlisted” hanya sebagai status teknis.
  **Working tree:** open.

### 6. Apply

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “URL posting”** — `portal/templates/apply.html:14`.
  **Masalah:** mencampur “URL” dan “posting”; tidak ada teks bantuan tentang
  URL yang diterima. **Kaidah:** P2, P3.
  **Rekomendasi:** label **“Alamat lowongan”**, bantuan **“Tempel tautan halaman
  lowongan yang akan diproses.”** **Working tree:** open.
- **Notice keamanan tanpa role** — `portal/templates/apply.html:10`.
  **Masalah:** notice informasi penting tidak memakai `role="status"`/aria
  yang konsisten. **Kaidah:** P8. **Rekomendasi:** gunakan alert informasi
  dengan `role="status"`. **Working tree:** partial.
- **Submit apply saat job aktif** — `portal/templates/apply.html`.
  **Masalah:** tombol dapat memicu job apply ganda. **Kaidah:** P7.
  **Rekomendasi:** disabled state dan indikator progres. **Working tree:** open.

**Kecil**
- **Label tombol unduh** — `portal/templates/apply.html`.
  **Masalah:** “Unduh CV” dan “Unduh cover letter” mencampur istilah.
  **Kaidah:** P2. **Rekomendasi:** “Unduh CV” dan “Unduh surat lamaran” bila
  copy ingin konsisten Bahasa Indonesia. **Working tree:** open.

### 7. Interview

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label field teknis/Inggris** — `portal/templates/interview.html:20-27`.
  **Masalah:** “Stage (opsional)”, “Format (opsional)”, “Interviewer (opsional)”
  tidak menjelaskan objek dan mencampur bahasa. **Kaidah:** P2, P3.
  **Rekomendasi:** “Tahap wawancara (opsional)”, “Format wawancara (opsional)”,
  “Pewawancara (opsional)”, plus contoh singkat satu baris.
  **Working tree:** open.
- **Form satu kolom penuh** — `portal/templates/interview.html`.
  **Masalah:** field pendek seperti tanggal dan tahap selebar field catatan.
  **Kaidah:** P1. **Rekomendasi:** grid dua kolom pada desktop untuk tanggal/
  format/stage; field panjang tetap penuh. **Working tree:** partial.

**Kecil**
- **Tombol “Siapkan interview”** — `portal/templates/interview.html`.
  **Masalah:** aksi utama jelas, tetapi tidak ada state disabled saat job aktif.
  **Kaidah:** P7. **Rekomendasi:** disabled state + teks progres.
  **Working tree:** open.

### 8. Outcome

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “Role” dan “Notes”** — `portal/templates/outcome.html:15-31`.
  **Masalah:** istilah Inggris; “Tanggal” tidak jelas tanggal apa.
  **Kaidah:** P2, P3. **Rekomendasi:** “Posisi”, “Catatan”, “Tanggal perubahan
  status”. **Working tree:** open.
- **Field catatan satu baris** — `portal/templates/outcome.html:31`.
  **Masalah:** catatan hasil wawancara sering panjang, tetapi input hanya satu
  baris. **Kaidah:** lebar field mengikuti isi. **Rekomendasi:** gunakan
  textarea pendek (3–4 baris) untuk catatan. **Working tree:** open.

**Kecil**
- **Badge status di riwayat** — `HEAD:portal/templates/outcome.html:51`.
  **Masalah:** semua status tampil abu-abu. **Kaidah:** P6.
  **Rekomendasi:** badge data-status dengan warna success/warning/danger.
  **Working tree:** fixed.

### 9. Report

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Aksi dan empty state tercampur di page-head** — `portal/templates/report.html`.
  **Masalah:** tombol Regenerate dan tautan Buka report berada dekat copy/empty
  state tanpa kartu hasil. **Kaidah:** hierarki aksi dan state.
  **Rekomendasi:** satu aksi utama Regenerate, aksi sekunder Buka report di
  area hasil/kartu terpisah. **Working tree:** partial.
- **Label aksi Inggris** — `portal/templates/report.html`.
  **Masalah:** “Regenerate” dan “Buka report” mencampur bahasa. **Kaidah:** P2.
  **Rekomendasi:** “Buat ulang laporan” dan “Buka laporan”.
  **Working tree:** open.

**Kecil**
- **Empty state** — `portal/templates/report.html`.
  **Masalah:** empty state hanya teks, tidak memakai komponen empty yang sama.
  **Kaidah:** P6. **Rekomendasi:** gunakan `.empty` yang sama.
  **Working tree:** fixed.

### 10. Salary

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Form pencarian satu kolom** — `portal/templates/salary.html:13-16`.
  **Masalah:** field kota pendek selebar field perusahaan; tidak ada penjelasan
  fuzzy matching di dekat field. **Kaidah:** P1, P3.
  **Rekomendasi:** dua kolom pada desktop, city field lebih pendek, teks bantuan
  satu baris untuk cara pencocokan perusahaan. **Working tree:** partial.
- **Hasil lookup dan error** — `portal/templates/salary.html:23-36`.
  **Masalah:** output teknis ditampilkan sebagai blok mentah; status sukses/gagal
  belum punya role yang jelas. **Kaidah:** P4, P8.
  **Rekomendasi:** pertahankan output untuk debugging, tetapi beri heading status
  dan `role="status"`/`role="alert"` yang sesuai.
  **Working tree:** partial.

**Kecil**
- **Label “Kota (opsional)”** — `portal/templates/salary.html:15`.
  **Masalah:** hanya field ini yang punya penanda opsional; company tidak
  ditandai wajib. **Kaidah:** P3. **Rekomendasi:** tandai company “(wajib)”.
  **Working tree:** open.

### 11. Verify

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Dua alternatif input dalam satu form tanpa pengelompokan** —
  `portal/templates/verify.html:13-21`.
  **Masalah:** unggah file dan pilih PDF repo adalah dua jalur berbeda, tetapi
  tampil sebagai satu urutan field tanpa penjelasan “pilih salah satu”.
  **Kaidah:** P1, P3. **Rekomendasi:** fieldset “Unggah file” dan “Pilih dari
  repo”, atau helper text di atas: “Gunakan salah satu: unggah PDF atau pilih
  PDF yang sudah ada.”
  **Working tree:** partial.
- **Label teknis dan batas ukuran** — `portal/templates/verify.html:13`.
  **Masalah:** “Upload PDF (maks 10 MB)” mencampur bahasa dan batas ukuran
  diletakkan di label. **Kaidah:** P2, P3. **Rekomendasi:** label **“Unggah
  PDF”**, bantuan **“Maksimal 10 MB, hanya file .pdf.”**
  **Working tree:** open.

**Kecil**
- **Status hasil verifikasi** — `HEAD:portal/templates/verify.html:30-32`.
  **Masalah:** “Lolos”/“Gagal” memakai notice/error yang berbeda dari sistem
  alert. **Kaidah:** P6, P8. **Rekomendasi:** alert sukses/error dengan role
  yang sesuai. **Working tree:** fixed secara visual; role perlu dicek.

### 12. Setup

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “File” dan “Isi markdown”** — `portal/templates/setup.html:39-46`.
  **Masalah:** “File” terlalu umum; “markdown” adalah detail implementasi.
  **Kaidah:** P2. **Rekomendasi:** “File profil” dan “Isi profil”, dengan
  bantuan “Format Markdown.”
  **Working tree:** open.
- **Textarea besar tanpa petunjuk struktur** — `portal/templates/setup.html:46`.
  **Masalah:** area edit besar tetapi tidak ada bantuan apa yang harus
  dipertahankan. **Kaidah:** P3. **Rekomendasi:** tambahkan satu baris
  “Pertahankan tabel bahasa agar profil tetap valid.”
  **Working tree:** open.
- **Form setup dan edit profil tidak dikelompokkan sebagai aksi berbeda** —
  `portal/templates/setup.html`.
  **Masalah:** tombol “Jalankan setup” dan “Simpan profil” berada pada dua area,
  tetapi tidak ada hierarchy aksi yang jelas. **Kaidah:** satu aksi utama per
  area. **Rekomendasi:** pisahkan kartu “Jalankan setup” dan kartu “Edit profil”,
  dengan aksi utama hanya pada kartu yang aktif.
  **Working tree:** partial.

**Kecil**
- **Preview profil** — `portal/templates/setup.html`.
  **Masalah:** preview menggunakan `<details>` yang benar, tetapi blok kode
  panjang bisa mendominasi halaman. **Kaidah:** proporsi/whitespace.
  **Rekomendasi:** batasi tinggi preview dan beri scroll internal.
  **Working tree:** partial.

### 13. Expand

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Submit saat job aktif** — `portal/templates/action.html` (dipakai Expand).
  **Masalah:** tombol aksi tetap aktif selama job berjalan. **Kaidah:** P7.
  **Rekomendasi:** disabled state + teks progres. **Working tree:** open.

**Kecil**
- **Copy halaman** — `portal/templates/action.html`.
  **Masalah:** deskripsi dan tombol sudah jelas, tetapi istilah “Expand” tetap
  Inggris. **Kaidah:** P2. **Rekomendasi:** pertahankan nama workflow sebagai
  istilah produk, atau tambahkan label Indonesia di tombol.
  **Working tree:** open.

### 14. Upskill

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Submit saat job aktif** — `portal/templates/action.html` (dipakai Upskill).
  **Masalah:** sama dengan Expand; tidak ada disabled state.
  **Kaidah:** P7. **Rekomendasi:** disabled state + teks progres.
  **Working tree:** open.

**Kecil**
- **Copy halaman** — `portal/templates/action.html`.
  **Masalah:** istilah “Upskill” tetap Inggris. **Kaidah:** P2.
  **Rekomendasi:** pertahankan sebagai nama workflow atau beri label tombol
  “Buat rencana belajar”. **Working tree:** open.

### 15. Portals

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “URL portal baru”** — `portal/templates/portals.html:13`.
  **Masalah:** mencampur URL/Inggris dan tidak menjelaskan URL apa yang
  diharapkan. **Kaidah:** P2, P3.
  **Rekomendasi:** “Alamat halaman portal”, bantuan “Tempel URL halaman
  pencarian portal.”
  **Working tree:** open.
- **Submit saat job aktif** — `portal/templates/portals.html`.
  **Masalah:** tombol tambah portal dapat memicu job ganda.
  **Kaidah:** P7. **Rekomendasi:** disabled state + progres.
  **Working tree:** open.

**Kecil**
- **Tabel portal** — `HEAD:portal/templates/portals.html:24-40`.
  **Masalah:** tabel berada di section terbuka dan tanpa komponen kartu.
  **Kaidah:** P6. **Rekomendasi:** bungkus dalam card dan gunakan `table-wrap`.
  **Working tree:** fixed.

### 16. Templates

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label “Tipe” dan “Sumber/file template”** —
  `portal/templates/templates.html:15-21`.
  **Masalah:** “Tipe” ambigu; slash pada “Sumber/file” mencampur dua konsep.
  **Kaidah:** P2, P3. **Rekomendasi:** “Jenis” dan “Sumber template”, dengan
  bantuan “Path file atau URL sumber template.”
  **Working tree:** open.
- **Submit saat job aktif** — `portal/templates/templates.html`.
  **Masalah:** tidak ada disabled state. **Kaidah:** P7.
  **Rekomendasi:** disabled state + progres. **Working tree:** open.

**Kecil**
- **Badge aktif** — `HEAD:portal/templates/templates.html:40`.
  **Masalah:** “ya/tidak” hanya beda teks, warna badge sama.
  **Kaidah:** P6. **Rekomendasi:** badge sukses/netral berbasis status.
  **Working tree:** fixed.

### 17. Integrations

**Kritis**
- Tidak ada temuan kritis.

**Besar**
- **Label aksi teknis `gmail-sync` dan `notion-sync`** —
  `portal/templates/integrations.html:18-30`.
  **Masalah:** nama command developer ditampilkan sebagai label tombol.
  **Kaidah:** P2. **Rekomendasi:** “Sinkronkan Gmail” dan “Sinkronkan Notion”,
  dengan nama command tetap tersedia di teks bantuan log.
  **Working tree:** open.
- **Submit saat sync berjalan** — `portal/templates/integrations.html`.
  **Masalah:** tombol sync dapat memicu job ganda. **Kaidah:** P7.
  **Rekomendasi:** disabled state per aksi + progres.
  **Working tree:** open.

**Kecil**
- **Panel Gmail/Notion** — `HEAD:portal/templates/integrations.html:12-31`.
  **Masalah:** panel terpisah memakai kelas panel berbeda dari card sistem.
  **Kaidah:** P6. **Rekomendasi:** gunakan card dan badge status yang sama.
  **Working tree:** fixed.

### 18. Settings

**Kritis**
- **Pengelompokan form tidak ada** — `portal/templates/settings.html:16-40`
  (baseline `apply-form`, current `.form`).
  **Masalah:** tujuh field pengaturan LLM dan pencarian mengalir dalam satu
  kolom tanpa fieldset/heading; pengguna tidak tahu mana yang saling terkait.
  **Kaidah:** P1, P3. **Rekomendasi:** dua fieldset: **“Koneksi model”**
  (base URL, model, suhu, max token, max completion) dan **“Pencarian”**
  (search provider, fallback providers), masing-masing dengan legend.
  **Working tree:** partial — kartu sudah ada, grouping belum.
- **Semua field selebar penuh** — `HEAD:portal/static/style.css:517-537` dan
  `:584-594`; current `portal/static/style.css:658-693`.
  **Masalah:** select boolean `true/false` selebar field URL/model.
  **Kaidah:** P1. **Rekomendasi:** select boolean memakai lebar tetap
  (sekitar 9–12rem); URL/model/fallback memakai lebar penuh; gunakan grid dua
  kolom pada desktop untuk pasangan field pendek.
  **Working tree:** open.
- **Label teknis dan snake_case** — `portal/templates/settings.html:19-38`.
  **Masalah:** “Base URL LLM”, “Kirim temperature”, “Kirim max_tokens”,
  “max_completion_tokens”, “Search provider”, “Fallback providers” mengekspos
  istilah config/API. **Kaidah:** P2.
  **Rekomendasi:** gunakan label pada tabel penamaan di bawah; pindahkan detail
  teknis ke help text.
  **Working tree:** open.
- **Nilai boolean `true/false`** — `portal/templates/settings.html:25-31`.
  **Masalah:** pengguna melihat nilai mentah `true`/`false` alih-alih pilihan
  tugas. **Kaidah:** microcopy. **Rekomendasi:** tampilkan “Aktif”/“Nonaktif”
  dengan value tetap `true`/`false`.
  **Working tree:** open.
- **Pesan error teknis dari backend** — `portal/app.py` settings validation
  (`send_temperature harus true atau false`, `max_completion_tokens harus
  integer`). **Masalah:** istilah field/config masuk ke halaman.
  **Kaidah:** P4. **Rekomendasi:** petakan ke pesan pengguna, misalnya
  “Pilihan pengaturan suhu tidak valid. Pilih Aktif atau Nonaktif.” dan
  “Batas token harus berupa angka bulat.”
  **Working tree:** open.

**Besar**
- **Fieldset reset dan aksi bahaya** — `portal/templates/settings.html:51-67`.
  **Masalah:** “Scope” teknis dan pilihan `profile/documents/all` tidak
  menjelaskan konsekuensinya. **Kaidah:** P2, P4.
  **Rekomendasi:** label “Data yang direset”; opsi “Profil saja”, “Dokumen
  saja”, “Profil dan dokumen”; pertahankan konfirmasi literal RESET.
  **Working tree:** partial — visual danger zone sudah ada, copy belum.
- **Tidak ada state disabled saat simpan/reset** —
  `portal/templates/settings.html:17,56`. **Masalah:** aksi dapat diklik ulang.
  **Kaidah:** P7. **Rekomendasi:** disabled state + progres untuk simpan dan
  reset.
  **Working tree:** open.

**Kecil**
- **Doctor output** — `portal/templates/settings.html:44-49`.
  **Masalah:** output gelap panjang mendominasi halaman, tanpa ringkasan status.
  **Kaidah:** hierarki visual. **Rekomendasi:** beri ringkasan status di atas
  blok dan batasi tinggi blok dengan scroll.
  **Working tree:** partial.
- **Config error tanpa role** — `portal/templates/settings.html:12`.
  **Masalah:** error config tidak memakai `role="alert"`.
  **Kaidah:** P8. **Rekomendasi:** tambahkan `role="alert"`.
  **Working tree:** open.

## Tabel penamaan ulang semua field form

| Halaman | Template | `name` | Label sekarang | Label usulan | Alasan | Wajib/opsional | Bantuan yang diusulkan |
|---|---|---|---|---|---|---|---|
| Login | login.html | password | Password | **Kata sandi** | Bahasa Indonesia, istilah umum | Wajib | — |
| Apply | apply.html | url | URL posting | **Alamat lowongan** | Berorientasi tugas, tidak mencampur URL/posting | Wajib | Tempel tautan halaman lowongan yang akan diproses. |
| Interview | interview.html | application | Lamaran | **Lamaran** | Tetap; sudah jelas | Wajib | — |
| Interview | interview.html | stage | Stage (opsional) | **Tahap wawancara (opsional)** | Menjelaskan objek, bukan istilah Inggris | Opsional | Contoh: phone screen, technical, final. |
| Interview | interview.html | date | Tanggal (opsional) | **Tanggal wawancara (opsional)** | Menjelaskan tanggal apa | Opsional | — |
| Interview | interview.html | format | Format (opsional) | **Format wawancara (opsional)** | Menjelaskan objek | Opsional | Contoh: video, onsite, telepon. |
| Interview | interview.html | interviewers | Interviewer (opsional) | **Pewawancara (opsional)** | Bahasa Indonesia | Opsional | Nama dan jabatan; pisahkan dengan koma. |
| Outcome | outcome.html | company | Perusahaan | **Perusahaan** | Tetap; sudah jelas | Wajib | — |
| Outcome | outcome.html | role | Role | **Posisi** | Bahasa Indonesia, lebih umum | Wajib | — |
| Outcome | outcome.html | status | Status | **Status lamaran** | Menjelaskan status apa | Wajib | — |
| Outcome | outcome.html | date | Tanggal | **Tanggal perubahan status** | Menjelaskan tanggal apa | Opsional | — |
| Outcome | outcome.html | notes | Notes | **Catatan** | Bahasa Indonesia | Opsional | Ringkas hasil atau umpan balik. |
| Salary | salary.html | company | Perusahaan | **Perusahaan** | Tetap; sudah jelas | Wajib | — |
| Salary | salary.html | city | Kota (opsional) | **Kota (opsional)** | Tetap; sudah jelas | Opsional | — |
| Verify | verify.html | upload | Upload PDF (maks 10 MB) | **Unggah PDF** | Bahasa Indonesia, batas dipindah ke bantuan | Salah satu dari dua input | Maksimal 10 MB, hanya file .pdf. |
| Verify | verify.html | existing | Atau pilih PDF dari repo | **Pilih PDF dari repo** | Menghapus “Atau” yang membingungkan | Salah satu dari dua input | Gunakan salah satu: unggah atau pilih PDF yang sudah ada. |
| Setup | setup.html | file | File | **File profil** | Menjelaskan file apa | Wajib | Pilih salah satu file profil yang diizinkan. |
| Setup | setup.html | content | Isi markdown | **Isi profil** | Menghindari detail implementasi | Wajib | Format Markdown; pertahankan tabel bahasa. |
| Portals | portals.html | url | URL portal baru | **Alamat halaman portal** | Berorientasi tugas | Wajib | Tempel URL halaman pencarian portal. |
| Templates | templates.html | name | Nama template | **Nama template** | Tetap; istilah domain sudah dipahami | Wajib | — |
| Templates | templates.html | type | Tipe | **Jenis** | Bahasa Indonesia | Wajib | — |
| Templates | templates.html | source | Sumber/file template | **Sumber template** | Menghapus slash dan ambiguitas | Wajib | Path file atau URL sumber template. |
| Settings | settings.html | base_url | Base URL LLM | **Alamat server model** | Menghindari Base URL/LLM | Wajib | Alamat endpoint OpenAI-compatible, mis. https://api.openai.com/v1. |
| Settings | settings.html | model | Model | **Nama model** | Menjelaskan nilai yang diharapkan | Wajib | Contoh: gpt-4o-mini. |
| Settings | settings.html | send_temperature | Kirim temperature | **Gunakan pengaturan suhu** | Tidak mengekspos key config | Wajib | Aktifkan jika server model mendukung pengaturan suhu. |
| Settings | settings.html | send_max_tokens | Kirim max_tokens | **Batasi panjang jawaban** | Berorientasi hasil, bukan key config | Wajib | Aktifkan untuk mengirim batas panjang jawaban ke server model. |
| Settings | settings.html | max_completion_tokens | max_completion_tokens (opsional) | **Batas token jawaban (opsional)** | Menghapus snake_case | Opsional | Isi angka bulat; kosongkan untuk memakai default server. |
| Settings | settings.html | provider | Search provider | **Sumber pencarian** | Bahasa Indonesia, tanpa jargon provider | Wajib | Contoh: duckduckgo, brave, tavily. |
| Settings | settings.html | fallback_providers | Fallback providers (pisah koma) | **Sumber cadangan** | Menghapus jargon dan parenthetical | Opsional | Pisahkan beberapa nama dengan koma; dicoba jika sumber utama gagal. |
| Settings | settings.html | scope | Scope | **Data yang direset** | Berorientasi tugas | Wajib | Pilih cakupan data yang akan dihapus. |
| Settings | settings.html | confirm | Ketik RESET | **Ketik RESET untuk konfirmasi** | Menjelaskan tindakan yang diminta | Wajib | — |

Field hidden `csrf_token` (`_csrf.html`) dan `action`
(`integrations.html`) tidak memerlukan label pengguna; keduanya tetap dicatat
sebagai field mekanis.

## Rekomendasi navigasi konkret

- Pindahkan semua menu ke sidebar tetap, bukan header horizontal.
- Grup menu:
  - **Pipeline:** Dashboard, Scrape, Rank, Apply
  - **Lamaran:** Interview, Outcome, Report
  - **Data:** Salary, Verify
  - **Pengaturan:** Setup, Expand, Upskill, Portals, Templates, Integrations,
    Settings
- Brand “Job Search” menjadi tautan ke Beranda; tidak perlu link Beranda terpisah.
- Link aktif mendapat background grup + aksen lime + `aria-current="page"`.
- Tombol **Keluar** dan **Masuk** berada di area aksi topbar, bukan di antara
  link navigasi.
- Pada ≤768px, sidebar menjadi drawer dengan hamburger, backdrop, Escape, dan
  penutupan saat link diklik.
- Jangan menaruh tombol aksi halaman (Jalankan scrape, Simpan, Reset) di dalam
  navigasi.

## Rekomendasi form/layout konkret

- Tambahkan pola formgrid tanpa dependensi:
  - `.form-fieldset` + `<fieldset><legend>`
  - dua kolom pada desktop untuk field pendek
  - satu kolom pada ≤768px
- Field panjang: URL, model, fallback providers, isi profil, catatan.
- Field pendek: boolean, scope, tanggal, kota, tahap, format.
- Select boolean memakai lebar tetap 9–12rem dan opsi “Aktif”/“Nonaktif” dengan
  value `true`/`false`.
- Semua field wajib memakai penanda “(wajib)” atau atribut visual yang sama;
  field opsional memakai “(opsional)”.
- Setiap field yang membutuhkan penjelasan mendapat satu baris bantuan; jangan
  menaruh detail teknis di label.
- Error form:
  - sebut field yang bermasalah,
  - jelaskan nilai yang diterima,
  - beri tindakan berikutnya.
- Saat job berjalan:
  - disable tombol submit,
  - ubah teks menjadi “Menjalankan…”,
  - pertahankan panel status/log,
  - tampilkan state selesai/gagal secara eksplisit.
- Gunakan `role="alert"` untuk error dan `role="status"` untuk sukses/informasi
  yang muncul setelah aksi.
- Target sentuh minimal 44×44px untuk link nav, tombol kecil, dan hamburger.

## Dampak terhadap Prompt 18

Temuan yang **sudah tertutup** oleh working tree:

- navigasi sidebar bergrup dan terpisah dari aksi,
- active state + `aria-current`,
- drawer mobile,
- dashboard stat cards,
- sistem card/table/badge/button/alert yang lebih konsisten,
- self-host font dan token Spark.

Temuan yang **menambah atau memperjelas cakupan Prompt 18**:

1. **Penamaan field dan microcopy** — Prompt 18 harus mencakup penggantian label
   persis pada tabel di atas, termasuk terjemahan opsi boolean.
2. **Grouping dan lebar field** — Settings wajib dipecah menjadi fieldset LLM dan
   pencarian; select boolean tidak boleh selebar URL.
3. **Help text + status wajib/opsional** — tambahkan untuk semua field yang
   tercantum.
4. **Pesan error** — ubah pesan backend yang mengekspos nama config menjadi
   pesan tugas + tindakan.
5. **Feedback job** — tambahkan disabled state/progres untuk semua form yang
   memicu background job.
6. **Aksesibilitas** — samakan `role` notice/error dan naikkan target sentuh
   mobile ke minimal 44px.

## Status implementasi (lanjutan)

Perubahan setelah audit ini:

- **P1/P3 — fixed.** `portal/static/style.css` menambah `.field-grid`, `.field`,
  `.field--short`, `.field-help`, `.field-flag`, dan gaya `fieldset/legend`. Semua
  form kini memakai grid dua kolom, field pendek dibatasi 13rem, dan setiap field
  punya penanda wajib/opsional plus bantuan satu baris bila perlu.
- **P2 — fixed.** Label mengikuti tabel penamaan: Kata sandi, Alamat lowongan,
  Posisi, Status lamaran, Tahap wawancara, Data yang direset, dan seterusnya.
  Nilai boolean di Settings tampil sebagai Aktif/Nonaktif dengan value tetap
  `true`/`false`.
- **P4 — fixed.** Pesan validasi Settings dan reset diterjemahkan di
  `portal/app.py` (tidak lagi mengekspos `send_temperature`, `integer`, atau
  `Scope`).
- **P7 — fixed.** `portal/static/forms.js` menonaktifkan tombol saat submit
  (`aria-busy`, label proses, guard anti-submit ganda); `portal/static/job.js`
  menonaktifkan semua aksi halaman selama job berjalan.
- **P8 — partial.** Target sentuh nav, tombol kecil, hamburger, dan pil filter
  naik ke ≥44px; `--muted` dinaikkan ke `#5f7268` agar teks bantuan lolos
  kontras ≥4.5:1; `role="alert"`/`role="status"` ditambahkan pada notice yang
  berubah setelah aksi.
- **Sisa.** Error backend halaman selain Settings masih dapat memuat istilah
  teknis, dan nilai status domain di tabel (mis. `applied`, `no_response`)
  masih ditampilkan apa adanya.

Aturan lebar field dan ukuran tombol sekarang mengikuti
[docs/form-layout-guideline.md](form-layout-guideline.md).
