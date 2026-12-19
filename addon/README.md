# Kela Helper add-on

1. `bash addon/build.sh /tmp/kela_helper`
2. Copy `/tmp/kela_helper` to `/addons/kela_helper` on the Home Assistant server (Samba or SSH add-on).
3. Settings, Add-ons, Add-on store, menu, Check for updates; open "Kela Helper" under Local add-ons; Install; Start.
4. Open "Kela" in the sidebar. The first time, choose a PIN (at least 6 digits).
5. Optional direct link (for example over Tailscale): in the add-on's Network section set a host port for 8099/tcp, open `http://<tailscale-name>:<port>` on the iPhone, then Share, Add to Home Screen.

Data: profile, PIN hash and tracker are in the add-on's `/data`. That folder is included in Home Assistant backups and the profile holds a bank account number, so encrypt any backup that leaves the server.
Kela's rules are in code (`travel.py`, `checklist.py`). `playbooks/*.yaml` hold the source pages and a `last_checked` date, and the app warns when that is more than 90 days old. When Kela changes a rule, change the code and update `last_checked` in the same commit.
Filled SV 4 forms are deleted after 24 hours. Open them in Adobe Acrobat Reader, because iOS Safari and Files previews may show the fields blank.

## What the app does now
- **Find any Kela form** by name or code, in Finnish (default) or English where Kela publishes it, download it from kela.fi and fill the personal details. Fields are matched by the printed label next to them; a preview shows what will be filled before you download. Forms the app has not been checked against can be guessed wrongly, so read the result before you use it.
- **Several profiles** (for example you and the children), all behind the one PIN. A profile's bank account is where that person's payment goes.
- **Read an older application** (PDF or photo) to copy details into a profile. The file is thrown away after reading; nothing is saved until you tick the values. Photo reading uses Tesseract and has not been tried on real scans.
- **Connect Claude**: "Connect Claude" makes a token. Add `<app address>/mcp` as an MCP server with that token as a Bearer token. Claude can find forms, check travel rules, list profile names and prepare a form, but never sees personal details and never submits anything. Reaching it from claude.ai away from home needs a public https address (for example Tailscale Funnel), which is your own setup.

The container image has not been built or run yet (no Docker where this was written); `run.sh` relies on `cd /app` so the playbooks folder is found.
