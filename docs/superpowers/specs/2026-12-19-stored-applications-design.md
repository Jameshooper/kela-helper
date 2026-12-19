# Stored applications: read old Kela forms, keep them per person, reuse them

## Intent

The user has older Kela applications, mostly as phone photos or scans of paper forms. Today
"Read an older application" picks out five personal details and throws the file away. The user
wants those old applications to become reusable data:

- know which form it was, when it was filled in, what every field said and which boxes were ticked;
- keep that under the right person;
- look at it, fix it and fill gaps, both before saving and later;
- use it to pre-fill the next form of the same kind (and shared details on other forms).

The app runs as a Home Assistant add-on, used mostly in the HA iPhone app, through HA ingress.

## Goals

1. Home page: choose the active person (same picker as Profile).
2. Upload: show clearly which person it will be saved to, with a way to change it first.
3. Upload: show that it is working while a file is read (reading can take a minute or more on a Pi).
4. Read everything: form code and version, the form's date, every text field and every tick box,
   each with the form's own label.
5. Store each application in a database under its person, with every value.
6. Review page after reading: everything is shown, editable, and nothing is saved until the user saves.
7. A stored application can be opened from the person's profile, showing everything; it can be edited
   (change values, fill missing ones, tick or untick boxes) and deleted.
8. When filling a new form, values from the latest stored application of the same form pre-fill it,
   on top of the profile details.

## Non-goals

- Sending anything to an outside service to read the photo (Claude/OCR clouds). Possible later as an
  opt-in "Ask Claude to read this" button; not in this work.
- Reading forms that are not in the forms index (142 forms). Those fall back to plain text reading.
- Perfect handwriting recognition. Tesseract is weak at handwriting; the review page is the answer.
- Exposing stored applications over MCP. Can follow later.

## Anti-goals

- Saving anything the user did not see on the review page.
- Saving into the wrong person's records without it being obvious who it is going to.
- Personal data leaving the Home Assistant machine.
- Quietly overwriting profile details from a scan: profile updates stay opt-in per value, as today.

## Constraints

- Flask app, Jinja templates, relative links only (HA ingress); `root` context processor for depth.
- Data dir is `/data` in the add-on; personal files are written owner-only (`fsutil.write_private`).
- Add-on image is python:3.12-slim with tesseract (fin, eng) and poppler; runs on amd64 and aarch64.
- gunicorn: 1 worker, 4 threads, default 30 s request timeout. Reading must not run inside a request.
- Blank forms come from `https://www.kela.fi/api/benefit-forms/<CODE>[e].pdf` and are cached
  (`cached_blank`). kela.fi serves only the current version of each form.
- Kela forms print their code and version at the top of page 1 (e.g. "SV 4  02.23"), and have
  real AcroForm widgets: SV4 has 170 text fields and 21 tick boxes over 3 pages.

## Approaches

**A. Line the photo up with the blank form (chosen).** OCR the photo to find the form code; fetch
that blank form; render each blank page to an image; align each photo page to its blank page
(feature matching + homography, as a document scanner does); then for every widget on the blank
form, read its rectangle in the aligned photo: OCR the crop for text fields, measure ink inside the
box for tick boxes. Each value is tied to the form's own field and label. Reliable for ticks and
typed text, weak on handwriting (fixed in review); stays local; needs OpenCV in the image; only for
indexed forms.

**B. Plain text reading, extended (rejected).** OCR the whole page and look for "label: value"
patterns, the code and dates. Small, but it cannot see tick boxes and mis-pairs values with labels,
so it cannot meet "extract everything". It stays as the fallback when A cannot align.

**C. Claude vision (rejected for now).** Best with handwriting and ticks, but ID codes and bank
details would leave the machine, it needs an API key and costs per scan. Possible later, opt-in, on
top of A.

The user picked A.

## Design

### What the user sees

**Home.** A "Person" select at the top of the page (same control and `profiles/select` endpoint as
Profile; it returns to the page it came from). The tiles stay as they are.

**Upload ("Read an older application").**
- A line "Saving to: **Anna Virtanen**" with "Change" (the person select inline).
- "Which form is this?" (optional, added at the user's request after approval): a search box
  over the forms index (code or name, e.g. "SV 4" or "Matkakorvaus") with a Suomi/English switch;
  left empty it reads "Recognise it for me". A chosen form is used as-is; if the code printed on the
  photo is a different form, the review page notes "The photo looks like SV 5, you chose SV 4".
  Each form's page gets a link "Upload a filled copy of this form" that opens the upload page with
  that form and language already chosen.
- File input accepting PDF, JPG and PNG, multiple files allowed (one photo per page, in order).
- Option "Keep the original file" (default on).
- Wording replaces "nothing is kept" with what is kept: the values you save, and the original file
  if that option is on, stored only on this Home Assistant.
- On submit the button becomes a spinner "Reading your file…" and the page goes to a waiting page
  that refreshes itself until reading is done, then moves on to the review page. If reading fails,
  the waiting page shows the error and a way back.

**Review page (before saving).** Heading: the form code badge and title.
- Form: code (editable select/text), version found, date (editable), person it saves to.
- Fields, grouped by page in form order; each row shows the form's label and the value in an input.
  Tick boxes show as checkboxes with their label. Values the reader was unsure of, and empty fields,
  are marked "check this". A filter "Only show filled and unsure" keeps the page short on a phone.
- "Also update profile": the existing per-value opt-in for ID, phone, email, IBAN, address.
- Buttons: Save (primary), Discard.
- If the form could not be identified or aligned: a note saying so, the form code field empty to
  choose, and the plain-text values found (approach B) listed as fields without positions.

**Profile → Applications.** Under the profile groups, a list "Applications": one row per stored
application, newest first, e.g. `SV 4` badge · "Matkakorvaus" · 3 Mar 2026. Tapping opens the
application page: the same view as review, editable, with Save, Delete, and "Download original"
when the file was kept.

**Filling a new form.** On the form preview page, if the person has a stored application of the
same form, a line "Also using your SV 4 of 3 Mar 2026 (12 answers, 4 ticks)" with a checkbox to
turn it off. Filled values from it go into the same fields of the new blank form, ticks included.
Profile values win for the profile's own fields.

### Rules

- Nothing is written to the database before Save. A read that is discarded or abandoned leaves
  only a temporary job that is deleted on Discard and cleaned up after 24 hours.
- The person an application belongs to is fixed at upload and shown on every page; changing the
  person on the review page moves it.
- The form date is the date written on the form (its "Päiväys"/signature date field when found);
  otherwise empty and marked "check this". The upload time is stored separately.
- Pre-fill matches by form code and field name. A stored application of an older version of the
  form is still used, field by field, only where the field name exists in the current blank form.
- Deleting a person deletes their applications and kept files.

### How it is built (calls made in this design)

- **Reading pipeline** (`kelahelper/reader.py`, new; `scan.py` stays for profile candidates):
  1. Pages: PDFs render with `pdftoppm` at 200 dpi; images load as-is (EXIF rotation applied).
  2. Identify (skipped when the user chose the form; then only the version is read and a
     differing printed code is noted): OCR the top part of page 1 and match `<letters> <digits>` codes against the forms
     index (also try the existing code regex); read the version (`MM.YY`) next to it.
  3. Blank: `cached_blank(entry, lang)`; language guessed from OCR (Finnish if unsure).
  4. Align each photo page to the blank page image with OpenCV (ORB features, RANSAC homography,
     warp). Pages are matched by order; a page that will not align is reported, not guessed.
  5. Widgets: from the blank PDF, every text field and tick box with its page, rectangle and
     label (`autolabel` already finds the printed label for text widgets; extend it to tick boxes,
     whose label is the text to their right).
  6. Values: text fields → tesseract on the padded crop (`--psm 7`, fin+eng), with its confidence;
     tick boxes → share of dark pixels inside the box (minus the blank's own ink) above a threshold;
     near the threshold counts as unsure.
  7. Profile candidates: the existing validators (ID checksum, IBAN mod-97, email, phone) run over
     the values to propose profile updates.
  Output: a plain result object (form code, version, language, date, list of fields with name,
  label, kind, page, value, unsure flag), easy to fake in tests.
- **Background job:** upload saves the files to a private temp job folder and starts a thread;
  the waiting page polls `scan/job/<id>`; the result is kept as JSON in the job folder until Save
  or Discard. One job at a time per person.
- **Storage** (`kelahelper/applications.py`, new, sqlite in the data dir):
  `applications(id, profile_id, form_code, form_version, language, form_date, created_at,
  original_file)` and `application_fields(application_id, name, label, kind, page, value, unsure)`.
  Kept originals live in `data/originals/`, owner-only.
- **Dependency:** `opencv-python-headless` (wheels for amd64 and aarch64) added to the package and
  the add-on image; `numpy` comes with it.
- Tests fake OCR and alignment at the reader boundary, as `scan.py` tests fake OCR today; one
  test builds a synthetic "photo" by rendering a filled blank PDF and rotating/scaling it, to check
  alignment and tick detection end to end where OpenCV and tesseract are present.

## Left to the builder

- Exact thresholds (tick ink share, OCR confidence for "unsure"), tuned on the synthetic photos.
- Template details and layout of the review page within the existing design system.
- How the waiting page refreshes (meta refresh or a small script).
- Job folder layout and cleanup timing.
