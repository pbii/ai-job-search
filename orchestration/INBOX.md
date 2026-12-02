# Inbox — pertanyaan agent → Muse

Ditulis oleh agent saat mentok. Satu pertanyaan = satu blok, dengan
format:

```markdown
## [YYYY-MM-DD HH:MM WIB] <nama-prompt> — BUTUH JAWABAN
- File: <file yang relevan>
- Yang sudah dicoba: ...
- Error / mentok: ...
- Opsi A: ... (yang saya sarankan)
- Opsi B: ... (alternatifnya)
- Pertanyaan: pilih A atau B?
Status: unanswered
```

Aturan agent: kalau ada yang tidak jelas, jangan menebak. Tulis ke
sini, commit + push file ini, lalu berhenti dengan exit code 2.
Jangan lanjut ke prompt berikutnya saat blocked.

Belum ada pertanyaan.
