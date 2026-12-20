# Kela Helper add-on

1. Settings, Add-ons, Add-on store, menu (⋮), Repositories: add `https://github.com/jameshooper/kela-helper`.
2. Find "Kela Helper" in the store (under this repository's name), Install, then Start. Home Assistant builds it on the server, which takes a few minutes the first time.
3. Updates appear in Settings like any other add-on's.

   By hand instead: `bash addon/build.sh /tmp/kela_helper`, copy it to `/addons/kela_helper` (Samba or SSH add-on), then Check for updates and install it from Local add-ons. Don't keep both: the store copy and the local copy are separate add-ons, each with its own data.
4. Open "Kela" in the sidebar. The first time, choose a PIN (at least 6 digits).
5. Optional direct link (for example over Tailscale): in the add-on's Network section set a host port for 8099/tcp, open `http://<tailscale-name>:<port>` on the iPhone, then Share, Add to Home Screen.

Data: everything personal in the add-on's `/data` is encrypted (see below). That folder is included in Home Assistant backups.

## Encryption (0.3.0)
- Profiles, saved applications, kept photos, pending uploads, filled forms and the deadlines list are encrypted (AES-256-GCM) with one data key. The key is stored only in `keys.json`, locked by your PIN, by a recovery code and by the Claude token, so a copy of the files or a backup shows nothing without one of them.
- After updating, the first PIN you enter encrypts what is already saved and shows a **recovery code**, once. Write it down: if you forget your PIN, "Forgot PIN?" on the PIN page takes the code and lets you choose a new PIN. A new code can be made on the Connect Claude page (the old one stops working).
- The app locks after 15 minutes without use, and when the add-on restarts.
- Keep `keys.json` with your backups. Without it the data cannot be opened, and the app says so instead of starting over.
- Claude: make a new token on the Connect Claude page after updating. A token from 0.2 can still find forms, but cannot read profiles or deadlines.
- Photos being read are decrypted only into memory (`/dev/shm`) and removed when the read ends.

## Kela in the sidebar and on the iPhone home screen
Install the **Kela helper** integration from this repository (`custom_components/kela`, see the main README). It adds a "Kela" sidebar page that opens these pages inside Home Assistant, and a home-screen icon via `/kela_static/app.html`. Then turn off **Show in sidebar** on this add-on's Info tab so only one Kela entry remains.
Kela's rules are in code (`travel.py`, `checklist.py`). `playbooks/*.yaml` hold the source pages and a `last_checked` date, and the app warns when that is more than 90 days old. When Kela changes a rule, change the code and update `last_checked` in the same commit.
Filled SV 4 forms are deleted after 24 hours. Open them in Adobe Acrobat Reader, because iOS Safari and Files previews may show the fields blank.

## What the app does now
- **Find any Kela form** by name or code, in Finnish (default) or English where Kela publishes it, download it from kela.fi and fill the personal details. Fields are matched by the printed label next to them; a preview shows what will be filled before you download. Forms the app has not been checked against can be guessed wrongly, so read the result before you use it.
- **Several profiles** (for example you and the children), all behind the one PIN. A profile's bank account is where that person's payment goes.
- **Read an older application** (PDF or photo) to copy details into a profile. The file is thrown away after reading; nothing is saved until you tick the values. Photo reading uses Tesseract and has not been tried on real scans.
- **Connect Claude**: "Connect Claude" makes a token. Add `<app address>/mcp` as an MCP server with that token as a Bearer token. Claude can find forms, check travel rules, list profile names and prepare a form, but never sees personal details and never submits anything. Reaching it from claude.ai away from home needs a public https address (for example Tailscale Funnel), which is your own setup.

The container image has not been built or run yet (no Docker where this was written); `run.sh` relies on `cd /app` so the playbooks folder is found.
