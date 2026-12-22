# Kela Helper add-on

1. Settings, Add-ons, Add-on store, menu (⋮), Repositories: add `https://github.com/jameshooper/kela-helper`.
2. Find "Kela Helper" in the store (under this repository's name), Install, then Start. Home Assistant builds it on the server, which takes a few minutes the first time.
3. Updates appear in Settings like any other add-on's.

   By hand instead: `bash addon/build.sh /tmp/kela_helper`, copy it to `/addons/kela_helper` (Samba or SSH add-on), then Check for updates and install it from Local add-ons. Don't keep both: the store copy and the local copy are separate add-ons, each with its own data.
4. Open "Kela" in the sidebar. The first time, choose a PIN of at least 10 digits. The PIN can only be chosen this way, through Home Assistant, not over the direct link.
5. Optional direct link (for example over Tailscale): in the add-on's Network section set a host port for 8099/tcp. Don't open that port to the internet or your whole LAN: put it behind `tailscale serve` (https, tailnet only), open that address on the iPhone, then Share, Add to Home Screen. Wrong PINs lock out the device that sent them for 15 minutes, and 20 wrong PINs over the direct link close it for everyone for 15 minutes, while the sidebar page keeps working.

Data: everything personal in the add-on's `/data` is encrypted (see below). That folder is included in Home Assistant backups, except the cached blank forms and the filled forms. Turn on Home Assistant's backup encryption too: a backup holds `keys.json`, so its safety then rests on your PIN alone.

## Encryption
- Profiles, saved applications, kept photos, pending uploads, filled forms and the deadlines list are encrypted (AES-256-GCM) with one data key. The key is stored only in `keys.json`, locked by your PIN, by a recovery code and by the Claude token, so a copy of the files or a backup shows nothing without one of them.
- After updating, the first PIN you enter encrypts what is already saved and shows a **recovery code**, once. Write it down: if you forget your PIN, "Forgot PIN?" on the PIN page takes the code and lets you choose a new PIN. A new code can be made on the Connect Claude page (the old one stops working).
- The app locks after 15 minutes without use, when the add-on restarts, and when you tap **Lock now** on Home. **Change PIN** is on Home too. Typing counts as use. If it locks while a page is open, the PIN is asked on that page when you save, so what you typed is kept.
- Each encrypted file is bound to its own name, so files cannot be swapped with one another.
- Keep `keys.json` with your backups. Without it the data cannot be opened, and the app says so instead of starting over.
- Claude: making a token asks for your PIN. The token opens the data by itself, so Claude's tools keep working while the app is locked. **Disconnect Claude** on the Connect Claude page stops the token at once. Claude sees profiles as "Profile 1", "Profile 2" unless you tick "Show profile names to Claude".
- Photos being read are decrypted only into memory (`/dev/shm`) and removed when the read ends.

## Kela in the sidebar and on the iPhone home screen
The add-on installs the **Kela helper** integration (`custom_components/kela`) into Home Assistant's config folder when it starts, and updates it when a newer version comes with the add-on; the Home page then asks you to restart Home Assistant and, the first time, to add **Kela helper** under Settings, Devices & services. The option **install_integration** turns this off (see the main README). The integration adds a "Kela" sidebar page that opens these pages inside Home Assistant, and a home-screen icon via `/kela_static/app.html`. Then turn off **Show in sidebar** on this add-on's Info tab so only one Kela entry remains.
Kela's rules are in code (`travel.py`, `checklist.py`). `kelahelper/data/playbooks/*.yaml` hold the source pages and a `last_checked` date, and the app warns when that is more than 90 days old. When Kela changes a rule, change the code and update `last_checked` in the same commit.
Filled forms (every form, not only SV 4) are deleted after 24 hours. Open them in Adobe Acrobat Reader, because iOS Safari and Files previews may show the fields blank.

## What the app does now
- **Find any Kela form** by name or code, in Finnish (default) or English where Kela publishes it, download it from kela.fi and fill the personal details. Fields are matched by the printed label next to them; a preview shows what will be filled before you download. A box is filled only when its label asks for exactly that detail of the applicant; boxes for a landlord, a workplace or a contact person, and boxes on later pages, are left blank. Labels can still be misread, so read the result before you use it.
- **Fill in for anyone**: a form's page asks who it is for (the current person by default) and shows that person's details, which you can fill in or correct there. New or corrected details are checked (ID and IBAN checksums, e-mail, phone) and saved to that person's profile. Clearing a detail there leaves it off that form only. Every filled form, also the SV 4 from the travel page, is saved as that person's application, so it is listed on their Profile page and its answers are offered the next time. The filled PDF opens in its own viewer, so the app stays where it was.
- **Answer on the form**: open a draft and tap "Answer on the form" to see Kela's own pages. Tap a box, and that part of the page is enlarged while you type or tick. Answers are saved as you go, and "Make the PDF" puts them in the form. Kela's wording is always visible, so this works for every form in the list.
- **Drafts**: a filled form is a draft until you tap "Mark as sent". Drafts are listed on Home. Open one to answer more questions in the app, then tap "Save and make the PDF": the PDF is made from everything saved there, so it can be made again after the old one is deleted. Forms Claude prepares are drafts too.
- **Several profiles** (for example you and the children), all behind the one PIN. A profile's bank account is where that person's payment goes.
- **Read an older application** (PDF or photo) to copy details into a profile. Nothing is saved until you press Save, and the profile only takes the values you tick. The original file is thrown away after reading unless you tick "Also keep the original file". A new copy of a form, in Finnish or English, reuses that application's answers, but never its dates, sums or signature. Photo reading uses Tesseract and has been tried on synthetic photos only.
- **Connect Claude**: "Connect Claude" makes a token. Add `<app address>/mcp` as an MCP server with that token as a Bearer token. Claude can find forms, check travel rules, list profile names and prepare a form, but never sees personal details and never submits anything. Reaching it from claude.ai away from home needs a public https address (for example Tailscale Funnel), which is your own setup.

## Security notes (0.4.0)
- Since 0.4.2 the add-on maps Home Assistant's config folder, only to install the integration. That step runs as root before the web app starts; the web app runs as its own user and cannot change anything in the config folder, but it can read the files there that are readable by everyone (for example `secrets.yaml` on most systems). Turning off **install_integration** stops the install, not the mapping.
- Every form carries a per-session token and pages refuse to be framed by other sites; the session cookie is named for this add-on and scoped to its own ingress path.
- The PIN is checked by unwrapping the data key (scrypt, 2^17), and tries are counted before the check, so parallel requests get no extra guesses. A PIN from 0.3 still works; the app asks you to change it to 10 digits.
- The container runs the app as an unprivileged user, installs Python packages only from `requirements.lock` with their hashes, and starts from a base image pinned by digest. Uploaded files are read with memory, CPU and page limits.
- The image has been built and run in Docker (with the Debian packages for Tesseract and Poppler left out, since that build machine could not reach Debian's servers). It has not been run on a real Home Assistant yet.
- Report security problems as described in `SECURITY.md`.
