# Audit Penempatan Tombol Portal

## Ruang lingkup dan metode

- **HEAD yang diaudit:** `3fb34cc`.
- **Cakupan:** 18 halaman (Landing, Login, Dashboard, Scrape, Rank, Apply,
  Interview, Outcome, Report, Salary, Verify, Setup, Expand, Upskill, Portals,
  Templates, Integrations, Settings) plus chrome (topbar, sidebar, user menu,
  backdrop).
- **Sifat:** audit-only. Tidak ada perubahan template, CSS, JS, atau Python.
- **Metode:** membaca setiap template di `portal/templates/`, memeriksa
  `portal/static/style.css` (ukuran, alignment, breakpoint), dan memeriksa
  perilaku state di `portal/static/forms.js` serta `portal/static/job.js`.
  Daftar tombol pada brief diverifikasi ulang; hasilnya 18 submit button, 8
  link-aksi statis, link unduhan kondisional, dan elemen chrome.
- **Severity** mengikuti `docs/ui-ux-audit.md`:
  - **Kritis:** membuat pengguna salah klik aksi destruktif atau tidak
    menemukan aksi utama.
  - **Besar:** menambah friksi nyata; tugas masih bisa diselesaikan.
  - **Kecil:** konsistensi, aksesibilitas tambahan, atau polish.
- **Di luar cakupan:** penamaan field, copy, kontras, dan arsitektur navigasi.
  Bila bersinggungan, laporan merujuk ke `docs/ui-ux-audit.md` dan tidak
  mengulang audit tersebut.

Di luar tombol form, elemen yang dinilai sebagai "link-aksi" adalah tautan yang
menjalankan tugas (unduh, buka laporan, masuk) atau mengubah state sesi
(Keluar). Tautan menu sidebar yang murni berpindah halaman dicatat sebagai
chrome navigasi, bukan aksi.

### Cakupan halaman

| Halaman | Kontrol yang dinilai | Status temuan |
|---|---|---|
| Landing | Hero "Masuk", "Lihat cara kerja", topbar "Masuk" | Kecil (duplikasi CTA) |
| Login | "Masuk" | Kecil (alignment/tinggi) |
| Dashboard | 3 aksi cepat, unduhan CV/cover letter per baris | **Besar** + kecil |
| Scrape | "Cari lowongan", panel proses | Kecil |
| Rank | "Nilai lowongan", filter "Hanya favorit/Semua" | Kecil; filter sesuai |
| Apply | "Siapkan lamaran", unduhan CV/cover letter | Kecil |
| Interview | "Siapkan wawancara", unduhan paket | Kecil |
| Outcome | "Simpan hasil", notice | Kecil |
| Report | "Buat ulang laporan", "Buka laporan" | Kecil |
| Salary | "Cari acuan gaji" | Kecil |
| Verify | "Periksa PDF" | Kecil |
| Setup | "Mulai setup", "Simpan profil", notice | **Besar** + kecil |
| Expand | "Jalankan expand" | Kecil |
| Upskill | "Jalankan upskill" | Kecil |
| Portals | "Tambah portal" | Kecil |
| Templates | "Daftarkan template" | Kecil |
| Integrations | "Sinkronkan Gmail", "Sinkronkan Notion", panel proses | Kecil |
| Settings | "Simpan pengaturan", "Hapus data", notice, panel proses | **Besar** + kecil; danger sesuai |
| Chrome | nav-toggle, backdrop, brand, user chip, 3 item menu, topbar "Masuk" | Sesuai (kecuali topbar "Masuk" di landing) |

## Bab kaidah

Kaidah berikut adalah standar penilaian untuk seluruh laporan dan menjadi acuan
prompt perbaikan berikutnya.

### 1. Satu aksi utama per tampilan

**Kaidah:** setiap layar atau section hanya punya satu tombol primer yang
paling menonjol; aksi lain direndahkan (sekunder/tertier). Bila semua tombol
terlihat sama penting, pengguna tidak tahu harus mulai dari mana.

**Kenapa penting:** aplikasi enterprise sering punya banyak kemampuan, tetapi
satu layar harus menjawab satu pertanyaan: "apa langkah berikutnya?". Hierarki
visual yang jelas mengurangi waktu pengambilan keputusan dan kesalahan klik.

**Cara memeriksa:** lihat layar tanpa membaca label — tombol mana yang pertama
menarik perhatian? Hitung berapa tombol memakai gaya primer (`.button` tanpa
modifier). Lebih dari satu primer dalam satu section berarti melanggar.

### 2. Penempatan mengikuti alur baca dan akhir tugas

**Kaidah:** pada layout LTR, aksi utama berada di akhir alur baca. Submit form
diletakkan di akhir form (konvensi enterprise: primer di kanan bawah). Aksi
level halaman berada di kanan atas area konten atau akhir section. Wizard
memakai "Kembali" di kiri dan "Lanjut" di kanan.

**Kenapa penting:** mata pengguna bergerak dari kiri atas ke kanan bawah.
Menempatkan aksi di akhir alur membuat tombol muncul tepat setelah pengguna
memahami konteks dan selesai mengisi, sehingga mengurangi pencarian.

**Cara memeriksa:** untuk setiap form, cek apakah submit berada setelah field
terakhir dan pada sisi kanan (desktop). Untuk aksi level halaman, cek apakah
posisinya di kanan atas area konten, bukan terselip di kiri bawah paragraf.

### 3. Konsistensi penempatan lintas halaman

**Kaidah:** jenis aksi yang sama selalu berada di tempat yang sama di semua
halaman. Pengguna bernavigasi dari ingatan, bukan mencari ulang.

**Kenapa penting:** inkonsistensi memaksa pengguna membangun ulang peta mental
di tiap halaman. Di portal dengan 18 halaman, biaya kognitif ini menumpuk.

**Cara memeriksa:** bandingkan semua halaman yang memakai pola serupa (mis.
semua trigger proses, semua submit form, semua unduhan). Jika posisi atau gaya
berbeda tanpa alasan fungsional, catat sebagai pelanggaran konsistensi.

### 4. Kedekatan (proximity, Gestalt)

**Kaidah:** tombol duduk dekat dengan konten yang ia kerjakan. Aksi baris tabel
berada di baris itu, aksi form di akhir form, aksi kartu di kartu itu. Aksi
untuk objek berbeda tidak boleh berbagi satu klaster tombol.

**Kenapa penting:** jarak menyiratkan hubungan. Tombol yang jauh dari objeknya
membuat pengguna ragu apakah aksi akan mengenai objek yang benar.

**Cara memeriksa:** untuk setiap tombol, tanyakan "objek atau form mana yang
dikerjakan tombol ini?" lalu ukur jarak visual ke objek tersebut. Jika tombol
berada di klaster yang sama dengan aksi objek lain, itu pelanggaran.

### 5. Hukum Fitts

**Kaidah:** aksi yang sering atau penting harus besar dan dekat dengan posisi
perhatian/kursor. Jangan menyembunyikan aksi utama jauh dari kontennya. Target
sentuh minimal 44×44px.

**Kenapa penting:** waktu mencapai target bergantung pada ukuran target dan
jarak. Aksi kecil dan jauh lebih lambat serta lebih rawan salah klik, terutama
di layar sentuh.

**Cara memeriksa:** ukur tinggi efektif setiap kontrol interaktif (minimal
44px). Cek apakah aksi utama berada dalam jarak dekat dari konten yang relevan
dan tidak terkubur di bawah lipatan.

### 6. Jangan campur navigasi dan aksi

**Kaidah:** tautan yang memindahkan halaman dan tombol yang melakukan sesuatu
harus berbeda bentuk dan tempatnya. Pengguna harus bisa membedakan "pindah"
dari "lakukan" sebelum mengklik.

**Kenapa penting:** pengguna memprediksi hasil klik dari bentuk kontrol.
Tautan navigasi yang tampil seperti tombol aksi (atau sebaliknya) menimbulkan
kejutan dan salah ekspektasi.

**Cara memeriksa:** klasifikasikan setiap kontrol: navigasi (pindah halaman),
aksi (submit/unduh/hapus), atau kontrol tampilan (toggle/filter). Pastikan
bentuk dan posisinya konsisten dengan kelasnya. Jangan menaruh tautan navigasi
di dalam klaster tombol aksi.

### 7. Aksi destruktif terpisah dan terkonfirmasi (danger zone)

**Kaidah:** aksi yang tidak bisa dibatalkan dipisah secara visual dari tombol
primer, ditempatkan di section sendiri, memakai warna bahaya, dan wajib
konfirmasi. Aksi destruktif tidak boleh bersebelahan dengan Simpan/submit
sehingga jari yang terpeleset tidak memicunya.

**Kenapa penting:** kesalahan pada aksi destruktif tidak dapat dipulihkan.
Pemisahan visual dan konfirmasi adalah pengaman terakhir.

**Cara memeriksa:** cari semua aksi hapus/reset. Pastikan ada section terpisah,
warna bahaya, konfirmasi, dan tidak ada tombol non-destruktif di klaster yang
sama.

### 8. Progressive disclosure dan state

**Kaidah:** hanya tampilkan aksi yang valid pada state saat ini. Aksi yang
belum bisa dijalankan di-disable (bukan disembunyikan) dengan alasan yang
terlihat. Jangan menumpuk semua aksi di semua halaman.

**Kenapa penting:** aksi yang tidak relevan menambah noise; aksi yang
di-disable tanpa alasan membuat pengguna bingung. State harus menjelaskan
dirinya sendiri.

**Cara memeriksa:** untuk setiap aksi, tentukan prasyaratnya. Cek apakah aksi
muncul hanya saat valid, dan bila disabled, apakah alasan terlihat di dekat
tombol.

### 9. Zona jempol dan mobile

**Kaidah:** pada layar kecil, aksi utama berada dalam jangkauan jempol (bawah
layar). Tombol ditumpuk penuh-lebar bila perlu, dan aksi primer tidak ditaruh
di sudut atas yang sulit dijangkau.

**Kenapa penting:** jangkauan jempol terbatas pada bagian bawah layar. Aksi
utama di sudut atas memaksa pengguna mengubah pegangan atau memakai dua tangan.

**Cara memeriksa:** pada 360px dan 768px, cek posisi aksi utama relatif
terhadap bawah viewport. Bila aksi utama hanya ada di atas dan tidak ada
duplikat di bawah, catat sebagai friksi mobile.

### 10. Alignment dan grid

**Kaidah:** tombol sejajar dengan grid/margin konten, dengan spacing konsisten
(kelipatan 8px). Tidak ada tombol yang melayang dengan margin ad hoc.

**Kenapa penting:** alignment adalah sinyal kualitas dan keteraturan. Tombol
yang tidak sejajar dengan konten membuat antarmuka terasa tidak selesai.

**Cara memeriksa:** bandingkan tepi tombol dengan tepi field/kartu/heading.
Cek spacing antar tombol dan ke konten; nilai harus konsisten dengan skala
spacing yang ada.

### 11. Label dan affordance

**Kaidah:** label diawali kata kerja dan spesifik pada tugasnya. State disabled
dan busy terlihat jelas, sehingga penempatan yang benar tidak dirusak label
yang membingungkan.

**Kenapa penting:** label adalah kontrak aksi. Label ambigu membuat pengguna
ragu meski posisi tombol sudah benar. State yang tidak terlihat membuat
pengguna mengklik ulang.

**Cara memeriksa:** baca setiap label tanpa konteks — apakah jelas apa yang
akan terjadi? Cek apakah busy/disabled punya perubahan visual dan teks.

### 12. Feedback dekat dengan aksi

**Kaidah:** hasil sebuah aksi (notice sukses/error, progres job) muncul di
dekat tombol yang memicunya, bukan jauh dari pandangan.

**Kenapa penting:** pengguna harus segera tahu apakah aksinya berhasil. Feedback
yang jauh memaksa pengguna mencari dan bisa disalahartikan sebagai feedback
untuk aksi lain.

**Cara memeriksa:** untuk setiap aksi, cari notice/error/progres yang
dihasilkannya. Jika posisinya di luar section tombol atau harus scroll, catat
sebagai pelanggaran.

## Inventaris tombol

### Chrome dan halaman publik

| Halaman | Tombol / link-aksi | Penempatan sekarang | Kaidah | Penilaian | Rekomendasi penempatan |
|---|---|---|---|---|---|
| Chrome | `nav-toggle` (buka/ciutkan navigasi) — `base.html:100` | Topbar kiri, sebelum judul halaman | 3, 5, 6 | Sesuai | Pertahankan; 44px dan terpisah dari aksi halaman |
| Chrome | `sidebar-brand` "Job Search" — `base.html:59` | Atas sidebar | 6 | Sesuai (navigasi) | Pertahankan |
| Chrome | 16 `nav-link` sidebar — `base.html:51-53` | Sidebar kiri, per grup | 3, 6, 7 | Sesuai (navigasi) | Pertahankan; jangan tambah tombol aksi di sini |
| Chrome | `sidebar-backdrop` — `base.html:93` | Full-screen saat drawer mobile terbuka | 5, 6 | Sesuai | Pertahankan |
| Chrome | `user-chip` Administrator — `base.html:111` | Topbar kanan | 5, 6, 7 | Sesuai | Pertahankan; 44px, `aria-expanded` benar |
| Chrome | Menu "Profil saya" — `base.html:122` | Dropdown, setelah header | 3, 4, 6 | Sesuai | Pertahankan |
| Chrome | Menu "Pengaturan" — `base.html:123` | Dropdown | 3, 4, 6 | Sesuai | Pertahankan |
| Chrome | Menu "Keluar" (danger) — `base.html:125` | Dropdown, setelah separator | 6, 7 | Sesuai | Pertahankan; gaya bahaya + pemisah sudah tepat |
| Chrome publik | `topbar-brand` "Job Search" — `base.html:105` | Kiri topbar halaman publik | 6 | Sesuai (navigasi) | Pertahankan |
| Chrome | "Masuk" topbar — `base.html:130` | Kanan atas, halaman publik kecuali login | 1, 2, 6 | Melanggar (kecil) | Di landing, sembunyikan atau ubah jadi tautan teks karena hero sudah punya "Masuk" |
| Landing | "Masuk" — `index.html:15` | Awal `.actions` di bawah hero | 1, 2, 3 | Sesuai | Pertahankan sebagai satu-satunya primer landing |
| Landing | "Lihat cara kerja" — `index.html:16` | Di samping "Masuk", sekunder | 1, 6 | Sesuai | Pertahankan |
| Login | "Masuk" — `login.html:20` | Akhir form di auth card | 1, 2, 11 | Sesuai (kecil: rata kiri) | Rata kanan di desktop; penuh-lebar di mobile |

### Halaman pipeline dan tracking

| Halaman | Tombol / link-aksi | Penempatan sekarang | Kaidah | Penilaian | Rekomendasi penempatan |
|---|---|---|---|---|---|
| Dashboard | "Cari lowongan", "Nilai lowongan", "Siapkan lamaran" — `dashboard.html:97-99` | Tiga link primer di section "Aksi cepat" setelah 9 stat card dan tabel | 1, 2, 4, 5, 9 | **Melanggar (besar)** | Pindahkan ke kanan atas area konten (di bawah page-head) atau bar aksi tepat setelah ringkasan; satu primer ("Cari lowongan"), dua sekunder |
| Dashboard | "CV" — `dashboard.html:80` (kondisional per baris) | Kolom Dokumen tabel, tautan teks ±22px | 3, 5, 6 | Melanggar (kecil) | Tombol kecil/ikon 44px di baris yang sama, atau tautan dengan area klik 44px |
| Dashboard | "Cover letter" — `dashboard.html:81` (kondisional) | Kolom Dokumen tabel | 3, 5, 6 | Melanggar (kecil) | Sama dengan CV |
| Scrape | "Cari lowongan" — `scrape.html:13` | Kiri bawah deskripsi di `page-head` | 2, 5, 10 | Melanggar (kecil) | Kanan atas `page-head`; penuh-lebar di ≤768px |
| Rank | "Nilai lowongan" — `rank.html:13` | Kiri bawah deskripsi | 2, 5, 10 | Melanggar (kecil) | Kanan atas `page-head` |
| Rank | "Hanya favorit" / "Semua" — `rank.html:23-24` | Kanan `card-head`, pill | 3, 6 | Sesuai | Pertahankan |
| Apply | "Siapkan lamaran" — `apply.html:20` | Akhir form di `page-head` | 2, 5, 10 | Melanggar (kecil) | Kanan akhir form; penuh-lebar di mobile |
| Apply | "Unduh CV" — `apply.html:35` (kondisional) | Klaster hasil, primer | 1, 6 | Melanggar (kecil) | Jadikan sekunder, setara dengan cover letter |
| Apply | "Unduh cover letter" — `apply.html:36` (kondisional) | Klaster hasil, sekunder | 1, 6 | Melanggar (kecil) | Setarakan dengan CV |
| Interview | "Siapkan wawancara" — `interview.html:49` | Akhir form | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Interview | "Unduh paket persiapan" — `interview.html:63` (kondisional) | Tautan teks di dalam `<p>` pada card hasil | 3, 5, 6 | Melanggar (kecil) | Tombol sekunder 44px di `card-head` atau akhir card |
| Outcome | "Simpan hasil" — `outcome.html:46` | Akhir form di `page-head` | 2, 12 | Melanggar (kecil) | Kanan akhir form; pindahkan notice ke setelah form |
| Report | "Buat ulang laporan" — `report.html:14` | Akhir form di `page-head` | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Report | "Buka laporan" — `report.html:19` (kondisional) | `.actions` tepat setelah form, berbentuk tombol sekunder | 4, 6 | Melanggar (kecil) | Pindahkan ke `card-head`/kanan area konten sebagai tautan tersier; pisahkan dari klaster submit |

### Halaman data, setup, dan admin

| Halaman | Tombol / link-aksi | Penempatan sekarang | Kaidah | Penilaian | Rekomendasi penempatan |
|---|---|---|---|---|---|
| Salary | "Cari acuan gaji" — `salary.html:24` | Akhir form di `page-head` | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Verify | "Periksa PDF" — `verify.html:32` | Akhir form setelah fieldset | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Setup | "Mulai setup" — `setup.html:15` | Form tanpa field di `page-head` | 2, 5, 10 | Melanggar (kecil) | Kanan atas `page-head`, konsisten dengan trigger proses lain |
| Setup | "Simpan profil" — `setup.html:55` | Akhir form di kartu "Edit profil" | 2, 12 | Melanggar (kecil untuk alignment; **besar untuk feedback**) | Kanan akhir form; notice sukses/error dipindah ke kartu yang sama |
| Portals | "Tambah portal" — `portals.html:19` | Akhir form di `page-head` | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Templates | "Daftarkan template" — `templates.html:32` | Akhir form di `page-head` | 2, 5 | Melanggar (kecil) | Kanan akhir form |
| Integrations | "Sinkronkan Gmail" — `integrations.html:23` | Dalam kartu Gmail, di bawah deskripsi | 1, 12 | Melanggar (kecil) | Pertahankan di kartu; tampilkan progres job di kartu yang sama |
| Integrations | "Sinkronkan Notion" — `integrations.html:37` | Dalam kartu Notion | 1, 12 | Melanggar (kecil) | Sama dengan Gmail |
| Settings | "Simpan pengaturan" — `settings.html:77` | Akhir form model/pencarian di kartu pertama | 1, 2, 12 | **Melanggar (besar)** | Kanan akhir form; notice sukses/error di dalam kartu, setelah tombol |
| Settings | "Hapus data" (danger) — `settings.html:115` | Section terpisah paling bawah, merah, konfirmasi ganda | 1, 7 | Sesuai | Pertahankan; tambahkan bantuan inline di samping tombol |
| Expand | "Jalankan expand" — `action.html:13` | Form di `page-head` | 2, 5, 10, 11 | Melanggar (kecil) | Kanan atas `page-head`; label lebih spesifik ("Kembangkan profil") |
| Upskill | "Jalankan upskill" — `action.html:13` | Form di `page-head` | 2, 5, 10, 11 | Melanggar (kecil) | Kanan atas `page-head`; label lebih spesifik ("Susun rencana belajar") |

Catatan inventaris:

- Semua 18 submit memakai `data-busy-label` dan guard anti-submit ganda di
  `forms.js`; state busy terlihat.
- Tombol submit di dalam form selalu berada setelah field terakhir; masalah
  utamanya adalah alignment kiri dan tinggi 42.4px, bukan urutan di dalam form.
- Link unduhan kondisional muncul hanya saat file tersedia (progressive
  disclosure sudah benar); masalahnya affordance dan ukuran target.

## Temuan per halaman

Tidak ada temuan **kritis**.

### Temuan besar

#### 1. Dashboard — tiga primer di dasar halaman

- **Lokasi:** `dashboard.html:96-100`, section "Aksi cepat".
- **Masalah:** "Cari lowongan", "Nilai lowongan", dan "Siapkan lamaran" memakai
  gaya primer yang sama, diletakkan setelah 9 stat card dan tabel lamaran.
  Pengguna tidak mendapat satu langkah berikutnya yang jelas, dan di 1440px
  section ini berada jauh di bawah perhatian awal. Ketiganya juga tautan
  navigasi yang tampil sebagai tombol aksi.
- **Kaidah dilanggar:** 1 (satu primer), 2 (akhir alur/kanan atas), 4
  (kedekatan dengan ringkasan), 5 (Fitts), 6 (navigasi vs aksi), 9 (mobile).
- **Rekomendasi:** pindahkan satu bar aksi ke bawah `page-head` dan ratakan ke
  kanan: satu primer "Cari lowongan", dua sekunder "Nilai lowongan" dan
  "Siapkan lamaran". Di ≤768px jadikan tumpukan penuh-lebar. Hapus section
  "Aksi cepat" di dasar halaman.

#### 2. Settings — feedback Simpan/Hapus jauh dari tombol

- **Lokasi:** notice `settings.html:10-12`, tombol Simpan `:77`, tombol Hapus
  `:115`.
- **Masalah:** pesan sukses/error dirender di `page-head` paling atas, sedangkan
  Simpan berada di akhir kartu pertama dan Hapus di kartu paling bawah. Setelah
  menekan Hapus, error "ketik RESET"/"cakupan tidak valid" muncul di atas
  halaman, di luar pandangan.
- **Kaidah dilanggar:** 12 (feedback dekat aksi), 5 (jarak).
- **Rekomendasi:** render notice Simpan di dalam kartu form setelah
  `.form-actions`; render notice reset di dalam kartu danger setelah tombol.
  Pertahankan `page-head` hanya untuk pesan halaman umum (mis. config error).

#### 3. Setup — feedback Simpan profil di atas halaman

- **Lokasi:** notice `setup.html:10-11`, tombol `:55`.
- **Masalah:** "Simpan profil" berada di akhir kartu kedua, tetapi
  sukses/error tampil di `page-head`, terpisah oleh kartu profil dan kartu edit.
  Setelah menyimpan, pengguna tidak melihat konfirmasi di dekat tombol.
- **Kaidah dilanggar:** 12, 4.
- **Rekomendasi:** pindahkan notice hasil "Simpan profil" ke dalam kartu "Edit
  profil" tepat setelah `.form-actions`. Notice "Mulai setup" tetap dekat
  form/job panel di atas.

### Temuan kecil

#### 4. Global — tinggi tombol primer 42.4px

- **Lokasi:** `style.css:742-759` (`.button`, `min-height: 2.65rem`).
- **Masalah:** 2.65rem = 42.4px, di bawah target 44px yang dipakai audit P8.
  `.button--small` (2.75rem), input, nav link, chip, dan hamburger sudah 44px,
  jadi hanya tombol reguler yang tertinggal. Ini juga bertentangan dengan
  ringkasan `docs/ui-ux-audit.md` yang menyebut target sentuh sudah naik.
- **Kaidah dilanggar:** 5.
- **Rekomendasi:** naikkan `.button` ke `min-height: 2.75rem`; tidak perlu
  mengubah padding atau tipografi.

#### 5. Global — submit selalu rata kiri

- **Lokasi:** `.form-actions` `style.css:914-919`; 18 submit di 16 template.
- **Masalah:** primer selalu di kiri. Konsisten, tetapi tidak mengikuti
  konvensi "akhir alur, primer di kanan" yang dipakai standar enterprise.
- **Kaidah dilanggar:** 2 (kaidah 3 justru terpenuhi).
- **Rekomendasi:** tetapkan satu konvensi: `.form-actions` rata kanan pada
  ≥769px (`justify-content: flex-end`), dan penuh-lebar bertumpuk pada
  ≤768px. Untuk form dengan aksi sekunder (mis. Batal), susun "sekunder kiri,
  primer kanan".

#### 6. Aksi level halaman — trigger proses di kiri bawah deskripsi (Scrape, Rank, Apply, Setup, Portals, Templates, Expand, Upskill)

- **Lokasi:** Scrape `scrape.html:13`, Rank `rank.html:13`, Apply `apply.html:20`,
  Setup `setup.html:15`, Portals `portals.html:19`, Templates
  `templates.html:32`, Expand/Upskill `action.html:13`.
- **Masalah:** aksi level halaman yang memulai proses berada di kolom kiri,
  menempel pada paragraf deskripsi, bukan di kanan atas area konten. Di mobile
  aksi ini tetap di atas, jauh dari jempol.
- **Kaidah dilanggar:** 2, 9, 10.
- **Rekomendasi:** jadikan satu pola "page action" di kanan atas area konten
  (sejajar judul/deskripsi), dan di ≤768px tampilkan sebagai tombol penuh-lebar
  tepat setelah deskripsi. Jangan memindahkannya ke bawah tabel karena hasil
  proses muncul di bawah aksi.

**Scrape (`scrape.html:13`).** Trigger proses berada di kiri bawah deskripsi;
panel proses (`_job.html`) dirender tepat setelahnya dan tabel kandidat di
bawahnya. Proximity feedback sudah benar; yang perlu diperbaiki hanya posisi
dan tinggi tombol (temuan 2, 4, 5).

**Rank (`rank.html:13,22-25`).** Trigger proses sama seperti Scrape. Filter
"Hanya favorit"/"Semua" berada di kanan `card-head` sebagai pill dan terpisah
dari tombol submit — kombinasi navigasi/aksi sudah benar (kaidah 6 terpenuhi).
Perbaikan terbatas pada posisi/tinggi trigger.

#### 7. Dashboard — unduhan tabel berupa tautan teks kecil

- **Lokasi:** `dashboard.html:80-81`.
- **Masalah:** "CV" dan "Cover letter" adalah tautan teks di dalam sel tabel
  (tinggi ±22px), sementara aksi unduhan yang sama di Apply memakai tombol.
  Target sentuh dan affordance tidak konsisten.
- **Kaidah dilanggar:** 3, 5, 6.
- **Rekomendasi:** gunakan tombol kecil/ikon dengan area klik minimal 44px di
  kolom Dokumen, atau tautan dengan padding sehingga tingginya 44px. Samakan
  bentuknya dengan unduhan Apply/Interview.

#### 8. Apply — hierarki unduhan arbitrer

- **Lokasi:** `apply.html:35-36`.
- **Masalah:** "Unduh CV" primer, "Unduh cover letter" sekunder, padahal
  keduanya aksi yang sama kelasnya. Pengguna bisa mengira CV lebih penting.
- **Kaidah dilanggar:** 1, 3.
- **Rekomendasi:** jadikan keduanya sekunder dan setara (atau keduanya primer
  bila produk ingin menonjolkan dua hasil). Pertahankan posisi di card hasil.

#### 9. Interview — unduhan berupa tautan teks

- **Lokasi:** `interview.html:63`.
- **Masalah:** "Unduh paket persiapan" adalah tautan di dalam `<p>`, berbeda
  dari unduhan Apply yang memakai tombol, dan target sentuhnya kecil.
- **Kaidah dilanggar:** 3, 5, 6.
- **Rekomendasi:** jadikan tombol sekunder 44px di `card-head` "Paket
  persiapan" atau di akhir card, konsisten dengan Apply.

#### 10. Report — navigasi "Buka laporan" berada di klaster aksi

- **Lokasi:** `report.html:14,19`.
- **Masalah:** submit "Buat ulang laporan" dan tautan navigasi "Buka laporan"
  berada di dua `.actions` yang berurutan dan keduanya berbentuk tombol. Setelah
  regenerate, pengguna juga otomatis diarahkan ke laporan, sehingga tautan ini
  tampak seperti langkah berikutnya dari aksi yang sama.
- **Kaidah dilanggar:** 4, 6.
- **Rekomendasi:** pindahkan "Buka laporan" ke `card-head` "Laporan" atau kanan
  atas area konten sebagai tautan tersier; pertahankan hanya satu tombol aksi di
  bawah form.

#### 11. Integrations — progres job di luar kartu pemicu

- **Lokasi:** tombol `integrations.html:23` dan `:37`, panel `_job.html`
  dirender setelah grid (baris 43).
- **Masalah:** klik "Sinkronkan Gmail" menampilkan status proses di bawah kedua
  kartu, bukan di kartu Gmail. Di desktop, Gmail ada di kiri dan panel status di
  bawah keduanya.
- **Kaidah dilanggar:** 12, 4.
- **Rekomendasi:** render status/progres job di dalam kartu yang memicunya
  (di bawah tombol), atau tampilkan badge status pada `card-head` kartu
  terkait. Panel job umum bisa tetap dipakai untuk halaman satu-aksi.

#### 12. Settings — alasan disabled tidak terlihat di dekat tombol

- **Lokasi:** `job.js` menonaktifkan semua submit; panel Proses di
  `settings.html:120` berada setelah kartu danger.
- **Masalah:** saat job berjalan, "Simpan pengaturan" dan "Hapus data" disabled,
  tetapi alasan hanya muncul di panel Proses paling bawah (atau di luar
  pandangan). State disabled terlihat tanpa penjelasan.
- **Kaidah dilanggar:** 8, 12.
- **Rekomendasi:** tampilkan alasan ringkas di dekat tombol yang disabled
  (teks bantuan satu baris di `.form-actions` atau judul kartu), atau
  nonaktifkan hanya form yang benar-benar terpengaruh.

#### 13. Landing — dua CTA "Masuk" bersaing

- **Lokasi:** `base.html:130` dan `index.html:15`.
- **Masalah:** topbar publik menampilkan tombol "Masuk" sekaligus hero
  menampilkan tombol "Masuk" primer. Dua target dominan untuk tujuan yang sama
  memecah perhatian.
- **Kaidah dilanggar:** 1.
- **Rekomendasi:** di landing, ubah topbar "Masuk" menjadi tautan teks atau
  sembunyikan; biarkan hero "Masuk" menjadi satu-satunya primer. Di halaman
  publik lain, topbar "Masuk" tetap boleh sebagai aksi tunggal.

#### 14. Outcome — notice di atas form

- **Lokasi:** `outcome.html:10`, tombol `:46`.
- **Masalah:** pesan sukses tampil di atas form, bukan setelah tombol Simpan.
  Jaraknya masih satu layar pendek, tetapi arah baca membuat feedback terlihat
  sebelum aksi.
- **Kaidah dilanggar:** 12 (ringan).
- **Rekomendasi:** pindahkan notice ke tepat setelah `.form-actions`.

#### 15. Expand/Upskill — label generik

- **Lokasi:** `action.html:13`.
- **Masalah:** label "Jalankan expand"/"Jalankan upskill" mencampur bahasa dan
  memakai nama proses internal. Aksi level halaman juga di kiri.
- **Kaidah dilanggar:** 11, 2.
- **Rekomendasi:** ganti dengan label tugas ("Kembangkan profil", "Susun
  rencana belajar") dan letakkan tombol di kanan atas `page-head`.

#### 16. Login — submit rata kiri

- **Lokasi:** `login.html:20`.
- **Masalah:** hanya satu aksi di halaman, tetapi tetap rata kiri dan 42.4px.
- **Kaidah dilanggar:** 2, 5.
- **Rekomendasi:** rata kanan (atau penuh-lebar di mobile) dan ikut perbaikan
  tinggi tombol global.

#### 17. Portals, Templates, Salary, Verify — alignment dan tinggi tombol

- **Lokasi:** `portals.html:19`, `templates.html:32`, `salary.html:24`,
  `verify.html:32`.
- **Masalah:** sejalan dengan temuan global 5 dan 4; tidak ada masalah hierarki
  atau proximity.
- **Kaidah dilanggar:** 2, 5.
- **Rekomendasi:** ikut konvensi `.form-actions` kanan + 44px; tidak perlu
  perubahan posisi lain.
- **Portals (`portals.html:19`).** "Tambah portal" di akhir form; panel proses
  dan tabel portal berada tepat setelah form, jadi feedback dekat. Cukup
  perbaiki posisi/tinggi.
- **Templates (`templates.html:32`).** "Daftarkan template" di akhir form;
  panel proses dan tabel template tepat di bawahnya. Cukup perbaiki
  posisi/tinggi.
- **Salary (`salary.html:24`).** "Cari acuan gaji" di akhir form; kartu hasil
  muncul langsung setelah form. Proximity feedback sudah benar.
- **Verify (`verify.html:32`).** "Periksa PDF" di akhir form; kartu hasil
  muncul langsung setelah form. Proximity feedback sudah benar.

#### 18. Chrome — navigasi dan aksi sudah terpisah

- **Lokasi:** `base.html:59,93,100,111-125`.
- **Masalah:** tidak ada pelanggaran. Sidebar hanya navigasi, tombol layout
  (hamburger) di topbar kiri, aksi sesi/logout berada di dropdown kanan dengan
  gaya bahaya dan pemisah. Semua target ≥44px, focus terlihat.
- **Kaidah:** 3, 5, 6, 7 terpenuhi.
- **Rekomendasi:** pertahankan; jadikan acuan untuk memindahkan aksi halaman
  lain ke area kanan atas.

### Rekapitulasi

| Severity | Jumlah temuan |
|---|---|
| Kritis | 0 |
| Besar | 3 (Dashboard, Settings feedback, Setup feedback) |
| Kecil | 14 |

## Daftar perbaikan berprioritas

### P0 — friksi utama (kerjakan lebih dulu)

1. **Dashboard: satu bar aksi di bawah `page-head`, rata kanan.** Satu primer
   "Cari lowongan", dua sekunder. Hapus section "Aksi cepat" di dasar.
   **Dampak:** langkah berikutnya terlihat tanpa scroll; hierarki jelas.
2. **Settings: feedback lokal per form.** Notice Simpan di kartu model, notice
   reset di kartu Hapus. **Dampak:** pengguna langsung tahu hasil aksinya,
   terutama error konfirmasi RESET.
3. **Setup: notice Simpan profil di kartu Edit profil.** **Dampak:** konfirmasi
   terlihat di dekat tombol; mengurangi save berulang.

### P1 — konsistensi sistemik

4. **Naikkan `.button` ke 44px.** **Dampak:** memenuhi target sentuh P8 di
   seluruh portal dan landing.
5. **Konvensi `.form-actions` rata kanan (desktop) + tumpuk penuh-lebar
   (≤768px).** **Dampak:** submit mengikuti akhir alur baca; mobile lebih mudah
   dijangkau.
6. **Samakan aksi unduhan.** Apply (dua sekunder setara), Interview (tombol
   sekunder), Dashboard tabel (target 44px). **Dampak:** satu bahasa visual
   untuk aksi yang sama; target sentuh lolos.
7. **Pisahkan "Buka laporan" dari klaster submit.** **Dampak:** navigasi dan
   aksi tidak lagi tertukar.

### P2 — polish

8. **Pola page action kanan atas** untuk Scrape, Rank, Apply, Setup, Portals,
   Templates, Expand, Upskill. **Dampak:** konsisten dengan aksi halaman lain.
9. **Alasan disabled di dekat tombol** saat job berjalan (Settings/Integrations).
   **Dampak:** state dapat dipahami tanpa scroll.
10. **Landing: hilangkan duplikasi "Masuk" di topbar.** **Dampak:** satu CTA
    dominan.
11. **Label action.html lebih spesifik.** **Dampak:** label memenuhi kaidah 11.

## Catatan konflik

- **Tinggi tombol 44px vs `docs/ui-ux-audit.md` P8.** Ringkasan audit lama
  menyebut target sentuh sudah naik; kenyataannya `.button` masih 42.4px.
  Laporan ini mengoreksi klaim tersebut. Resolusi: perlakukan temuan ini sebagai
  lanjutan P8, bukan audit ulang.
- **Submit rata kanan vs konvensi kiri saat ini (Prompt 20).** Tidak ada
  keputusan lama yang mewajibkan kiri, tetapi seluruh form kini konsisten kiri.
  Mengubah ke kanan menyentuh tampilan yang sudah disetujui. Resolusi: lakukan
  sebagai perubahan global sekali jalan agar kaidah 3 tetap terpenuhi; jangan
  mengubah sebagian halaman saja.
- **Aksi utama kanan-atas (desktop) vs zona jempol (mobile).** Kaidah 2 dan 9
  dapat bertabrakan untuk trigger proses. Resolusi: desktop kanan-atas, mobile
  penuh-lebar tepat setelah deskripsi; jangan menaruh aksi utama di sudut atas
  pada layar kecil tanpa alternatif bawah.
- **"Keluar" di dropdown user menu (Prompt 22) vs kaidah 6.** Logout adalah
  aksi sesi yang secara teknis navigasi. Prompt 22 sudah memutuskan bentuk
  danger + separator di menu. Tidak ada perubahan yang direkomendasikan; kaidah
  6 dinilai terpenuhi karena affordance-nya jelas berbeda.
- **Konfirmasi ganda Hapus data (dialog + ketik RESET) vs friksi.** Kaidah 7
  mewajibkan konfirmasi; dua lapis konfirmasi menambah gesekan. Ini keputusan
  keamanan dari audit sebelumnya dan tidak dinilai sebagai pelanggaran
  penempatan. Resolusi: pertahankan, tetapi tampilkan bantuan inline agar
  pengguna tidak salah ketik.
- **Dashboard "Aksi cepat" vs struktur dashboard Prompt 19.** Memindahkan bar
  aksi mengubah susunan dashboard yang sudah disetujui (stat card + tabel),
  tetapi tidak bertentangan dengan temuan P5/P6. Resolusi: pertahankan stat
  card dan tabel, pindahkan hanya bar aksi.
- **Panel job bersama (`_job.html`) vs feedback per kartu Integrations.**
  Memindahkan progres ke kartu berarti tidak lagi memakai satu panel global.
  Resolusi: gunakan panel job global untuk halaman satu-aksi dan badge/status
  lokal untuk kartu; tidak menambah route atau dependensi.

## Lampiran — checklist verifikasi untuk prompt perbaikan

1. Hitung tombol primer per section: `grep -n 'class="button"' portal/templates/*.html`.
2. Pastikan setiap submit berada di `.form-actions` dan posisinya kanan:
   periksa `portal/static/style.css:914`.
3. Ukur tinggi efektif: `.button` minimal `2.75rem` (44px).
4. Cek feedback: untuk setiap aksi, pastikan notice/error berada di section
   atau kartu yang sama.
5. Cek danger zone Settings: tetap terpisah, merah, konfirmasi, tidak
   berdampingan dengan Simpan.
6. Cek state: tombol disabled akibat job harus punya alasan terlihat di dekat
   tombol.
7. Cek 360/768/1024/1440: tidak ada overflow, aksi utama terjangkau, tombol
   penuh-lebar pada mobile bila diperlukan.
