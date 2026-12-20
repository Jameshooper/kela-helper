# Encrypted data and a Koti-style home-screen app

## Intent

Kela helper keeps personal data on the Home Assistant machine: names, personal identity codes,
IBANs, phone and address, every saved application with all its answers, kept photos of paper
forms, pending uploads and filled PDFs. The user wants that saved information encrypted, so a
copy of the files (or of a Home Assistant backup, which includes add-on data) shows nothing.

The user also wants Kela helper set up like their Koti app (`Jameshooper/koti`): a sidebar page
that runs inside Home Assistant with the normal login, and a home-screen icon on the iPhone that
opens straight to it.

The user approved this design as proposed ("Continue as you said").

## Goals

1. Everything personal that Kela helper writes to disk is encrypted at rest.
2. The key is unlocked only by the Kela PIN (or a one-time-shown recovery code, or the Claude
   token for Claude's tools). Without one of those the files are unreadable.
3. While the person uses the app the data is unlocked; it locks again after 15 minutes idle.
4. Existing installs are migrated on the first unlock after the update, without data loss.
5. A small Home Assistant integration adds a "Kela" sidebar page that shows the add-on's pages
   inside Home Assistant, and a home-screen icon (`/kela_static/app.html`) that opens straight
   to it, the way Koti does.
6. The look of Kela helper's own pages stays as it is (Home Assistant style).

## Non-goals

- Turning Kela helper into a pure integration: reading photos needs tesseract and poppler, which
  only the add-on image can install. The add-on keeps doing all the work.
- Replacing the PIN with the Home Assistant login: the PIN is what unlocks the encryption key.
- Encrypting the public blank Kela forms cache, the forms index, or the session secret.
- A Kela tab inside Koti (possible later; the integration's panel works the same way).

## Anti-goals

- Any plaintext copy of personal data left on disk after the migration or after a read
  (temporary OCR images included, beyond the seconds a read takes).
- A key stored next to the data in a form that opens it without the PIN, recovery code or token.
- Losing data on upgrade, or making the app unusable when the PIN is forgotten and the recovery
  code is kept.
- The integration getting more power than Koti's Food tab has: it only asks the Supervisor for
  the add-on's ingress page.

## Constraints

- Add-on: python:3.12-slim, Flask, gunicorn 1 worker / 4 threads, aarch64 and amd64, data in `/data`.
- HA ingress: relative links only; ingress pages need an admin user.
- Background reads run in a thread and need the key; the MCP endpoint runs without a browser session.
- The existing PIN is stored as a scrypt hash in `pin.json` (`auth.py`); the Claude token as a
  SHA-256 hash (`mcpserver.py`).
- Koti's pattern to follow: `custom_components/koti/panel.py` (static path, `panel_custom`
  registration, `add_extra_js_url` for `app-launch.js`), `www/app.html`, `www/app-launch.js`,
  and the Food tab's ingress embedding in `www/koti-panel.js` (`supervisor/api` calls for
  `/addons/<slug>/info` and `/ingress/session`, cookie `ingress_session`, revalidated every 60 s).

## Approaches

**A. Small integration in front of the add-on, data key wrapped by the PIN (chosen).**
The add-on stays the engine; a new `custom_components/kela` gives the sidebar page and
home-screen icon. All personal files are encrypted with one random data key, which is stored only
wrapped (encrypted) by keys derived from the PIN, a recovery code and the Claude token.

**B. Rewrite Kela helper as a pure integration like Koti (rejected).** Same login and look as
Koti, but tesseract and poppler cannot be installed into Home Assistant Core, so photo reading
would stop working.

**C. Encryption with a key file in `/data` (rejected).** No PIN prompt needed, but backups and
file copies carry the key with the data, so it protects nothing the user cares about.

## Design

### Encryption (add-on)

- **Keys.** On setup (or migration) the app makes a random 32-byte data key. It is stored only in
  `keys.json`, wrapped three times with AES-256-GCM:
  - by a key derived from the PIN (scrypt, own salt, separate from the PIN hash salt);
  - by a key derived from a recovery code (24 characters, shown once);
  - by a key derived from the Claude token, when one exists (re-wrapped when a token is made;
    removed when there is none).
- **Unlocking.** A correct PIN unwraps the data key into memory. The key lives only in the
  gunicorn worker's memory; restarting the add-on locks it. Every browser request touches an idle
  timer; after 15 minutes without requests the key is dropped and every session must unlock
  again. An MCP request unwraps the key with its token for that request only.
- **Recovery.** "Forgot PIN?" on the unlock page takes the recovery code, then asks for a new PIN;
  the data key is re-wrapped for the new PIN. A new recovery code can be made on the Connect /
  settings page while unlocked.
- **What is encrypted** (AES-256-GCM, random nonce per write, file format `KH1` + nonce + ciphertext):
  - profiles: `profiles/index.json` and each `profiles/<id>.json`;
  - applications: the sqlite file keeps only `id` and an encrypted blob holding everything else
    (person, form code, version, language, date, created time, fields);
  - kept originals, pending upload files and `job.json`, filled PDFs;
  - the deadlines tracker rows.
  Not encrypted: blank forms cache, forms index, `pin.json`, `keys.json`, `secret_key`,
  `mcp_token.sha256`.
- **Reading photos.** Uploads are written encrypted; the reader decrypts them into a temporary
  folder on `/dev/shm` when available (RAM), and deletes it as soon as the read ends.
  Downloads (filled PDFs, originals) are decrypted on the fly.
- **Migration.** On the first correct PIN after the update: make the data key, encrypt every
  existing personal file in place (write encrypted copy, then remove plaintext), and show the
  recovery code page before continuing. If the add-on stops halfway, the next unlock finishes the
  job (files already starting with `KH1` are skipped).
- **Library.** `cryptography` (AESGCM), added to the package and the add-on image.

### Koti-style integration (`custom_components/kela` in this repo)

- **Setup.** Settings → Devices & services → Add integration → Kela helper. The config flow finds
  the add-on (installed add-on whose slug ends in `kela_helper`, e.g. `local_kela_helper`) and lets
  the user change it.
- **Sidebar page "Kela"** (`/kela`, icon `mdi:file-document-edit`, admin only, as ingress needs).
  The page is a web component that asks the Supervisor for the add-on's ingress session and
  address, sets the `ingress_session` cookie, revalidates it every 60 s, and shows the add-on's
  pages full-size in a frame, with Home Assistant's toolbar (menu button on the phone). If the
  add-on is stopped or the user is not an admin, the page says so.
- **Home-screen icon.** `/kela_static/app.html` explains Share → Add to Home Screen and, when
  opened from the home screen, marks itself and goes to `/kela`; `app-launch.js` (loaded on Home
  Assistant's pages) brings that home-screen app back to `/kela` after it starts or after sign-in,
  exactly as Koti's does. Icons come from the add-on's existing icon.
- **One sidebar entry.** The README tells the user to turn off "Show in sidebar" on the add-on so
  only the integration's Kela page remains.
- **Install.** By hand (`custom_components/kela` into `/config/custom_components/`) or as a HACS
  custom repository (`hacs.json` at the repo root).

## Rules

- Nothing personal is written to disk in plaintext, except inside a read's RAM temp folder.
- A wrong PIN, recovery code or token never reveals whether data exists beyond what the PIN page
  already shows.
- The data key is never logged, never put in the session cookie, never written unwrapped.
- If `keys.json` is missing but encrypted files exist, the app refuses to start a new key and
  says the data cannot be opened (no silent wipe).

## Left to the builder

- Exact scrypt parameters (at least the PIN hash's `n=2**14, r=8, p=1`; higher if a Pi unlocks in
  under a second).
- How the idle timer is shared across the 4 threads (a lock around a timestamp is enough).
- Panel styling within Home Assistant's look; the icon sizes for `app.html`.
- Test layout for the integration (Koti uses `pytest-homeassistant-custom-component`).
