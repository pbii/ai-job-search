# Queue

Daftar tugas orkestrasi. Satu baris per prompt. Status yang dipakai:

`pending → in_progress → blocked-butuh-jawaban → done → reviewed`

- `done` = agent selesai, test hijau, sudah commit + push.
- `reviewed` = Muse sudah review diff dan bilang lanjut. Hanya Muse
  yang boleh mengubah `done` menjadi `reviewed`.

| # | Prompt | Status | Branch | Commit | Catatan |
|---|--------|--------|--------|--------|---------|
| 1 | `fase-2-1-cron-refresh` | pending | — | — | Fase 2.1: penjadwalan scrape otomatis (cron 2–4 jam, default 3 jam). Prompt 37 masih dikerjakan DeepSeek di luar loop. |

> Repo ini **public**. Jangan tulis data pribadi (nama lengkap, email,
> gaji, API key, kredensial apa pun) di file ini atau file
> `orchestration/` lainnya.
