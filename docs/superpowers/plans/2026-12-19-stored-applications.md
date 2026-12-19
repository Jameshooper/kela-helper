# Stored Applications Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read photos/scans of old Kela applications by lining them up with the blank form, let the user review and edit every value, store them per person, and reuse them to pre-fill new forms.

**Architecture:** A new `reader.py` identifies the form from OCR text, aligns each photo page to the rendered blank page with OpenCV, and reads every widget (OCR for text, ink share for tick boxes). Reading runs in a background thread (`jobs.py`) so requests stay under gunicorn's 30 s timeout; the result waits in a job folder until the user saves it on the review page into `applications.py` (sqlite). Templates follow the existing design system in `base.html`.

**Tech Stack:** Flask, Jinja2, pypdf, pdfminer.six, sqlite3, OpenCV (`opencv-python-headless`) + numpy, tesseract (fin+eng) and `pdftoppm` via subprocess, pytest + reportlab (+ Pillow, which reportlab brings).

**Spec:** `docs/superpowers/specs/2026-12-19-stored-applications-design.md`

## Global Constraints

- All links and redirects are relative (HA ingress); templates use `{{ root }}`, redirects use `rel()` or relative strings.
- Personal files are written owner-only (`fsutil.write_private`, dirs `0o700`).
- Nothing is written to the applications database before the user presses Save.
- Nothing leaves the machine: no network calls except the existing kela.fi blank-form fetch.
- Upload accepts PDF, JPG, PNG; several files (one per page, in order), at most 6 files; `MAX_CONTENT_LENGTH` becomes 40 MB.
- Reading never runs inside a request; it runs in a background thread.
- Profile updates from a scan stay opt-in per value (existing `SCAN_ATTRS`/`SCAN_VALID`).
- Profile values win over stored-application values for the profile's own fields when filling.
- Upload copy must not say "nothing is kept"; it says what is kept: "The values you save are kept on this Home Assistant, and the original file too if you leave “Keep the original file” on."
- Local dev: `sudo apt-get install -y tesseract-ocr tesseract-ocr-fin` and `.venv/bin/pip install opencv-python-headless`; tests needing tesseract skip when `shutil.which("tesseract")` is None.
- `dist/kela_helper/` is regenerated with `addon/build.sh dist/kela_helper` in the last task.

## Review Focus

1. **iPhone photo taken sideways** (EXIF orientation) — reads as upright; `load_pages` applies EXIF orientation. Test in Task 3.
2. **Fewer photos than form pages, or one page that will not align** — the other pages are still read; fields of the missing page come back empty and `unsure`, with a note "Page 2 could not be lined up". Test in Task 3.
3. **Form code not found, not in the index, or blank download fails (offline)** — result has `form_code=None`, a note, and plain-text profile candidates; review page asks to pick the form. Test in Task 3 and Task 5.
4. **Several large phone photos (3 × 5 MB)** — accepted, not a 413. Test in Task 5.
5. **Active person changed in another tab while reviewing** — saves to the person shown on the review page (stored on the job), not the session's current person. Test in Task 5.

---

### Task 1: Person picker on home, select returns to the page it came from

**Files:**
- Modify: `kelahelper/app.py` (`home`, `profiles_select`)
- Modify: `kelahelper/templates/home.html`, `kelahelper/templates/profile.html`
- Create: `kelahelper/templates/_person_picker.html`
- Test: `tests/test_ui.py`

**Interfaces:**
- Produces: macro `person_picker(profiles, active, next)` in `_person_picker.html` rendering `<form method="post" action="{{ root }}profiles/select">` with `<select id="pid" name="id" onchange="this.form.submit()">`, a hidden `next`, and a `<noscript>` submit button. `profiles_select` accepts `next` in `{"", "profile", "scan"}` (anything else → `"profile"`) and redirects to `rel(next)` (empty → home).
- Produces: `home()` passes `profiles=profiles.list(), active=active_id()`.

- [ ] **Step 1: Write the failing tests**

```python
def test_home_has_person_picker_with_active_selected(tmp_path):
    client, app = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    html = client.get("/").get_data(as_text=True)
    assert 'action="profiles/select"' in html
    assert '<option value="anna" selected' in html

def test_select_from_home_returns_home(tmp_path):
    client, _ = make_client(tmp_path)
    client.post("profiles/new", data={"label": "Anna"})
    r = client.post("profiles/select", data={"id": "me", "next": ""})
    assert r.headers["Location"] in ("../", "./")

def test_select_ignores_unknown_next(tmp_path):
    client, _ = make_client(tmp_path)
    r = client.post("profiles/select", data={"id": "me", "next": "https://evil.example"})
    assert r.headers["Location"].endswith("profile")
```

- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_ui.py -k "person_picker or select_from_home or unknown_next" -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the macro, use it on home (top, above "Coming up") and profile (replacing the inline select, keeping add/delete there), and the `next` handling.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: all pass (existing profile-select tests still pass).
- [ ] **Step 5: Commit** `git commit -m "Pick the active person on the home page"`

---

### Task 2: Application store (sqlite)

**Files:**
- Create: `kelahelper/applications.py`
- Modify: `kelahelper/app.py` (create store; `profiles_delete` also calls `delete_for_profile`)
- Test: `tests/test_applications.py`

**Interfaces:**
- Produces:
  ```python
  @dataclass
  class Field:
      name: str; label: str; kind: str  # "text" | "check"
      page: int; value: str; unsure: bool = False   # check: "on" or ""

  @dataclass
  class Application:
      id: int; profile_id: str; form_code: str; form_version: str; language: str
      form_date: str          # ISO "YYYY-MM-DD" or ""
      created_at: str         # ISO datetime
      originals: list[str]    # file names under originals/<id>/
      fields: list[Field]

  class ApplicationStore:
      def __init__(self, db_path: Path, originals_dir: Path): ...
      def add(self, profile_id: str, form_code: str, form_version: str, language: str,
              form_date: str, fields: list[Field], created_at: str,
              originals: list[Path] | None = None) -> int
      def get(self, app_id: int) -> Application | None
      def list_for(self, profile_id: str) -> list[Application]      # newest form_date first, then created_at
      def update(self, app_id: int, *, profile_id: str, form_code: str, form_date: str,
                 values: list[str]) -> None                          # values in field order
      def delete(self, app_id: int) -> None                          # also removes originals/<id>/
      def delete_for_profile(self, profile_id: str) -> None
      def latest_for(self, profile_id: str, form_code: str) -> Application | None
      def original_path(self, app_id: int, name: str) -> Path | None  # None unless name is in originals
  ```
- Tables: `applications(id INTEGER PRIMARY KEY, profile_id, form_code, form_version, language, form_date, created_at)`, `application_fields(application_id, position, name, label, kind, page, value, unsure)`. DB file `data/applications.db`, chmod 600; originals copied to `data/originals/<id>/page-<n><ext>`, dirs 700, files 600.

- [ ] **Step 1: Write the failing tests** — `test_add_and_get_roundtrip` (all fields equal, kinds and ticks kept), `test_list_for_only_that_person_newest_first`, `test_update_changes_values_code_date_and_person`, `test_delete_removes_row_fields_and_originals` (asserts the `originals/<id>` dir is gone), `test_delete_for_profile`, `test_latest_for_picks_newest_of_that_code`, `test_original_path_rejects_unknown_names` (`"../applications.db"` → None), `test_files_are_private` (`stat.S_IMODE(...) == 0o600` for db and an original), and in `tests/test_app.py` `test_deleting_person_deletes_their_applications`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_applications.py -v` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `ApplicationStore`; one sqlite connection per call (Flask threads), `PRAGMA foreign_keys=ON` with `ON DELETE CASCADE` on fields.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Store applications per person in sqlite"`

---

### Task 3: Widgets and the reader (identify, align, read)

**Files:**
- Modify: `kelahelper/autolabel.py` (add `form_widgets`)
- Create: `kelahelper/reader.py`
- Modify: `pyproject.toml` (dependencies add `"opencv-python-headless"`, `"numpy"`)
- Test: `tests/test_autolabel.py`, `tests/test_reader.py`

**Interfaces:**
- Consumes: `FormIndex.get(code)`, `normalize_code`, `find_candidates` from `scan.py`, `Field` from Task 2 (reader returns the same field shape).
- Produces:
  ```python
  # autolabel.py
  @dataclass(frozen=True)
  class Widget:
      page: int; name: str; kind: str          # "text" | "check"
      rect: tuple[float, float, float, float]  # PDF points, x0,y0,x1,y1
      label: str; on_value: str                # check: its "on" appearance name e.g. "/1"; text: ""
  def form_widgets(pdf: Path) -> list[Widget]  # page order, then top-to-bottom, left-to-right

  # reader.py
  @dataclass
  class ReadResult:
      form_code: str | None; form_version: str; language: str  # "fi" | "en"
      form_date: str                     # ISO or ""
      fields: list[Field]                # applications.Field
      candidates: dict[str, str]         # profile attr -> value (validated)
      notes: list[str]                   # shown on the review page
  def load_pages(files: list[Path], dpi: int = 200) -> list[np.ndarray]   # grayscale, EXIF-upright
  def identify(text: str, index: FormIndex) -> tuple[str | None, str]     # (code, "MM.YY" or "")
  def guess_language(text: str) -> str
  def align(photo: np.ndarray, blank: np.ndarray) -> np.ndarray | None   # warped to blank's shape
  def tick_state(photo: np.ndarray, blank: np.ndarray, box: tuple[int, int, int, int]) -> tuple[bool, bool]  # (ticked, unsure)
  def read_application(files: list[Path], index: FormIndex,
                       blank_for: Callable[[str, str], Path],      # (code, lang) -> blank PDF
                       ocr_text: Callable[[np.ndarray], str] = default_ocr_text,
                       ocr_field: Callable[[np.ndarray], tuple[str, float]] = default_ocr_field,
                       form_hint: tuple[str, str] | None = None,   # (code, lang) chosen by the user
                       ) -> ReadResult
  ```
- Rules pinned here:
  - Check widgets: `/FT /Btn` without the pushbutton (bit 17) and radio (bit 16) flags; `on_value` = the `/AP /N` key that is not `/Off`; label = nearest printed line to the right on the same row (within 250 pt), else `nearby_labels`.
  - Identify: search the OCR text of page 1 for `([A-Z]{1,3})\s?(\d{1,3})e?\s+(\d{2}\.\d{2})` and then without the version; first match whose `normalize_code` is in the index wins.
  - Form hint: when given, use that code and language without guessing; still read the version from the
    OCR text; if the text names a different indexed code, add the note `"The photo looks like {found}, you chose {chosen}"`.
  - Language: `"en"` if the text has more of {"the","and","application","date"} than of {"ja","tai","hakemus","päiväys"}, else `"fi"`.
  - Rendering blanks: `pdftoppm -r 200 -gray`; point → pixel: `x*200/72`, `(page_height - y)*200/72`.
  - Align: ORB (5000 features), BF Hamming with ratio test 0.75, `findHomography(RANSAC, 5.0)`; return None if fewer than 25 inliers.
  - Tick: inside the box shrunk by 15 %, binarise (Otsu) both images, ink share = photo ink − blank ink; ticked if > 0.12, unsure if 0.06–0.20.
  - Text: crop rect padded 4 px; `ocr_field` returns (text, confidence 0–100); unsure if text empty-but-ink-present or confidence < 60.
  - Date: first text field whose folded label contains "paivays", "paivamaara" or "date" and whose value parses as `d.m.yyyy` (or `d.m.yy`) → ISO; else empty.
  - Pages: photo page i ↔ blank page i; a missing or unalignable page gives its fields `value=""`, `unsure=True`, note `"Page {n} could not be lined up"`.
  - Fallback (no code, code not in index, blank fetch raises `OSError`/`ValueError`): `form_code=None`, `fields=[]`, note `"Could not recognise the form"`, candidates from `find_candidates` over all OCR text.
  - `candidates`: `find_candidates` over the joined text-field values plus OCR text.

- [ ] **Step 1: Write the failing tests**
  - `test_form_widgets_lists_text_and_checkboxes_with_labels` — reportlab PDF with a text field labelled "Henkilötunnus" above it and a checkbox with "Haen ensimmäistä kertaa" to its right; asserts kinds, labels and a non-empty `on_value` starting with "/".
  - `test_identify_finds_code_and_version` — `identify("SV 4  02.23 www.kela.fi", FormIndex.load()) == ("SV4", "02.23")`; unknown `"ZZ 99 01.20"` → `(None, "")`.
  - `test_guess_language`.
  - `test_align_recovers_rotated_scaled_page` — render a reportlab page with text and boxes via `pdftoppm`, rotate 4° and scale 0.9 with `cv2.warpAffine`, `align` back; mean absolute difference to the blank < 25.
  - `test_tick_state_detects_tick_and_ignores_empty_box`.
  - `test_read_application_end_to_end_with_fake_ocr` — blank with 2 text fields + 1 checkbox; "photo" = rendered filled copy, rotated 3°; `ocr_text` returns `"XY 1 01.24"`, `ocr_field` returns `("131052-308T", 90)` for any crop with ink and `("", 0)` otherwise; a one-entry `FormIndex` with `XY1`; asserts code, version, ticked checkbox `"on"`, the untouched field `""`, `candidates["personal_id"] == "131052-308T"`.
  - `test_read_application_missing_second_page_is_partial`.
  - `test_form_hint_skips_recognition` (ocr_text returns no code; hint `("XY1","fi")` → code XY1, fields read) and
    `test_form_hint_mismatch_is_noted` (ocr_text says `"XY 2 01.24"`, hint XY1 → code XY1 and the note).
  - `test_read_application_unknown_form_falls_back` and `test_read_application_blank_download_fails_falls_back`.
  - `test_load_pages_applies_exif_rotation` — Pillow JPEG with EXIF orientation 6 of a 100×50 (w×h) image loads with shape `(100, 50)` (h, w).
  - `test_real_tesseract_reads_printed_code` (skip without tesseract): render "SV 4  02.23" and check `identify(default_ocr_text(img), ...)`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_reader.py tests/test_autolabel.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** `form_widgets` and `reader.py` per the rules above; `default_ocr_text` / `default_ocr_field` call `tesseract` (`-l fin+eng`, `--psm 6` / `--psm 7`, field confidence via `tsv` output) on a temp PNG and return `("", 0)` / `""` if tesseract is missing.
- [ ] **Step 4: Tune** thresholds only if the end-to-end test needs it; keep the pinned values otherwise. Run `.venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Real-form check** (not a committed test): fetch SV4 (`https://www.kela.fi/api/benefit-forms/SV4.pdf`), fill a few fields and two boxes with pypdf, render, warp, photograph-like blur (`cv2.GaussianBlur 3`), run `read_application` with real tesseract; confirm code `SV4`, the two ticks and the typed ID code. Write the outcome in the task ledger.
- [ ] **Step 6: Commit** `git commit -m "Read photos of Kela forms by lining them up with the blank form"`

---

### Task 4: Background read jobs

**Files:**
- Create: `kelahelper/jobs.py`
- Test: `tests/test_jobs.py`

**Interfaces:**
- Consumes: `ReadResult` (Task 3), `Field` (Task 2).
- Produces:
  ```python
  @dataclass
  class Job:
      id: str; profile_id: str; keep: bool
      form_hint: tuple[str, str] | None
      status: str               # "reading" | "done" | "failed"
      error: str; created: float
      files: list[Path]; result: ReadResult | None
  class ScanJobs:
      def __init__(self, root: Path, run: Callable[[list[Path], tuple[str, str] | None], ReadResult], background: bool = True): ...
      def start(self, profile_id: str, uploads: list[tuple[str, bytes]], keep: bool,
                form_hint: tuple[str, str] | None = None) -> str   # uuid4 hex; hint passed to run
      def get(self, job_id: str) -> Job | None      # None for unknown or malformed ids
      def set_profile(self, job_id: str, profile_id: str) -> None
      def discard(self, job_id: str) -> None        # deletes the job folder
      def cleanup(self, max_age: float = 86400) -> None
  ```
- Job folder `data/jobs/<id>/` (700): `in-<n><ext>` uploads (600), `job.json` (status, profile, keep, error, result as dict). Ext from the magic bytes (`.pdf`, `.png`, `.jpg`). A `run` exception → `status="failed"`, `error="Could not read the file."` (the exception text is not shown). `start` calls `cleanup()` first and discards that person's earlier jobs (one job at a time per person).

- [ ] **Step 1: Write the failing tests** — `test_job_runs_and_keeps_result` (background=False), `test_failed_run_is_reported_without_details`, `test_background_job_finishes` (background=True, poll `get` up to 2 s), `test_discard_removes_files`, `test_cleanup_drops_old_jobs`, `test_new_job_replaces_same_persons_old_job`, `test_get_rejects_bad_ids` (`"../x"` → None), `test_job_files_are_private`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_jobs.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** with a `threading.Thread(daemon=True)`; write `job.json` atomically via `write_private`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Read uploads in the background"`

---

### Task 5: Upload, waiting and review pages

**Files:**
- Modify: `kelahelper/app.py` (`create_app(..., reader=None)` param; scan routes; `MAX_CONTENT_LENGTH = 40 * 1024 * 1024`)
- Modify: `kelahelper/templates/scan.html`, `kelahelper/templates/form_preview.html` (link "Upload a filled copy of this form"); Create: `kelahelper/templates/scan_wait.html`, `kelahelper/templates/application.html` (shared by review and stored view)
- Modify: `tests/conftest.py` (`make_client(..., reader=None)` passes through)
- Test: `tests/test_scan_routes.py` (rewrite for the new flow; keep the validation tests)

**Interfaces:**
- Consumes: `ScanJobs` (Task 4), `ApplicationStore.add` (Task 2), `read_application` (Task 3), `person_picker` (Task 1).
- Produces routes:
  - `GET scan` — "Saving to: <label>" + `person_picker(..., next="scan")` behind a "Change" `<details>`; `<input type="file" name="file" multiple accept="application/pdf,image/png,image/jpeg">`; optional "Which form is this?" input `name="form"` with a `<datalist>` of every index entry (`"SV 4 – Matkakorvaus"` style values) and a `.seg` Suomi/English `lang` switch, empty by default (placeholder "Recognise it for me"), pre-filled from `scan?form=SV4&lang=fi`; checkbox `keep` (checked); button that on submit is disabled and shows "Reading your file…" with a spinner (small inline script + CSS in the template).
  - `POST scan` — 1–6 files, each with PDF/PNG/JPEG magic, else 400 with "Please choose PDF, PNG or JPG files (up to 6)."; `form` is optional: its leading code goes through `normalize_code` and must be in the index, else 400 "Unknown form. Pick one from the list or leave it empty."; starts a job for `active_id()` with `form_hint=(code, entry.language_for(lang))` or None; redirects to `scan/job/<id>`.
  - `GET scan/job/<id>` — reading → `scan_wait.html` (`<meta http-equiv="refresh" content="2">`, spinner, "Reading your file… this can take a minute."); failed → wait page with the error and a link back to `scan`; done → `application.html` in review mode; unknown → 404.
  - `POST scan/job/<id>/save` — form: `profile` (must exist), `form_code` (normalised; empty allowed only if no fields), `form_date` (ISO or empty), `v<i>` for text field i, `c<i>` = "on" for ticked check field i, `use_<attr>` + `<attr>` for profile updates. Saves with `ApplicationStore.add(..., originals=job.files if job.keep else None)`, applies profile opt-ins to the chosen person, discards the job, redirects to `../../../applications/<id>`.
  - `POST scan/job/<id>/discard` — discards, redirects to `../../../scan`.
- `application.html` context: `mode` ("review" | "stored"), `app` (code, version, language, date, fields), `entry` (FormEntry or None), `person` id, `profiles`, `notes`, `candidates` rows (review only), `action` URL. Fields grouped by page ("Page 1"…); text → `<input name="v{{ i }}">`, check → `<label class="check"><input type="checkbox" name="c{{ i }}">label</label>`; unsure or empty → `<span class="badge">check this</span>`; a toggle "Only show filled and unsure" (CSS-only, hides rows with class `empty`). Profile select `name="profile"` lists every person. Primary button "Save"; review mode has a quiet "Discard" form.

- [ ] **Step 1: Write the failing tests** (fake reader returning a fixed `ReadResult` with 2 text + 1 check field, `background=False` via the app factory when `app.config["TESTING"]`):
  - `test_scan_page_says_who_and_what_is_kept` — contains "Saving to", the person's label, "Keep the original file", and not "nothing is kept".
  - `test_upload_redirects_to_job_and_shows_review` — values, the tick checked, "check this" on the empty field, nothing in the store yet.
  - `test_waiting_page_refreshes_while_reading` — a reader that blocks on an `Event`; page has `http-equiv="refresh"` and "Reading your file".
  - `test_save_stores_edited_values_and_ticks` — change a value, untick, set date; `list_for("me")` has one application with those values; redirect to `applications/<id>`.
  - `test_save_goes_to_person_on_review_page_not_session` (Review Focus 5).
  - `test_save_applies_only_opted_in_profile_values`.
  - `test_discard_stores_nothing_and_removes_job`.
  - `test_keep_off_stores_no_original` and `test_keep_on_stores_original_private`.
  - `test_several_large_photos_accepted` — three 5 MB JPEG-magic uploads → 302 (Review Focus 4).
  - `test_seven_files_rejected`, `test_non_image_rejected` (keep existing wording test updated).
  - `test_chosen_form_is_passed_to_reader` (fake reader records the hint; `form="SV 4 – Matkakorvaus"`, `lang=fi` → `("SV4","fi")`), `test_unknown_chosen_form_rejected`, `test_scan_page_prefills_form_from_query`, and in `tests/test_forms_routes.py` `test_form_page_links_to_upload_filled_copy` (`scan?form=SV4&amp;lang=fi` with `{{ root }}`).
  - `test_unrecognised_form_review_asks_for_form` — reader result with `form_code=None` shows the note and an empty form-code input (Review Focus 3).
  - `test_unknown_job_404`.
- [ ] **Step 2: Run** `.venv/bin/pytest tests/test_scan_routes.py -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the routes and templates. The default reader is `lambda files: read_application(files, form_index, blank_for)` where `blank_for(code, lang)` calls `cached_blank(entry_for(code), lang)`. Remove `scan/apply` and the old found-list markup.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS (update `tests/test_ui.py` expectations for the scan page if they referenced the old markup).
- [ ] **Step 5: Commit** `git commit -m "Review and save scanned applications under a chosen person"`

---

### Task 6: Applications on the profile, view and edit later

**Files:**
- Modify: `kelahelper/app.py` (routes below; `profile()` passes `apps=store.list_for(active_id())`)
- Modify: `kelahelper/templates/profile.html` (Applications card)
- Test: `tests/test_applications_routes.py`

**Interfaces:**
- Consumes: `ApplicationStore` (Task 2), `application.html` (Task 5) in `mode="stored"`.
- Produces routes:
  - `GET applications/<int:id>` — 404 if missing; renders stored mode with `action="<id>"` relative to `applications/`.
  - `POST applications/<int:id>` — same form names as review (`profile`, `form_code`, `form_date`, `v<i>`, `c<i>`); `ApplicationStore.update`; redirects back to the page.
  - `POST applications/<int:id>/delete` — deletes, redirects to `../../profile`.
  - `GET applications/<int:id>/original/<name>` — `send_file` of `original_path`, 404 if None; `as_attachment=True`.
- Profile card "Applications": rows `<a class="row" href="applications/<id>"><span class="badge">SV 4</span> title · date</a>`, newest first; empty state "No saved applications yet. Read an older application to add one." linking to `scan`.

- [ ] **Step 1: Write the failing tests** — `test_profile_lists_only_this_persons_applications`, `test_application_page_shows_all_fields_and_ticks`, `test_edit_fills_missing_value_and_ticks_box`, `test_delete_application`, `test_download_original`, `test_original_rejects_traversal` (`applications/1/original/..%2Fapplications.db` → 404), `test_missing_application_404`, and in `tests/test_ui.py` `test_application_page_links_climb_to_root` (nav link `../profile` on `applications/1`).
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Open, edit and delete saved applications"`

---

### Task 7: Pre-fill new forms from the latest saved application

**Files:**
- Modify: `kelahelper/pdffill.py` (`fill_form(..., extra: dict[str, str] | None = None)`)
- Modify: `kelahelper/app.py` (`form_preview`, `form_fill`)
- Modify: `kelahelper/templates/form_preview.html`
- Test: `tests/test_pdffill.py`, `tests/test_forms_routes.py`

**Interfaces:**
- Consumes: `ApplicationStore.latest_for` (Task 2), `form_widgets` (Task 3).
- Produces: `fill_form(blank, mapping, profile, out, extra=None) -> list[str]` — `extra` maps PDF field name → value; for check widgets the value is the widget's `on_value` (e.g. `"/1"`); profile-mapped fields win; names not in the blank are ignored.
- Preview: when `latest_for(active_id(), entry.code)` exists, a `.note` "Also using your <code> of <date> (<n> answers, <m> ticks)" with `<input type="checkbox" name="use_previous" checked form="fill">`; `form_fill` uses it only when `use_previous == "on"`. Extra = stored text fields with values and ticked checks, matched by field name against the current blank's `form_widgets` (check value → that widget's `on_value`).

- [ ] **Step 1: Write the failing tests** — `test_fill_form_sets_extra_text_and_ticks_checkbox` (read back `/V` and `/AS`), `test_profile_value_wins_over_extra`, `test_preview_mentions_previous_application`, `test_fill_uses_previous_answers_when_ticked`, `test_fill_ignores_previous_when_unticked`, `test_previous_of_other_person_not_used`.
- [ ] **Step 2: Run** — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS.
- [ ] **Step 5: Commit** `git commit -m "Pre-fill new forms from the last saved application"`

---

### Task 8: Add-on packaging and final check

**Files:**
- Modify: `addon/config.yaml` (`version: "0.2.0"`)
- Modify: `tests/test_packaging.py` / `tests/test_addon_config.py` (dependency present; version)
- Regenerate: `dist/kela_helper/`

**Interfaces:**
- Consumes: `pyproject.toml` deps from Task 3.

- [ ] **Step 1: Write the failing test** — `test_package_depends_on_opencv_headless` (pyproject dependencies include `opencv-python-headless` and not `opencv-python`), `test_addon_version_bumped` (`0.2.0`).
- [ ] **Step 2: Run** — Expected: FAIL on the version.
- [ ] **Step 3: Bump** the version; run `addon/build.sh dist/kela_helper`.
- [ ] **Step 4: Run** `.venv/bin/pytest -q` — Expected: PASS. Then the app in a browser: start `KELA_DATA_DIR=$(mktemp -d) .venv/bin/python -m kelahelper`, and with Playwright `devices['iPhone 13']` go through home picker → upload a synthetic SV4 photo → wait page → review → save → profile list → open → edit; screenshot each step at deviceScaleFactor 1 and check them.
- [ ] **Step 5: Commit** `git commit -m "Add-on 0.2.0 with stored applications"` and push.
