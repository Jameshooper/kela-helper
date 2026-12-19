# Kela Helper Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A private local web app that prepares Kela applications (first slice: travel reimbursement and Kela taxi) by deciding the route, pre-filling Kela's official PDF forms from a local profile, and producing a checklist for the final OmaKela step.

**Architecture:** Flask app packaged as a Home Assistant add-on (Docker container, UI via HA ingress, data in `/data`) so it runs without Claude. Pure-logic modules (profile, playbooks, travel rules, PDF filling, checklist, tracker) with no web dependency, tested first; Flask routes are thin. Benefits are data (YAML playbooks), so new benefits add files, not code.

**Tech Stack:** Python 3.12, Flask, pypdf (AcroForm filling), PyYAML, sqlite3 (stdlib), pytest, reportlab (test fixture PDFs only).

**Spec:** `docs/design.md`

## Global Constraints

- Never submit to Kela, never log in to OmaKela, never touch bank-ID credentials.
- Profile and tracker data stay on the HA server (`/data`, path from env `KELA_DATA_DIR`, default `./data`); the container listens on 8099, reachable through HA ingress and, when James enables the host port mapping (disabled by default), directly over Tailscale; every page except unlock and the manifest needs the app's own PIN; no network calls except downloading blank official Kela forms by the user's explicit action.
- Must run with no AI or Claude dependency at runtime.
- All links and form actions are relative, because ingress serves the app under a path prefix.
- Do not log form field values or profile contents.
- Kela taxi is a booking (regional Kela number, copayment max EUR 25 per one-way trip), not an application; taxi after the trip cannot be reimbursed.
- SV 67 needed: taxi for health reasons (except single trips ordered by the healthcare provider), private healthcare, own car over 200 km one way to public healthcare. Not needed: own car under 200 km to public healthcare (0.33 EUR/km).
- Medical cost claims: SV 127, SV 128, SV 178; claim within 6 months of payment.
- Fill a fresh copy of the blank form; never edit in a browser.

## Review Focus

- Trip of exactly 200 km one way by own car: must follow the "over 200 km" rule only when strictly greater than 200 (Kela: under 200 needs none, over 200 needs SV 67); the app must say "check with Kela" at exactly 200.
- Private healthcare where treatment is not Kela-reimbursable: advice must say travel is not reimbursed, not just "get SV 67".
- Profile with a missing required field (e.g. bank account): filler must report the field as unfilled, not write an empty or placeholder value silently.
- Playbook older than 90 days: UI shows a "verify against kela.fi" warning.
- Non-ASCII names (ä, ö, å) in profile and PDF fields survive fill and round-trip.

---

### Task 1: Project skeleton and local profile store

**Files:**
- Create: `pyproject.toml`, `kelahelper/__init__.py`, `kelahelper/profile.py`, `tests/test_profile.py`

**Interfaces:**
- Produces: `@dataclass Profile(first_name, last_name, personal_id, phone, email, iban, address)` (all `str`, default `""`); `load_profile(path: Path) -> Profile`; `save_profile(profile: Profile, path: Path) -> None` (file mode 0600).

- [ ] **Step 1: `git init`, create the package and venv, add deps to `pyproject.toml`.**
- [ ] **Step 2: Write failing tests** `test_roundtrip_preserves_nordic_chars` (name "Äijä Öberg-Åström" survives save/load), `test_save_sets_owner_only_permissions` (`stat.S_IMODE == 0o600`), `test_load_missing_file_returns_empty_profile`.
- [ ] **Step 3: Run `pytest tests/test_profile.py -v`; Expected: FAIL (import error).**
- [ ] **Step 4: Implement `profile.py` with JSON storage, UTF-8, `ensure_ascii=False`.**
- [ ] **Step 5: Run tests; Expected: 3 PASS. Commit.**

### Task 2: Playbook loader

**Files:**
- Create: `kelahelper/playbooks.py`, `playbooks/travel_taxi.yaml`, `tests/test_playbooks.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `@dataclass Playbook(id, title, source_urls: list[str], last_checked: date, routes: dict, forms: list[str])`; `load_playbook(path: Path) -> Playbook` (raises `PlaybookError` on missing keys); `is_stale(pb: Playbook, today: date, max_age_days: int = 90) -> bool`.

- [ ] **Step 1: Write failing tests** `test_loads_valid_playbook`, `test_missing_source_urls_raises_playbook_error`, `test_is_stale_true_at_91_days_false_at_90`.
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement; seed `travel_taxi.yaml` with the Global Constraints facts and the Kela URLs `https://www.kela.fi/travel-costs`, `https://www.kela.fi/transport-by-taxi`, `https://www.kela.fi/reimbursements-of-travel-costs-how-to-claim`.**
- [ ] **Step 4: Run; Expected: PASS. Commit.**

### Task 3: Travel and taxi decision rules

**Files:**
- Create: `kelahelper/travel.py`, `tests/test_travel.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `@dataclass TripAnswers(mode: Literal["taxi","own_car","public"], provider: Literal["public","private"], one_way_km: float, treatment_kela_reimbursable: bool, provider_orders_single_trip: bool, after_the_fact: bool)`; `@dataclass Advice(route: Literal["book_taxi","claim_omakela","claim_form_sv4","not_reimbursed","check_with_kela"], needs_sv67: bool, notes: list[str])`; `decide_travel(a: TripAnswers) -> Advice`.

- [ ] **Step 1: Write failing tests** with exact assertions: taxi + before trip → `route == "book_taxi"`, `needs_sv67 is True`; taxi with `provider_orders_single_trip` → `needs_sv67 is False`; taxi `after_the_fact=True` → `route == "not_reimbursed"`; own car 150 km public → `needs_sv67 is False`; own car 250 km public → `needs_sv67 is True`; own car exactly 200 km → `route == "check_with_kela"`; private provider with `treatment_kela_reimbursable=False` → `route == "not_reimbursed"`; private provider reimbursable → `needs_sv67 is True`.
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement as ordered rules, first match wins; notes carry the EUR 25 copayment and the "book by 2 pm the day before" tip only for `book_taxi`.**
- [ ] **Step 4: Run; Expected: all PASS. Commit.**

### Task 4: PDF form filler

**Files:**
- Create: `kelahelper/pdffill.py`, `tests/conftest.py` (reportlab fixture generating a 3-field AcroForm PDF), `tests/test_pdffill.py`

**Interfaces:**
- Consumes: `Profile` from Task 1.
- Produces: `fill_form(blank: Path, mapping: dict[str, str], profile: Profile, out: Path) -> list[str]` where `mapping` maps PDF field name to a `Profile` attribute name; returns the PDF field names left unfilled (profile value empty or field absent).

- [ ] **Step 1: Write failing tests** `test_fills_mapped_fields`, `test_empty_profile_value_reported_not_written`, `test_unknown_pdf_field_reported`, `test_nordic_chars_roundtrip` (read back with pypdf `get_fields`).
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement with pypdf `PdfWriter.update_page_form_field_values` and `auto_regenerate=False`; set `NeedAppearances` true; write only to `out`, never to `blank`.**
- [ ] **Step 4: Run; Expected: PASS. Commit.**

### Task 5: SV 4 mapping, verified against the real form

**Files:**
- Create: `kelahelper/forms/sv4.py` (`SV4_MAPPING: dict[str, str]`, `SV4_URL`), `kelahelper/download.py` (`fetch_blank(url: str, dest: Path) -> Path`), `tests/test_sv4.py`

**Interfaces:**
- Consumes: `fill_form` (Task 4).
- Produces: `SV4_MAPPING`; `fetch_blank`.

- [ ] **Step 1: On James's machine (shell here cannot reach kela.fi), run `fetch_blank` for `https://www.kela.fi/benefit-forms/SV4e.pdf`, then dump field names with `pypdf.PdfReader(...).get_fields().keys()`; record them in `docs/sv4-fields.txt`.**
- [ ] **Step 2: Write failing test `test_sv4_mapping_names_exist_in_real_form`, skipped unless `KELA_SV4_PDF` env var points to the downloaded PDF; asserts every key in `SV4_MAPPING` is in the form's fields.**
- [ ] **Step 3: Write `SV4_MAPPING` for the applicant fields only (name, personal ID, phone, email, bank account); leave trip list and signature to James.**
- [ ] **Step 4: Run with the env var set; Expected: PASS. Without it: SKIPPED. If the form turns out to be XFA, not AcroForm, stop and report; fallback is to give James the checklist with values to copy.**
- [ ] **Step 5: Commit.**

### Task 6: Checklist generator

**Files:**
- Create: `kelahelper/checklist.py`, `tests/test_checklist.py`

**Interfaces:**
- Consumes: `Advice` (Task 3), unfilled-field list (Task 4).
- Produces: `build_checklist(advice: Advice, unfilled: list[str], forms: list[str]) -> list[str]` (ordered plain-English steps).

- [ ] **Step 1: Write failing tests** `test_taxi_checklist_says_book_by_phone_not_omakela`, `test_claim_checklist_names_tee_hakemus_and_attachments` (contains "Tee hakemus" and "SV 67" when `needs_sv67`), `test_unfilled_fields_listed_first`, `test_not_reimbursed_has_single_explanatory_step`.
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run; Expected: PASS. Commit.**

### Task 7: Submission tracker

**Files:**
- Create: `kelahelper/tracker.py`, `tests/test_tracker.py`

**Interfaces:**
- Produces: `Tracker(db_path: Path)` with `add(benefit_id: str, submitted_on: date, deadline: date | None) -> int`, `due_soon(today: date, within_days: int = 14) -> list[Row]`; `claim_deadline(paid_on: date) -> date` (six months later, clamped to month end).

- [ ] **Step 1: Write failing tests** `test_claim_deadline_six_months`, `test_claim_deadline_clamps_31_aug_to_28_feb_in_non_leap_year`, `test_due_soon_includes_boundary_day`.
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement with sqlite3, parameterised queries.**
- [ ] **Step 4: Run; Expected: PASS. Commit.**

### Task 8: Web UI

**Files:**
- Create: `kelahelper/app.py`, `kelahelper/templates/{base,profile,travel,result}.html`, `tests/test_app.py`

**Interfaces:**
- Consumes: Tasks 1-7.
- Produces: `create_app(data_dir: Path) -> Flask`; routes `GET/POST /profile`, `GET/POST /travel`, `GET /download/<name>`; `python -m kelahelper` listens on `0.0.0.0:8099` inside the container (host from env `KELA_HOST`, default `127.0.0.1` for local development).

- [ ] **Step 1: Write failing tests with Flask test client** `test_profile_post_saves_and_redirects`, `test_travel_post_taxi_shows_book_taxi_and_no_form_download`, `test_travel_post_own_car_shows_filled_sv4_link_when_fetched`, `test_stale_playbook_shows_verify_warning`, `test_pages_use_relative_links_only` (no `href` or `action` starting with `/` or `http` except Kela source links), `test_download_rejects_path_traversal` (`/download/..%2Fprofile.json` returns 404).
- [ ] **Step 2: Run; Expected: FAIL.**
- [ ] **Step 3: Implement thin routes calling `decide_travel`, `fill_form`, `build_checklist`; result page shows the checklist and the source URLs with last-checked date.**
- [ ] **Step 4: Run all tests with `pytest -v`; Expected: all PASS. Commit.**
- [ ] **Step 5: Manual check on James's machine: run the app, fill a profile, run a taxi scenario and an own-car 250 km scenario, open the generated SV 4 in Adobe Reader and confirm the applicant fields and Nordic characters.**

### Task 9: PIN gate and home-screen install

**Files:**
- Create: `kelahelper/auth.py`, `kelahelper/templates/{setup_pin,unlock}.html`, `kelahelper/static/manifest.webmanifest`, `kelahelper/static/icon-192.png`, `kelahelper/static/icon-512.png`, `tests/test_auth.py`
- Modify: `kelahelper/app.py` (before-request gate)

**Interfaces:**
- Consumes: `create_app` (Task 8).
- Produces: `set_pin(data_dir: Path, pin: str) -> None` (scrypt hash with random salt, file mode 0600); `verify_pin(data_dir: Path, pin: str, now: datetime) -> bool` (after 5 consecutive failures every attempt fails for 15 minutes); routes `GET/POST /setup-pin` (only while no PIN exists), `GET/POST /unlock`, `GET /manifest.webmanifest`; session cookie signed with a secret generated once into `/data`.

- [ ] **Step 1: Write failing tests** `test_all_pages_redirect_to_unlock_without_session`, `test_correct_pin_unlocks_session`, `test_setup_pin_unavailable_once_pin_exists` (returns 403), `test_five_wrong_pins_lock_out_even_correct_pin_for_15_minutes`, `test_lockout_ends_after_15_minutes`, `test_pin_never_stored_in_plain_text` (file content does not contain the PIN), `test_manifest_served_without_unlock_and_has_standalone_display`, `test_pin_must_be_at_least_6_digits`.
- [ ] **Step 2: Run `pytest tests/test_auth.py -v`; Expected: FAIL.**
- [ ] **Step 3: Implement with `hashlib.scrypt` and `hmac.compare_digest`; gate in `app.before_request`, exempting `/unlock`, `/setup-pin` (when no PIN set), `/manifest.webmanifest` and `/static/`; manifest uses `display: standalone` and relative `start_url`; add the two icons and the apple-touch-icon and `<meta name="apple-mobile-web-app-capable">` tags to `base.html`.**
- [ ] **Step 4: Run the full suite with `pytest -v`; Expected: all PASS. Commit.**

### Task 10: Home Assistant add-on packaging

**Files:**
- Create: `addon/config.yaml`, `addon/Dockerfile`, `addon/run.sh`, `addon/README.md`, `tests/test_addon_config.py`

**Interfaces:**
- Consumes: `python -m kelahelper` and env `KELA_DATA_DIR`, `KELA_HOST` (Task 8).
- Produces: a local add-on installable from `/addons/kela_helper` on the HA server.

- [ ] **Step 1: Write failing tests** `test_config_enables_ingress_on_8099` (`ingress is True`, `ingress_port == 8099`), `test_direct_port_disabled_by_default` (`ports == {"8099/tcp": None}`, so the host mapping is off until James sets it), `test_config_supports_aarch64_and_amd64`, `test_run_script_sets_data_dir_to_slash_data`.
- [ ] **Step 2: Run `pytest tests/test_addon_config.py -v`; Expected: FAIL.**
- [ ] **Step 3: Write `config.yaml` (name "Kela Helper", slug `kela_helper`, `panel_icon: mdi:file-document-edit`, `panel_title: Kela`, `panel_admin: true`, `init: false`), a Dockerfile on the HA Python base image installing the package, and `run.sh` exporting `KELA_DATA_DIR=/data` and `KELA_HOST=0.0.0.0`.**
- [ ] **Step 4: Run; Expected: PASS. Commit.**
- [ ] **Step 5: Manual check on the HA server: copy `addon/` plus the package into `/addons/kela_helper`, reload the add-on store, install, start, open Kela from the sidebar; then set a host port in the add-on's Network settings, open `http://<tailscale-name>:<port>` on the iPhone, set the PIN, and add it to the home screen; confirm the profile survives an add-on restart and that Task 5's real-form field check passes inside the add-on, where kela.fi is reachable.**
- [ ] **Step 6: Document in `addon/README.md` that backups contain the profile and should be encrypted if they leave the server.**

### Later slices (not in this plan)

Medical cost claims (SV 127, SV 178) and other benefits: add a playbook, a mapping and rules per benefit, following Tasks 2, 3 and 5.
