# Queue

Daftar tugas orkestrasi. Satu baris per prompt. Status yang dipakai:

`pending → in_progress → blocked-butuh-jawaban → done → reviewed`

- `done` = agent selesai, test hijau, sudah commit + push.
- `reviewed` = Muse sudah review diff dan bilang lanjut. Hanya Muse
  yang boleh mengubah `done` menjadi `reviewed`.

| # | Prompt | Status | Branch | Commit | Catatan |
|---|--------|--------|--------|--------|---------|
| — | (belum ada prompt di antrean) | — | — | — | Prompt 37 sedang dikerjakan DeepSeek di luar loop; prompt fase berikutnya ditulis Muse ke `orchestration/prompts/` |

> Repo ini **public**. Jangan tulis data pribadi (nama lengkap, email,
> gaji, API key, kredensial apa pun) di file ini atau file
> `orchestration/` lainnya.
