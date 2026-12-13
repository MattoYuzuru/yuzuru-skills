# Environment Setup

Read this reference when setting up a new machine, connecting a local CDP Chrome session, or configuring TLS proxies.

## Zero-Dependency Runtime

All API read, download, sync, and write commands in `scripts/lms.py` use only the Python 3.10+ standard library (`urllib.request`, `http.cookiejar`, `ssl`, `socket`). No third-party packages or browser launches are required during normal API usage.

## Storage State Location

Session cookies are stored outside any repository with `0600` permissions:

- POSIX: `$XDG_CONFIG_HOME/central-university-lms/storage-state.json` (default `~/.config/central-university-lms/storage-state.json`)
- Windows: `%LOCALAPPDATA%\central-university-lms\storage-state.json`
- Override: `CENTRAL_UNIVERSITY_LMS_STATE` or `--storage-state <path>`

If the primary path does not exist yet, `lms.py` also falls back on read to `~/.config/yuzuru-codex-skills/central-university-lms/storage-state.json`. Only non-expired cookies matching `my.centraluniversity.ru` or `.centraluniversity.ru` are retained; Keycloak SSO cookies (`id.centraluniversity.ru`) are excluded.

## Authentication Options

1. **Import from an existing local Chrome DevTools session** (no Playwright needed):

   ```bash
   python3 scripts/lms.py sync-session --cdp-url http://127.0.0.1:<port>
   ```

   You can also set `CENTRAL_UNIVERSITY_LMS_CDP_URL=http://127.0.0.1:<port>` (or pass `--cdp-url` directly). Loopback origins (`127.0.0.1`, `localhost`, `::1`) are enforced, and proxy env vars are bypassed for CDP.

2. **Interactive headed browser login** (requires optional Playwright):

   ```bash
   python3 scripts/bootstrap.py
   <python-from-bootstrap> scripts/lms.py login
   ```

   `bootstrap.py` installs `playwright` into `$XDG_CACHE_HOME/central-university-lms/venv` (or `%LOCALAPPDATA%\central-university-lms\venv`, override via `CENTRAL_UNIVERSITY_LMS_VENV`). Use headed mode because headless login triggers Yandex SmartCaptcha.

## TLS Inspection Proxies

If an institutional TLS-inspection proxy terminates HTTPS, point Python to the trusted root PEM bundle:

```bash
export SSL_CERT_FILE=/path/to/trusted-corporate-root.pem
# Also honored: REQUESTS_CA_BUNDLE or NODE_EXTRA_CA_CERTS
```

Never disable certificate verification.
