# Guideline Layout Form & Tombol

Dokumen ini adalah acuan permanen untuk setiap perubahan atau penambahan
screen ber-form di portal. Jika prompt baru bertentangan dengan aturan di sini,
implementasi mengikuti guideline ini dan penyimpangan harus dilaporkan.

## Aturan

1. **Field sendirian = full-width container.**
   Satu field dalam satu baris memakai lebar 100% container form. Di dalam
   `.field-grid`, field seperti ini wajib memakai `.field--wide`
   (`grid-column: 1 / -1`).

2. **Field sebaris berbagi rata.**
   Dua field dalam satu baris = 50% / 50%. Tiga field = 33% / 33% / 33%.
   Tidak ada field yang dibatasi 80% atau persentase lain.
   - Dua field: `.field-grid` (grid dua kolom bawaan).
   - Tiga field: `.field-grid field-grid--3`. Class ini cadangan untuk form
     3-kolom di masa depan; belum ada halaman yang memakainya saat ini.

3. **Tidak ada field pendek.**
   `.field--short` dan `max-width: 13rem` sudah dihapus. Field yang tampak
   pendek hanya boleh terjadi karena berbagi baris dengan field lain.

4. **Form selebar container halaman.**
   `.form` tidak punya `max-width`. Form membentang selebar container yang
   sama dengan kartu/section lain di halaman tersebut. Contoh: form Outcome
   harus selebar kartu "Riwayat lamaran" di bawahnya.

5. **Satu ukuran tombol standar.**
   Semua `.button` dan variannya memakai ukuran yang sama:
   - `min-width: 11rem`
   - `min-height: 2.75rem`
   - `padding: 0.65rem 1.1rem`
   - `font-size: 0.86rem`

   Varian (`--secondary`, `--danger`) hanya boleh berbeda warna. Gunakan
   `min-width`, bukan `width` tetap, agar label panjang seperti
   "Menyinkronkan…" atau "Cari acuan gaji" tidak terpotong. Tombol tidak
   pernah dibuat full-width.

   **Pengecualian — link navigasi topbar.** Link "Masuk" di topbar
   (`.topbar-login`) bukan tombol aksi, jadi tidak memakai `min-width: 11rem`.
   Gaya rampingnya mengikuti tinggi topbar/chip pengguna:
   `min-height: 2.75rem` dan `padding: 0.3rem 0.9rem`.

6. **Pengecualian kartu auth.**
   `.auth-card` (login) tetap kartu terpusat sempit, maksimal `30rem`.
   Field di dalamnya tetap full-width terhadap kartu auth tersebut. Halaman
   tanpa form (landing, dashboard) tidak mengikuti layout form.

7. **Mobile.**
   Pada `max-width: 768px`, semua `.field-grid` dan `.field-grid--3`
   runtuh menjadi satu kolom; setiap field 100%. Tombol tetap ukuran standar
   dan tidak full-width. Tidak boleh ada overflow horizontal.

8. **Aksi utama FAB bukan `.button`.**
   Aksi utama yang sudah dipindah ke FAB memakai class `.fab*`, bukan
   `.button`, sehingga tidak ikut ukuran standar 11rem. Halaman yang memakai
   FAB: dashboard, scrape, rank, report, setup.

9. **Konten langsung di bawah topbar.**
   `main.content` tidak punya `padding-top`; konten halaman langsung di
   bawah topbar tanpa pita kosong. Section pertama di setiap halaman
   (`.section:first-child` dan `.stat-section:first-child`) tidak punya
   `margin-top`; jarak antar-section berikutnya tetap
   `clamp(1.25rem, 3vw, 2rem)`.
   - Anak pertama di dalam section pertama juga tidak punya
     `margin-top`, sehingga `margin-top: 1rem` milik `.form` tidak runtuh
     ke atas menjadi pita 16px. `margin-top` `.form` di posisi lain tetap.
   - Bila section pertama kosong (mis. hanya berisi alert kondisional yang
     tidak muncul, seperti Settings), section berikutnya mengambil
     `margin-top: 0`.
   - Bila section pertama hanya berisi FAB (tidak ada konten terlihat,
     seperti Scrape/Rank/Setup tanpa job aktif), section pertama yang
     terlihat setelahnya juga mengambil `margin-top: 0`; saat panel job
     tampil, panel itulah yang menempel ke topbar.
   - Padding bawah `.content` tetap `clamp(2rem, 5vw, 3.5rem)`; halaman
     ber-FAB tetap menambah `padding-bottom: 5.5rem`.
   - Batas lebar dan pemusatan kiri-kanan lewat `.content-inner`
     (`--content-max: 82rem`) TIDAK berubah.
   - Pengecualian: `.hero` di landing memakai `padding-block` sendiri, dan
     `.auth-card` login memakai `margin: … auto`; keduanya dipertahankan.

10. **Tombol aksi rata kanan, label simpan lugas.**
    `.form-actions` rata kanan (`justify-content: flex-end`), sehingga semua
    tombol submit form berada di kanan bawah, termasuk "Masuk" di
    `.auth-card` dan "Hapus data" di form danger-zone Settings.
    - `.actions` global TIDAK diubah (hero landing tetap kiri). Baris hasil
      Apply memakai `.actions--end`; "Buka laporan" di Report (secondary)
      tetap kiri.
    - Tombol simpan memakai label "Simpan" saja, dengan busy-label
      "Menyimpan…". Tidak ada label penjelas tambahan.
    - Pengecualian posisi: hero landing (kiri), halaman 404 (tengah), link
      "Masuk" topbar, dan FAB (sudah kanan bawah).

11. **Toggle sidebar rail tanpa kedip.**
    Di desktop (≥769px), `.nav-toggle` menciutkan sidebar ke rel ikon
    (`--sidebar-rail`, 72px) dan mengembalikannya penuh dalam 0.2s. Selama
    transisi, mode rel dipertahankan tetapi isinya tidak boleh "blink":
    - Ikon nav dijangkarkan lewat `padding-left` yang saling menutupi
      perubahan padding sidebar, sehingga posisi X ikon tetap walau lebar
      beranimasi (bukan `justify-content`, yang tidak bisa ditransisikan).
    - Label, brand-text, dan teks heading di-fade lewat `opacity` (0.12s)
      dengan `white-space: nowrap` + `overflow: hidden`, jadi tidak pernah
      membungkus/meluber saat rel masih sempit.
    - Heading memakai tinggi kotak yang sama di kedua state; garis pemisah
      muncul sebagai `::after` yang di-fade, bukan dengan mengubah tinggi,
      agar link tidak bergeser vertikal.
    - `.sidebar` memakai `overflow-x: hidden` supaya `overflow-y: auto`
      tidak memunculkan scrollbar horizontal di tengah animasi.
    State, `aria-label`, tooltip `title`, localStorage, drawer mobile, dan
    durasi 0.2s tidak berubah. `prefers-reduced-motion` mematikan semua
    transisi ini.

12. **Mode rel harus benar sejak first paint (bukan setelah JS).**
    Karena `forms.js` dimuat `defer`, menerapkan `sidebar-collapsed` hanya
    dari localStorage membuat halaman sempat tampil melebar lalu menciut
    saat pindah halaman. Karena CSP melarang inline script/style, state
    disimpan juga di cookie `sidebar_collapsed` (isi hanya `0`/`1`,
    `path=/`, `SameSite=Lax`) yang ditulis `forms.js` setiap toggle, lalu
    `base.html` merender `<body class="sidebar-collapsed">` dari cookie itu
    saat request. Hasilnya:
    - State rel tersimpan → halaman baru langsung rel 72px sejak first
      paint, tanpa animasi load.
    - State penuh tersimpan → halaman baru langsung penuh, tanpa animasi.
    - `forms.js` tetap membaca localStorage dan menyelaraskan cookie dari
      nilai itu saat load (fallback + migrasi). Pengguna yang sudah punya
      `localStorage=1` sebelum fitur ini boleh berkedip sekali pada
      pemuatan pertama; setelah cookie tertulis, pemuatan berikutnya tidak
      berkedip lagi.
    Class hanya dirender untuk sesi login; cookie diabaikan di halaman
    publik. Cookie ini tidak menyentuh session/login.

## Contoh

### Outcome — sebelum (salah)

```css
.form { max-width: 46rem; }
```

Form atas hanya 46rem, sedangkan kartu "Riwayat lamaran" selebar
`.content-inner`. Field atas tidak pernah selebar kartu di bawahnya.

### Outcome — sesudah (benar)

```css
.form { display: grid; gap: 1.15rem; margin-top: 1rem; }
```

```html
<form class="form" method="post" action="/outcome">
  <div class="field-grid">
    <div class="field">...</div>
    <div class="field">...</div>
    <div class="field">...</div>
    <div class="field">...</div>
  </div>
  <div class="field field--wide">...</div>
  <div class="form-actions">
    <button class="button" type="submit">Simpan</button>
  </div>
</form>
```

Form dan kartu "Riwayat lamaran" sama-sama selebar container halaman.

### Filter tanggal Min/Maks (benar)

Dua field tanggal yang berdampingan memakai `.field-grid` tanpa pembatas
tambahan sehingga masing-masing 50%:

```html
<div class="field-grid">
  <div class="field">
    <label for="date-min">Tanggal Min</label>
    <input id="date-min" name="date_min" type="date">
  </div>
  <div class="field">
    <label for="date-max">Tanggal Maks</label>
    <input id="date-max" name="date_max" type="date">
  </div>
</div>
```

### Field sendirian (benar)

```html
<div class="field field--wide">
  <label for="url">Alamat lowongan</label>
  <input id="url" name="url" type="url">
</div>
```
