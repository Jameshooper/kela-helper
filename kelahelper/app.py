"""Flask app: thin routes over the logic modules. All links are relative so HA ingress works."""
from __future__ import annotations

import math
import os
import time
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from pypdf.errors import PyPdfError
from flask import Flask, abort, g, has_app_context, redirect, render_template, request, send_file, send_from_directory, session
from io import BytesIO

from kelahelper.auth import clear_failures, locked_out, pin_is_set, record_failure, session_secret, set_pin, verify_pin
from kelahelper.keys import create_keys, keys_exist, mark_recovery_shown, new_recovery, recovery_pending, unwrap_pin, unwrap_recovery, unwrap_token, wrap_pin, wrap_token
from kelahelper.migrate import encrypt_existing, sealed_data_exists
from kelahelper.vault import Locked, Sealer, Vault, ram_tmpdir
from kelahelper.checklist import build_checklist
from kelahelper.download import fetch_blank
from kelahelper.fsutil import write_private
from kelahelper.applications import ApplicationStore, Field
from kelahelper.autolabel import fold, form_widgets, guess_fields
from kelahelper.formindex import FormEntry, FormIndex, normalize_code
from kelahelper.forms.sv4 import SV4_LABELS, SV4_MAPPING, SV4_URL
from kelahelper.pdffill import fill_form
from kelahelper.playbooks import is_stale, load_playbook
from kelahelper.profile import Profile
from kelahelper.profiles import ProfileStore
from kelahelper.jobs import ScanJobs, ext_for
from kelahelper.reader import display_code, read_application
from kelahelper.scan import EMAIL_RE, PHONE_RE, valid_iban, valid_pid
import json
import re
import tempfile
from kelahelper import mcpserver
from kelahelper.tracker import Tracker, claim_deadline
from kelahelper.travel import TripAnswers, decide_travel

NOT_CARRIED = ("paivays", "paivamaara", "paikka ja aika", "allekirjoitus", "date", "signature", "pvm")
DEFAULT_PLAYBOOKS = Path(__file__).resolve().parent.parent / "playbooks"
FORM_MAX_AGE = 24 * 3600  # re-download the blank form daily so field changes are noticed
TOKEN_MSG = "Kela helper's data is locked for Claude. Make a new token on the Connect page."
FILLED_MAX_AGE = 24 * 3600  # filled forms hold personal data: delete after a day


def create_app(
    data_dir: Path,
    fetch: Callable = fetch_blank,
    today: Callable[[], date] = date.today,
    now: Callable[[], datetime] = datetime.now,
    playbooks_dir: Path = DEFAULT_PLAYBOOKS,
    reader: Callable | None = None,
    background_reads: bool = True,
    clock: Callable[[], float] = time.monotonic,
) -> Flask:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    filled_dir = data_dir / "filled"
    forms_dir = data_dir / "forms"
    vault = Vault(clock=clock)

    def current_sealer() -> Sealer:
        sealer = g.get("sealer") if has_app_context() else None
        if sealer is None:
            if has_app_context() and request and request.endpoint == "mcp_endpoint":
                raise Locked(TOKEN_MSG)
            raise Locked("Kela helper is locked.")
        return sealer

    profiles = ProfileStore(data_dir, current_sealer)
    store = ApplicationStore(data_dir / "applications.db", data_dir / "originals", current_sealer)

    def active_id() -> str:
        pid = session.get("profile")
        return pid if profiles.has(pid) else profiles.default_id()

    tracker = Tracker(data_dir / "tracker.db", current_sealer)
    playbook = load_playbook(Path(playbooks_dir) / "travel_taxi.yaml")

    app = Flask(__name__)
    app.secret_key = session_secret(data_dir)
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["MAX_CONTENT_LENGTH"] = 40 * 1024 * 1024
    open_endpoints = {"unlock", "setup_pin", "forgot_pin", "manifest", "static", "mcp_endpoint"}
    LOCKED_MSG = "Wrong PIN, or locked for 15 minutes after 5 wrong tries."
    MIGRATE_MSG = "Could not finish encrypting your saved data. Nothing was lost; please try again."
    NO_KEYS_MSG = ("Your saved data is encrypted, but its key file (keys.json) is missing, so it cannot be opened. "
                   "Restore keys.json from a backup.")

    def rel(target: str) -> str:
        """Relative redirect target, so it works under the HA ingress path prefix."""
        return "../" * (request.path.count("/") - 1) + target

    app.jinja_env.globals["display_code"] = display_code

    @app.template_filter("nicedate")
    def nicedate(iso: str) -> str:
        try:
            d = date.fromisoformat(iso)
        except (TypeError, ValueError):
            return ""
        return f"{d.day} {d.strftime('%b')} {d.year}"

    @app.context_processor
    def link_root():
        """root: relative way back to the app root, so template links work at any depth and under the HA ingress prefix."""
        return {"root": "../" * (request.path.count("/") - 1)}

    @app.before_request
    def gate():
        if request.endpoint in open_endpoints:
            return None
        if not pin_is_set(data_dir):
            return redirect(rel("setup-pin"))
        sealer = vault.sealer(session.get("epoch"))
        if sealer is None:  # never unlocked, idle-locked, or the add-on restarted
            session.clear()
            return redirect(rel("unlock"))
        g.sealer = sealer
        return None

    def open_vault(key: bytes) -> None:
        session["epoch"] = vault.open(key)
        g.sealer = vault.current()

    def recovery_page(code: str):
        return render_template("recovery_code.html", code=code)

    @app.route("/setup-pin", methods=["GET", "POST"])
    def setup_pin():
        if pin_is_set(data_dir):
            abort(403)
        if keys_exist(data_dir):  # pin.json lost, data kept: a new PIN needs the recovery code
            return redirect("forgot-pin")
        if request.method == "POST":
            pin, pin2 = request.form.get("pin", ""), request.form.get("pin2", "")
            if pin != pin2:
                return render_template("setup_pin.html", error="The PINs do not match."), 400
            if sealed_data_exists(data_dir):  # keys.json lost but data kept: never start a new key over it
                return render_template("unlock.html", error=NO_KEYS_MSG), 500
            try:
                set_pin(data_dir, pin)
            except ValueError as exc:
                return render_template("setup_pin.html", error=str(exc)), 400
            key, code = create_keys(data_dir, pin)
            open_vault(key)
            mark_recovery_shown(data_dir)
            return recovery_page(code)
        return render_template("setup_pin.html", error=None)

    @app.route("/unlock", methods=["GET", "POST"])
    def unlock():
        if request.method == "POST":
            pin = request.form.get("pin", "")
            if not verify_pin(data_dir, pin, now()):
                return render_template("unlock.html", error=LOCKED_MSG), 401
            if not keys_exist(data_dir):
                if sealed_data_exists(data_dir):
                    return render_template("unlock.html", error=NO_KEYS_MSG), 500
                create_keys(data_dir, pin)  # first unlock after the update; its code is shown below
            key = unwrap_pin(data_dir, pin)
            if key is None:  # pin.json and keys.json disagree (e.g. one restored from an old backup)
                return render_template("unlock.html", error=LOCKED_MSG), 401
            try:  # seal what 0.2 left in plaintext (or finish a run that was cut short) before unlocking
                encrypt_existing(data_dir, Sealer(key))
            except Exception:  # noqa: BLE001 - stay locked rather than open a half-converted store
                return render_template("unlock.html", error=MIGRATE_MSG), 500
            open_vault(key)
            if recovery_pending(data_dir):  # never shown yet (new key, or the first unlock was cut short)
                code = new_recovery(data_dir, key)
                mark_recovery_shown(data_dir)
                return recovery_page(code)
            return redirect("./")
        return render_template("unlock.html", error=None)

    @app.route("/forgot-pin", methods=["GET", "POST"])
    def forgot_pin():
        if request.method == "GET":
            return render_template("forgot_pin.html", error=None)
        if locked_out(data_dir, now()):
            return render_template("forgot_pin.html", error=LOCKED_MSG), 401
        key = unwrap_recovery(data_dir, request.form.get("code", ""))
        if key is None:
            record_failure(data_dir, now())
            return render_template("forgot_pin.html", error=LOCKED_MSG.replace("PIN", "recovery code")), 401
        pin, pin2 = request.form.get("pin", ""), request.form.get("pin2", "")
        if pin != pin2:
            return render_template("forgot_pin.html", error="The PINs do not match."), 400
        try:
            set_pin(data_dir, pin)
        except ValueError as exc:
            return render_template("forgot_pin.html", error=str(exc)), 400
        wrap_pin(data_dir, key, pin)
        clear_failures(data_dir)
        vault.lock()  # a PIN reset signs out every other device
        open_vault(key)
        return redirect("./")

    @app.post("/recovery-code")
    def recovery_code():
        return recovery_page(new_recovery(data_dir, vault.key()))

    @app.get("/manifest.webmanifest")
    def manifest():
        return send_from_directory(Path(app.static_folder), "manifest.webmanifest", mimetype="application/manifest+json")

    @app.get("/")
    def home():
        return render_template("home.html", due=tracker.due_soon(today()), profiles=profiles.list(), active=active_id())

    @app.route("/profile", methods=["GET", "POST"])
    def profile():
        if request.method == "POST":
            fields = Profile.__dataclass_fields__
            profiles.save(active_id(), Profile(**{k: request.form.get(k, "").strip() for k in fields}))
            return redirect("profile")
        return render_template("profile.html", p=profiles.load(active_id()), profiles=profiles.list(), active=active_id(),
                               apps=store.list_for(active_id()), titles={f.code: f.title() for f in form_index.forms})

    @app.post("/profiles/select")
    def profiles_select():
        pid = request.form.get("id", "")
        if profiles.has(pid):
            session["profile"] = pid
        nxt = request.form.get("next", "profile")
        return redirect(rel(nxt if nxt in ("", "profile", "scan") else "profile"))

    @app.post("/profiles/new")
    def profiles_new():
        try:
            session["profile"] = profiles.create(request.form.get("label", ""))
        except ValueError:
            pass
        return redirect("../profile")

    @app.post("/profiles/<pid>/delete")
    def profiles_delete(pid: str):
        try:
            profiles.delete(pid)
            store.delete_for_profile(pid)
            jobs.discard_for_profile(pid)
        except (KeyError, ValueError):
            pass
        return redirect("../../profile")

    def fill_sealed(blank: Path, mapping: dict, prof: Profile, name: str, extra=None) -> list[str]:
        """Fill in a RAM temp folder, then keep only the sealed copy in filled/."""
        filled_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(filled_dir, 0o700)
        with ram_tmpdir() as tmp:
            out = Path(tmp) / "out.pdf"
            unfilled = fill_form(blank, mapping, prof, out, extra=extra)
            write_private(filled_dir / name, current_sealer().seal(out.read_bytes()))
        return unfilled

    def get_blank() -> Path:
        """Cached blank SV 4, refreshed daily; a stale copy is used only if the refresh fails."""
        blank = forms_dir / "SV4e.pdf"
        if not blank.exists() or time.time() - blank.stat().st_mtime > FORM_MAX_AGE:
            try:
                fetch(SV4_URL, blank)
            except (ValueError, OSError):
                if not blank.exists():
                    raise
        return blank

    def prepare_sv4() -> tuple[str, list[str]]:
        filled_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(filled_dir, 0o700)
        cutoff = time.time() - FILLED_MAX_AGE
        for old in filled_dir.glob("SV4-*.pdf"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)
        name = f"SV4-{uuid.uuid4().hex[:8]}.pdf"
        for attempt in (1, 2):
            blank = get_blank()
            try:
                return name, fill_sealed(blank, SV4_MAPPING, profiles.load(active_id()), name)
            except PyPdfError:
                blank.unlink(missing_ok=True)  # corrupt cache: download again once
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    @app.route("/travel", methods=["GET", "POST"])
    def travel():
        if request.method == "GET":
            return render_template("travel.html", error=None)
        f = request.form
        try:
            km = float(f.get("one_way_km", "") or 0)
        except ValueError:
            km = float("nan")
        mode = f.get("mode", "own_car")
        if not math.isfinite(km) or (mode == "own_car" and km <= 0):
            return render_template("travel.html", error="Please enter the one-way distance in km (more than 0)."), 400
        answers = TripAnswers(
            mode=mode,
            provider=f.get("provider", "public"),
            one_way_km=km,
            treatment_kela_reimbursable=f.get("treatment_kela_reimbursable") == "on",
            provider_orders_single_trip=f.get("provider_orders_single_trip") == "on",
            after_the_fact=f.get("after_the_fact") == "on",
        )
        advice = decide_travel(answers)

        unfilled: list[str] = []
        forms: list[str] = []
        download_name = None
        warning = None
        if advice.route in ("claim_omakela", "claim_form_sv4"):
            try:
                download_name, unfilled = prepare_sv4()
                forms = ["SV 4"]
            except (ValueError, OSError, PyPdfError) as exc:
                warning = f"Could not download or fill the SV 4 form ({exc}). Use the online claim in OmaKela instead."

        return render_template(
            "result.html",
            advice=advice,
            steps=build_checklist(advice, unfilled, forms, SV4_LABELS),
            download_name=download_name,
            warning=warning,
            playbook=playbook,
            stale=is_stale(playbook, today()),
        )

    form_index = FormIndex.load()

    def entry_for(code: str) -> FormEntry:
        c = normalize_code(code)
        if not c:
            abort(404)
        return form_index.get(c) or FormEntry(c, c, None, True, 0)  # unknown code: try it on Kela

    def cached_blank(entry: FormEntry, lang: str) -> Path:
        """Blank form cached per code and language, refreshed daily; stale copy only if refresh fails."""
        forms_dir.mkdir(parents=True, exist_ok=True)
        blank = forms_dir / f"{entry.code}{'e' if lang == 'en' else ''}.pdf"
        if not blank.exists() or time.time() - blank.stat().st_mtime > FORM_MAX_AGE:
            try:
                fetch(entry.url(lang), blank)
            except (ValueError, OSError):
                if not blank.exists():
                    raise
        return blank

    def lang_arg(raw: str | None) -> str:
        return "en" if raw == "en" else "fi"

    @app.get("/forms")
    def forms_search():
        lang = lang_arg(request.args.get("lang"))
        q = request.args.get("q", "").strip()
        results = form_index.search(q, lang) if q else []
        return render_template("forms.html", q=q, lang=lang, results=results, code=normalize_code(q) if q else None, count=len(form_index.forms))

    def form_context(code: str, lang: str):
        entry = entry_for(code)
        lang = entry.language_for(lang)
        blank = cached_blank(entry, lang)
        return entry, lang, blank, guess_fields(blank)

    @app.get("/forms/<code>")
    def form_preview(code: str):
        lang = lang_arg(request.args.get("lang"))
        entry = entry_for(code)
        try:
            entry, lang, blank, guesses = form_context(code, lang)
        except (ValueError, OSError, PyPdfError) as exc:
            return render_template("form_preview.html", entry=entry, lang=lang, error=f"Could not download or read the form ({exc}).", rows=[]), 502
        prof = profiles.load(active_id())
        rows = [
            {"label": g.label or g.field, "attr": g.attr, "has_value": bool(g.attr and getattr(prof, g.attr, ""))}
            for g in guesses if g.attr
        ]
        other = len(guesses) - len(rows)
        prev = store.latest_for(active_id(), entry.code)
        previous = None
        if prev:
            previous = {"code": display_code(prev.form_code), "date": prev.form_date,
                        "answers": sum(1 for f in prev.fields if f.kind == "text" and f.value),
                        "ticks": sum(1 for f in prev.fields if f.kind == "check" and f.value)}
        return render_template("form_preview.html", entry=entry, lang=lang, error=None, rows=rows, other=other,
                               previous=previous)

    def previous_answers(code: str, blank: Path) -> dict[str, str]:
        """Answers from this person's latest saved copy of the form, by field name of the current blank."""
        prev = store.latest_for(active_id(), code)
        if not prev:
            return {}
        names = {w.name for w in form_widgets(blank)}
        out: dict[str, str] = {}
        for f in prev.fields:
            # a guess, or a date or signature belonging to that one application, is not carried over
            if not f.value or f.unsure or any(k in fold(f.label) for k in NOT_CARRIED):
                continue
            if f.kind == "check":
                name, _, on = f.name.rpartition("|")
                if name in names and on:
                    out[name] = on
            elif f.name in names:
                out[f.name] = f.value
        return out

    @app.post("/forms/<code>/fill")
    def form_fill(code: str):
        lang = lang_arg(request.form.get("lang"))
        try:
            entry, lang, blank, guesses = form_context(code, lang)
            filled_dir.mkdir(parents=True, exist_ok=True)
            os.chmod(filled_dir, 0o700)
            name = f"{entry.code}-{uuid.uuid4().hex[:8]}.pdf"
            mapping = {g.field: g.attr for g in guesses if g.attr}
            extra = previous_answers(entry.code, blank) if request.form.get("use_previous") == "on" else None
            fill_sealed(blank, mapping, profiles.load(active_id()), name, extra=extra)
        except (ValueError, OSError, PyPdfError) as exc:
            return render_template("form_preview.html", entry=entry_for(code), lang=lang, error=f"Could not fill the form ({exc}).", rows=[]), 502
        return redirect(f"../../download/{name}")

    SCAN_ATTRS = ("personal_id", "phone", "email", "iban", "address")
    SCAN_LABELS = {"personal_id": "Personal identity code", "phone": "Phone", "email": "E-mail",
                   "iban": "Bank account (IBAN)", "address": "Address"}
    SCAN_VALID = {
        "personal_id": valid_pid,
        "iban": valid_iban,
        "email": lambda v: bool(EMAIL_RE.fullmatch(v)),
        "phone": lambda v: bool(PHONE_RE.fullmatch(v)),
        "address": lambda v: 0 < len(v) <= 120,
    }

    def blank_for(code: str, lang: str) -> Path:
        return cached_blank(entry_for(code), lang)

    jobs = ScanJobs(data_dir / "jobs",
                    reader or (lambda files, hint: read_application(files, form_index, blank_for, form_hint=hint)),
                    current_sealer, background=background_reads)
    MAX_FILES = 6

    def form_label(entry: FormEntry, lang: str = "fi") -> str:
        return f"{display_code(entry.code)} – {entry.title(lang)}"

    def scan_page(error=None, form="", lang="fi", status=200):
        label = dict(profiles.list()).get(active_id(), "")
        options = [form_label(e) for e in form_index.forms]
        return render_template("scan.html", error=error, who=label, profiles=profiles.list(), active=active_id(),
                               form=form, lang=lang, options=options), status

    @app.route("/scan", methods=["GET", "POST"])
    def scan():
        if request.method == "GET":
            jobs.cleanup()
            entry = form_index.get(request.args.get("form", ""))
            lang = lang_arg(request.args.get("lang"))
            return scan_page(form=form_label(entry) if entry else "", lang=lang)
        lang = lang_arg(request.form.get("lang"))
        form = request.form.get("form", "").strip()
        uploads = [(f.filename or "", f.read()) for f in request.files.getlist("file") if f and f.filename]
        if not uploads or len(uploads) > MAX_FILES or any(ext_for(data) is None for _, data in uploads):
            return scan_page("Please choose PDF, PNG or JPG files (up to 6).", form, lang, 400)
        hint = None
        if form:
            entry = form_index.get(re.split(r"\s+[–-]\s+", form, maxsplit=1)[0])
            if not entry:
                return scan_page("Unknown form. Pick one from the list or leave it empty.", form, lang, 400)
            hint = (entry.code, entry.language_for(lang))
        job_id = jobs.start(active_id(), uploads, keep=request.form.get("keep") == "on", form_hint=hint)
        return redirect(f"scan/job/{job_id}")

    def application_page(mode, app_data, person, notes, candidates, action, status=200):
        entry = form_index.get(app_data["form_code"] or "")
        groups: dict[int, list] = {}
        for i, f in enumerate(app_data["fields"]):
            groups.setdefault(f.page, []).append((i, f))
        return render_template("application.html", mode=mode, a=app_data, entry=entry, person=person,
                               profiles=profiles.list(), notes=notes, candidates=candidates, action=action,
                               groups=sorted(groups.items()), display_code=display_code), status

    @app.get("/scan/job/<job_id>")
    def scan_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            abort(404)
        if job.status != "done":
            return render_template("scan_wait.html", job=job)
        r = job.result
        person = job.profile_id if profiles.has(job.profile_id) else active_id()
        cands = [(a, SCAN_LABELS[a], r.candidates[a]) for a in SCAN_ATTRS if a in r.candidates]
        data = {"form_code": r.form_code or "", "form_version": r.form_version, "language": r.language,
                "form_date": r.form_date, "date_unsure": r.date_unsure, "fields": r.fields, "originals": [], "id": None}
        return application_page("review", data, person, r.notes, cands, f"{job_id}/save")

    def posted_values(fields) -> list[str]:
        out = []
        for i, f in enumerate(fields):
            if f.kind == "check":
                out.append("on" if request.form.get(f"c{i}") == "on" else "")
            else:
                out.append(request.form.get(f"v{i}", "").strip()[:500])
        return out

    def posted_head():
        person = request.form.get("profile", "")
        if not profiles.has(person):
            abort(400)
        code = normalize_code(request.form.get("form_code", "")) or ""
        raw_date = request.form.get("form_date", "").strip()
        try:
            form_date = date.fromisoformat(raw_date).isoformat() if raw_date else ""
        except ValueError:
            form_date = ""
        return person, code, form_date

    @app.post("/scan/job/<job_id>/save")
    def scan_save(job_id: str):
        job = jobs.get(job_id)
        if not job or job.status != "done":
            abort(404)
        person, code, form_date = posted_head()
        r = job.result
        values = posted_values(r.fields)
        fields = [Field(f.name, f.label, f.kind, f.page, v, f.unsure and v == f.value) for f, v in zip(r.fields, values)]
        app_id = store.add(person, code, r.form_version, r.language, form_date, fields, now().isoformat(timespec="seconds"),
                           originals=job.files if job.keep else None)
        prof = profiles.load(person)
        changed = False
        for attr in SCAN_ATTRS:
            value = request.form.get(attr, "").strip()
            if request.form.get(f"use_{attr}") == "on" and value and SCAN_VALID[attr](value):
                setattr(prof, attr, value)
                changed = True
        if changed:
            profiles.save(person, prof)
        jobs.discard(job_id)
        return redirect(f"../../../applications/{app_id}")

    @app.post("/scan/job/<job_id>/discard")
    def scan_discard(job_id: str):
        jobs.discard(job_id)
        return redirect("../../../scan")

    def stored_data(a) -> dict:
        return {"id": a.id, "form_code": a.form_code, "form_version": a.form_version, "language": a.language,
                "form_date": a.form_date, "fields": a.fields, "originals": a.originals}

    @app.route("/applications/<int:app_id>", methods=["GET", "POST"])
    def application(app_id: int):
        a = store.get(app_id)
        if not a:
            abort(404)
        if request.method == "POST":
            person, code, form_date = posted_head()
            store.update(app_id, profile_id=person, form_code=code, form_date=form_date, values=posted_values(a.fields))
            return redirect(f"{app_id}")
        return application_page("stored", stored_data(a), a.profile_id, [], [], f"{app_id}")

    @app.post("/applications/<int:app_id>/delete")
    def application_delete(app_id: int):
        store.delete(app_id)
        return redirect("../../profile")

    @app.get("/applications/<int:app_id>/original/<name>")
    def application_original(app_id: int, name: str):
        data = store.original_bytes(app_id, name)
        if data is None:
            abort(404)
        return send_file(BytesIO(data), as_attachment=True, download_name=name)

    def prepare_for(code: str, lang: str, pid: str):
        """Download (cached), match and fill a form for one profile; returns name, filled and missing labels."""
        entry = entry_for(code)
        lang = entry.language_for(lang)
        if not profiles.has(pid):
            raise KeyError(f"unknown profile {pid}")
        blank = cached_blank(entry, lang)
        guesses = guess_fields(blank)
        prof = profiles.load(pid)
        filled_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(filled_dir, 0o700)
        name = f"{entry.code}-{uuid.uuid4().hex[:8]}.pdf"
        fill_sealed(blank, {g.field: g.attr for g in guesses if g.attr}, prof, name)
        used = [g for g in guesses if g.attr]
        return {
            "form": entry.code, "language": lang,
            "filled": [g.label or g.field for g in used if getattr(prof, g.attr, "")],
            "needs_input": [g.label or g.field for g in used if not getattr(prof, g.attr, "")],
            "other_fields_left_blank": len(guesses) - len(used),
            "download": f"download/{name}",
            "note": "Fields are matched by their printed label and can be wrong. The person must check the PDF before using it.",
        }

    def t_find_forms(a):
        lang = lang_arg(a.get("language"))
        return [{"code": f.code, "title": f.title(lang), "language": f.language_for(lang)}
                for f in form_index.search(str(a.get("query", "")), lang)]

    def t_advise(a):
        km = float(a.get("one_way_km", 0))
        if not math.isfinite(km):
            raise ValueError("one_way_km must be a number")
        adv = decide_travel(TripAnswers(
            mode=a.get("mode", "own_car"), provider=a.get("provider", "public"), one_way_km=km,
            treatment_kela_reimbursable=bool(a.get("treatment_kela_reimbursable")),
            provider_orders_single_trip=bool(a.get("provider_orders_single_trip")),
            after_the_fact=bool(a.get("after_the_fact"))))
        return {"route": adv.route, "needs_sv67": adv.needs_sv67, "notes": adv.notes}

    def t_prepare(a):
        if not normalize_code(str(a.get("form_code", ""))):
            raise ValueError("form_code must look like SV4 or Y77")
        try:
            return prepare_for(str(a.get("form_code", "")), lang_arg(a.get("language")), str(a.get("profile_id", "")))
        except PyPdfError as exc:
            raise ValueError(f"could not read the form: {exc}")

    def t_deadlines(a):
        return [{"benefit": r.benefit_id, "claim_by": r.deadline.isoformat() if r.deadline else None}
                for r in tracker.due_soon(today(), within_days=int(a.get("within_days", 400)))]

    S = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
    mcp_tools = {
        "find_forms": ({"description": "Find Kela forms by name or code, in Finnish (default) or English.",
                        "inputSchema": S({"query": {"type": "string"}, "language": {"enum": ["fi", "en"]}}, ["query"])}, t_find_forms),
        "advise_travel": ({"description": "Which route (taxi, OmaKela claim, SV 4, SV 67) fits a trip. Never submits anything.",
                           "inputSchema": S({"mode": {"enum": ["taxi", "own_car", "public"]}, "provider": {"enum": ["public", "private"]},
                                             "one_way_km": {"type": "number"}, "treatment_kela_reimbursable": {"type": "boolean"},
                                             "provider_orders_single_trip": {"type": "boolean"}, "after_the_fact": {"type": "boolean"}},
                                            ["mode", "provider", "one_way_km"])}, t_advise),
        "list_profiles": ({"description": "Profile ids and display names only, never personal details.",
                           "inputSchema": S({})}, lambda a: [{"id": i, "name": l} for i, l in profiles.list()]),
        "prepare_form": ({"description": "Download a Kela form and fill the matched personal-detail fields from a profile. "
                                         "Returns field labels only; the person downloads the PDF in the app.",
                          "inputSchema": S({"form_code": {"type": "string"}, "profile_id": {"type": "string"},
                                            "language": {"enum": ["fi", "en"]}}, ["form_code", "profile_id"])}, t_prepare),
        "pending_deadlines": ({"description": "Claims being tracked and their claim-by dates.",
                               "inputSchema": S({"within_days": {"type": "integer"}})}, t_deadlines),
    }

    @app.post("/mcp")
    def mcp_endpoint():
        header = request.headers.get("Authorization", "")
        if not mcpserver.token_ok(data_dir, header):
            return {"error": "unauthorized"}, 401
        key = unwrap_token(data_dir, header[7:].strip())
        if key is not None:  # for this request only; the app's own lock is untouched
            g.sealer = Sealer(key)
        msg = request.get_json(silent=True)
        if not isinstance(msg, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, 400
        out = mcpserver.handle(msg, mcp_tools)
        return ("", 202) if out is None else out

    @app.route("/mcp-token", methods=["GET", "POST"])
    def mcp_token():
        token = None
        if request.method == "POST":
            token = mcpserver.new_token(data_dir)
            wrap_token(data_dir, vault.key(), token)  # Claude's tools can open the data with this token
        return render_template("mcp_token.html", token=token, exists=mcpserver.has_token(data_dir))

    @app.get("/download/<path:name>")
    def download(name: str):
        if not name.endswith(".pdf"):
            abort(404)
        path = filled_dir / name
        if "/" in name or "\\" in name or name.startswith(".") or not path.is_file():
            abort(404)
        try:
            data = current_sealer().open(path.read_bytes())
        except ValueError:
            abort(404)
        return send_file(BytesIO(data), as_attachment=True, download_name=name, mimetype="application/pdf")

    @app.post("/track")
    def track():
        try:
            paid_on = date.fromisoformat(request.form.get("paid_on", ""))
        except ValueError:
            abort(400)
        tracker.add(request.form.get("benefit_id", "sv4")[:40], today(), claim_deadline(paid_on))
        return redirect("./")

    app.extensions["kela"] = {"vault": vault, "profiles": profiles, "store": store, "tracker": tracker, "jobs": jobs}
    return app


def create_app_from_env() -> Flask:
    """Entry point for gunicorn in the add-on: data dir from KELA_DATA_DIR."""
    return create_app(Path(os.environ.get("KELA_DATA_DIR", "./data")))


def main() -> None:
    data_dir = Path(os.environ.get("KELA_DATA_DIR", "./data"))
    host = os.environ.get("KELA_HOST", "127.0.0.1")
    create_app(data_dir).run(host=host, port=8099)
