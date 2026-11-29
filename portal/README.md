# Portal

## Run

```bash
python -m pip install -r portal/requirements.txt
export JOBSEARCH_PORTAL_PASSWORD='...'
python -m portal
# or
jobsearch portal --host 127.0.0.1 --port 8000
```

`JOBSEARCH_PORTAL_PASSWORD` is required at startup. `JOBSEARCH_PORTAL_SECRET`
uses `~/.config/jobsearch/portal_secret` (created once with mode 0600) when the
env is empty. `JOBSEARCH_PORTAL_SESSION_DAYS` defaults to 7 days.

## Bind public

Binding to `0.0.0.0`, `::`, or `*` prints an explicit warning at startup. Do not
expose the portal directly to a network. Run it only behind a reverse proxy with
TLS. The proxy should handle HTTPS termination, forwarding only to localhost.

## Security defaults

- All POST forms require a per-session CSRF token in a hidden field or the
  `X-CSRF-Token` header. Missing/wrong token → 403.
- Session cookies are HttpOnly and `SameSite=lax`. They are not marked Secure by
  default so localhost over HTTP works. Set
  `JOBSEARCH_PORTAL_SECURE_COOKIES=true` when the portal is behind HTTPS.
- Responses include `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`,
  `Referrer-Policy: no-referrer`, and a CSP limited to self-hosted assets
  (`default-src 'self'; script-src 'self'`). JavaScript is loaded from
  `portal/static/`, not inline.
- The generated report at `/report/view` is the only CSP exception: its
  self-contained dashboard uses inline `<style>` and a theme/filter `<script>`,
  so that response allows `'unsafe-inline'` for script and style. Every other
  portal page keeps the strict CSP without inline script.
- File parameters are resolved centrally by `portal/paths.py`: downloads may
  only come from `cv/`, `cover_letters/`, `documents/`, and `reports/`; verify
  only from `cv/` and `cover_letters/`; profile edits only the two profile
  files. Absolute paths, traversal, and symlinks escaping the repo/allowlist
  return 404.
- Secrets are not logged or shown in error pages. Login attempts do not write
  the submitted password to logs.
