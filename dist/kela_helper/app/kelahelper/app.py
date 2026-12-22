"""Flask app: thin routes over the logic modules. All links are relative so HA ingress works."""
from __future__ import annotations

import json
import logging
import math
import os
import re
import secrets
import subprocess  # nosec B404 - only its error type is used here
import time
import uuid
from dataclasses import replace
from datetime import date, datetime
from io import BytesIO
from pathlib import Path
from typing import Callable
from zoneinfo import ZoneInfo

from flask import Flask, abort, g, has_app_context, redirect, render_template, request, send_file, send_from_directory, session
from flask.sessions import SecureCookieSessionInterface
from pdfminer.psexceptions import PSException
from pypdf.errors import PyPdfError

from werkzeug.exceptions import HTTPException

from kelahelper import mcpserver
from kelahelper.applications import STATUSES, ApplicationStore, Field
from kelahelper.auth import (MIN_PIN, attempt_succeeded, begin_attempt, check_new_pin, drop_legacy_hash, legacy_verify,
                             pin_is_set, session_secret, set_pin)
from kelahelper.autolabel import form_widgets, guess_fields
from kelahelper.carry import carried_over, fit, fit_same_form, is_same_form, place
from kelahelper.checklist import build_checklist
from kelahelper.download import fetch_blank
from kelahelper.formindex import FormEntry, FormIndex, normalize_code
from kelahelper.formview import page_png, page_sizes, view_pages
from kelahelper.forms.sv4 import SV4_LABELS, SV4_MAPPING, SV4_URL
from kelahelper.integration_install import STATUS as INTEGRATION_STATUS
from kelahelper.fsutil import write_private
from kelahelper.jobs import ScanJobs, ext_for
from kelahelper.keys import (KeysUnreadable, create_keys, drop_token, keys_exist, mark_recovery_shown, new_recovery,
                             recovery_pending, unwrap_pin, unwrap_recovery, unwrap_token, wrap_pin, wrap_token)
from kelahelper.mcpserver import ToolError
from kelahelper.migrate import encrypt_existing, sealed_data_exists
from kelahelper.pdffill import fill_form
from kelahelper.playbooks import is_stale, load_playbook
from kelahelper.profile import Profile
from kelahelper.profiles import ProfileStore
from kelahelper.photos import Photos
from kelahelper.reader import display_code, read_application
from kelahelper.scan import EMAIL_RE, PHONE_RE, valid_iban, valid_pid
from kelahelper.tracker import Tracker, claim_deadline
from kelahelper.travel import TripAnswers, decide_travel
from kelahelper.vault import Locked, Sealer, Vault, ram_tmpdir

LOG = logging.getLogger(__name__)
HELSINKI = ZoneInfo("Europe/Helsinki")
DEFAULT_PLAYBOOKS = Path(__file__).resolve().parent / "data" / "playbooks"
FORM_MAX_AGE = 24 * 3600  # re-download the blank form daily so field changes are noticed
TOKEN_MSG = "Kela helper's data is locked for Claude. Make a new token on the Connect page."  # nosec B105 - a message
MIGRATE_FIRST_MSG = "Open Kela helper once with your PIN after the update, then try again."
FILLED_MAX_AGE = 24 * 3600  # filled forms hold personal data: delete after a day
MAX_KM = 5000
BAD_PDF = (PyPdfError, PSException)  # a broken or truncated PDF, as pypdf or pdfminer reports it
PROFILE_LABELS = {"last_name": "Last name", "first_name": "First name", "personal_id": "Personal identity code",
                  "phone": "Phone", "email": "E-mail", "iban": "Bank account (IBAN)", "address": "Address"}
FILLED_RE = re.compile(r"[A-Z]{1,5}\d{1,4}-[0-9a-f]{32}\.pdf")
ANSWER_RE = re.compile(r"([vc])(\d{1,5})")
MAX_ANSWER = 2000
MAX_UPLOAD_MB = 40
# pages to come back to after unlocking (not pictures, downloads or what a page's script asks for)
RETURN_TO = {"profile", "scan", "photos_page", "scan_job", "application", "application_form", "forms_search", "form_preview", "mcp_token"}
RETURN_RE = re.compile(r"/[A-Za-z0-9_][A-Za-z0-9_/?=&.%+-]{0,300}")
ERROR_PAGES = {
    400: ("That did not work", "Something on the page was missing or not valid, so nothing was changed. Go back and try again."),
    403: ("Not allowed", "This cannot be opened from here."),
    404: ("Not found", "This page does not exist. It may have been deleted, or an upload may have been cleared after 24 hours."),
    413: ("Too large", f"What you sent is too large. Uploads can be up to {MAX_UPLOAD_MB} MB in all. Try fewer or smaller photos."),
    502: ("Kela's site did not answer", "The form could not be fetched from kela.fi. Try again in a moment."),
}
MODES = ("taxi", "own_car", "public")
PROVIDERS = ("public", "private")


def clean_answer(raw: str) -> str:
    return raw.replace("\r\n", "\n").strip()[:MAX_ANSWER]


def helsinki_today() -> date:
    return datetime.now(HELSINKI).date()


def helsinki_now() -> datetime:
    return datetime.now(HELSINKI).replace(tzinfo=None)


class KelaSessionInterface(SecureCookieSessionInterface):
    """The session cookie is named for this app and scoped to its own address.

    Under Home Assistant ingress every add-on shares one origin, so a cookie on "/" would reach
    every other add-on. The ingress prefix (and https) is trusted only from the Supervisor's proxy."""

    def __init__(self, trusted_proxy: str):
        self.trusted_proxy = trusted_proxy

    def _from_proxy(self) -> bool:
        return request.remote_addr == self.trusted_proxy

    def get_cookie_name(self, app) -> str:
        return "kela_helper_session"

    def get_cookie_path(self, app) -> str:
        prefix = request.headers.get("X-Ingress-Path", "") if self._from_proxy() else ""
        return (prefix.rstrip("/") if re.fullmatch(r"/[A-Za-z0-9_/.-]*", prefix or "") else "") + "/"

    def get_cookie_secure(self, app) -> bool:
        if self._from_proxy():
            return request.headers.get("X-Forwarded-Proto", "").split(",")[0].strip() == "https"
        return request.is_secure

    def get_cookie_samesite(self, app) -> str:
        return "Lax"

    def get_cookie_httponly(self, app) -> bool:
        return True


def create_app(
    data_dir: Path,
    fetch: Callable = fetch_blank,
    today: Callable[[], date] = helsinki_today,
    now: Callable[[], datetime] = helsinki_now,
    playbooks_dir: Path = DEFAULT_PLAYBOOKS,
    reader: Callable | None = None,
    background_reads: bool = True,
    clock: Callable[[], float] = time.monotonic,
) -> Flask:
    os.umask(0o077)  # every file and folder this app makes is owner-only
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(data_dir, 0o700)
    filled_dir = data_dir / "filled"
    forms_dir = data_dir / "forms"
    settings_path = data_dir / "settings.json"
    vault = Vault(clock=clock)
    trusted_proxy = os.environ.get("KELA_TRUSTED_PROXY", "172.30.32.2")
    setup_needs_ingress = os.environ.get("KELA_REQUIRE_INGRESS_SETUP") == "1"
    mcp_limiter = mcpserver.AuthLimiter(clock=clock)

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

    def chosen_profile(raw: str | None) -> str:
        """The person a form is filled for: the one picked on the page, remembered as the current person."""
        if raw is None:
            return active_id()
        if not profiles.has(raw):
            abort(400)
        session["profile"] = raw
        return raw

    tracker = Tracker(data_dir / "tracker.db", current_sealer)
    playbook = load_playbook(Path(playbooks_dir) / "travel_taxi.yaml")

    app = Flask(__name__)
    app.secret_key = session_secret(data_dir)
    app.session_interface = KelaSessionInterface(trusted_proxy)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_MB * 1024 * 1024
    open_endpoints = {"unlock", "setup_pin", "forgot_pin", "manifest", "static", "mcp_endpoint", "session_state"}
    LOCKED_MSG = "Wrong PIN, or too many tries: wait 15 minutes and try again."
    MIGRATE_MSG = "Could not finish encrypting your saved data. Nothing was lost; please try again."
    NO_KEYS_MSG = ("Your saved data is encrypted, but its key file (keys.json) is missing, so it cannot be opened. "
                   "Restore keys.json from a backup.")
    BAD_KEYS_MSG = "The key file (keys.json) is damaged, so your saved data cannot be opened. Restore keys.json from a backup."

    def rel(target: str) -> str:
        """Relative redirect target, so it works under the HA ingress path prefix."""
        return "../" * (request.path.count("/") - 1) + target

    def settings() -> dict:
        try:
            return json.loads(settings_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def save_settings(**changes) -> None:
        write_private(settings_path, json.dumps({**settings(), **changes}).encode("utf-8"))

    def via_ingress() -> bool:
        return request.remote_addr == trusted_proxy

    def client() -> tuple[str, bool]:
        """(lockout bucket, whether the request came over the direct port)."""
        if via_ingress():
            user = re.sub(r"[^A-Za-z0-9_-]", "", request.headers.get("X-Remote-User-Id", ""))[:64]
            return f"ingress:{user or 'admin'}", False
        return f"ip:{request.remote_addr}", True

    app.jinja_env.globals["display_code"] = display_code
    app.jinja_env.globals["min_pin"] = MIN_PIN
    app.jinja_env.globals["max_upload_mb"] = MAX_UPLOAD_MB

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

    @app.context_processor
    def csrf():
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        return {"csrf_token": session["csrf"]}

    @app.before_request
    def gate():
        if request.routing_exception is not None:
            return None  # 404 / 405: let Flask answer
        if request.method == "POST" and request.endpoint != "mcp_endpoint":
            # forms carry a per-session token, and the browser must say the post came from this app
            if request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none"):
                abort(403)
            sent, want = request.form.get("csrf", ""), session.get("csrf", "")
            if not want or not secrets.compare_digest(sent, want):
                return render_template("unlock.html" if not pin_is_set(data_dir) else "expired.html"), 403
        if request.endpoint in open_endpoints:
            return None
        if not pin_is_set(data_dir):
            return redirect(rel("setup-pin"))
        sealer = vault.sealer(session.get("epoch"))
        if sealer is None:  # never unlocked, idle-locked, or the add-on restarted
            keep = {k: session[k] for k in ("csrf", "profile", "next") if session.get(k)}
            session.clear()
            session.update(keep)
            if request.endpoint in RETURN_TO:
                back = request.full_path.rstrip("?") if request.method == "GET" else request.path
                session["next"] = back if RETURN_RE.fullmatch(back) else ""
            elif request.endpoint == "home":
                session.pop("next", None)
            return redirect(rel("unlock"))
        g.sealer = sealer
        return None

    @app.errorhandler(HTTPException)
    def error_page(exc: HTTPException):
        """Say what happened, with the app's navigation: the home-screen app has no back button."""
        if exc.code is None or exc.code < 400 or request.path == "/mcp":
            return exc
        title, text = ERROR_PAGES.get(exc.code, ERROR_PAGES[400] if exc.code < 500 else
                                      ("Something went wrong", "Kela helper could not finish that. What you saved earlier is still there."))
        return render_template("error.html", title=title, text=text), exc.code

    @app.after_request
    def headers(resp):
        resp.headers.setdefault("Cache-Control", "no-store")
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
        resp.headers.setdefault("Content-Security-Policy",
                                "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                                "script-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; "
                                "frame-ancestors 'self'")
        return resp

    def open_vault(key: bytes) -> None:
        # a fresh session on every unlock (nothing carried from before the PIN)
        keep = session.get("profile")
        session.clear()
        session["csrf"] = secrets.token_urlsafe(32)
        if keep:
            session["profile"] = keep
        session["epoch"] = vault.open(key)
        g.sealer = vault.current()

    @app.get("/session")
    def session_state():
        """For the page's script: is the app open, and the token to post with. Asking counts as using the app."""
        is_open = pin_is_set(data_dir) and vault.sealer(session.get("epoch")) is not None
        return {"open": is_open, "csrf": csrf()["csrf_token"]}

    def recovery_page(code: str):
        return render_template("recovery_code.html", code=code)

    def check_pin(pin: str) -> bytes | None:
        """The data key for this PIN, counting the try against the lockout first. None if wrong or locked."""
        who, direct = client()
        if not begin_attempt(data_dir, who, direct, now()):
            return None
        key = unwrap_pin(data_dir, pin)
        if key is not None:
            attempt_succeeded(data_dir, who, direct, now())
        return key

    @app.route("/setup-pin", methods=["GET", "POST"])
    def setup_pin():
        if pin_is_set(data_dir):
            abort(403)
        if keys_exist(data_dir):  # pin.json lost, data kept: a new PIN needs the recovery code
            return redirect("forgot-pin")
        if setup_needs_ingress and not via_ingress():
            return render_template("setup_pin.html", error="Choose the PIN in Home Assistant first (open Kela from the "
                                   "sidebar). The direct link works once a PIN is set.", min_pin=MIN_PIN), 403
        if request.method == "POST":
            pin, pin2 = request.form.get("pin", ""), request.form.get("pin2", "")
            if pin != pin2:
                return render_template("setup_pin.html", error="The PINs do not match.", min_pin=MIN_PIN), 400
            if sealed_data_exists(data_dir):  # keys.json lost but data kept: never start a new key over it
                return render_template("unlock.html", error=NO_KEYS_MSG), 500
            try:
                set_pin(data_dir, pin)
            except ValueError as exc:
                return render_template("setup_pin.html", error=str(exc), min_pin=MIN_PIN), 400
            key, code = create_keys(data_dir, pin)
            open_vault(key)
            mark_recovery_shown(data_dir)
            return recovery_page(code)
        return render_template("setup_pin.html", error=None, min_pin=MIN_PIN)

    @app.route("/unlock", methods=["GET", "POST"])
    def unlock():
        if request.method == "GET":
            return render_template("unlock.html", error=None)
        in_page = request.accept_mimetypes.best == "application/json"  # unlocking without leaving a page

        def refuse(error: str, status: int):
            return ({"open": False, "error": error} if in_page else render_template("unlock.html", error=error)), status

        pin = request.form.get("pin", "")
        who, direct = client()
        try:
            if not keys_exist(data_dir):  # first unlock after updating from 0.2: its PIN hash is still there
                if sealed_data_exists(data_dir):  # keys.json lost: never start a new key over sealed data
                    return refuse(NO_KEYS_MSG, 500)
                if not begin_attempt(data_dir, who, direct, now()) or not legacy_verify(data_dir, pin):
                    return refuse(LOCKED_MSG, 401)
                attempt_succeeded(data_dir, who, direct, now())
                create_keys(data_dir, pin)  # its code is shown below
                key = unwrap_pin(data_dir, pin)
            else:
                key = check_pin(pin)
        except KeysUnreadable:
            return refuse(BAD_KEYS_MSG, 500)
        if key is None:
            return refuse(LOCKED_MSG, 401)
        drop_legacy_hash(data_dir)
        try:  # seal what older versions left (or finish a run that was cut short) before unlocking
            encrypt_existing(data_dir, Sealer(key))
        except Exception as exc:  # noqa: BLE001 - stay locked rather than open a half-converted store
            LOG.warning("migration did not finish: %s", type(exc).__name__)
            return refuse(MIGRATE_MSG, 500)
        back = session.get("next", "")
        open_vault(key)
        session["short_pin"] = len(pin) < MIN_PIN
        if in_page:  # a recovery code not yet shown waits for the next ordinary unlock
            return {"open": True, "csrf": session["csrf"]}
        if recovery_pending(data_dir):  # never shown yet (new key, or the first unlock was cut short)
            code = new_recovery(data_dir, key)
            mark_recovery_shown(data_dir)
            return recovery_page(code)
        return redirect("./" + back.lstrip("/"))

    @app.route("/forgot-pin", methods=["GET", "POST"])
    def forgot_pin():
        if request.method == "GET":
            return render_template("forgot_pin.html", error=None, min_pin=MIN_PIN)
        pin, pin2 = request.form.get("pin", ""), request.form.get("pin2", "")
        if pin != pin2:
            return render_template("forgot_pin.html", error="The PINs do not match.", min_pin=MIN_PIN), 400
        try:
            check_new_pin(pin)
        except ValueError as exc:
            return render_template("forgot_pin.html", error=str(exc), min_pin=MIN_PIN), 400
        who, direct = client()
        if not begin_attempt(data_dir, who, direct, now()):  # PIN and recovery code share one lockout
            return render_template("forgot_pin.html", error=LOCKED_MSG.replace("PIN", "recovery code"), min_pin=MIN_PIN), 401
        try:
            key = unwrap_recovery(data_dir, request.form.get("code", ""))
        except KeysUnreadable:
            return render_template("forgot_pin.html", error=BAD_KEYS_MSG, min_pin=MIN_PIN), 500
        if key is None:
            return render_template("forgot_pin.html", error=LOCKED_MSG.replace("PIN", "recovery code"), min_pin=MIN_PIN), 401
        attempt_succeeded(data_dir, who, direct, now())
        set_pin(data_dir, pin)
        wrap_pin(data_dir, key, pin)
        vault.lock()  # a PIN reset signs out every other device
        open_vault(key)
        return redirect("./")

    @app.route("/change-pin", methods=["GET", "POST"])
    def change_pin():
        if request.method == "GET":
            return render_template("change_pin.html", error=None, min_pin=MIN_PIN)
        new, new2 = request.form.get("pin", ""), request.form.get("pin2", "")
        if new != new2:
            return render_template("change_pin.html", error="The new PINs do not match.", min_pin=MIN_PIN), 400
        try:
            check_new_pin(new)
        except ValueError as exc:
            return render_template("change_pin.html", error=str(exc), min_pin=MIN_PIN), 400
        key = check_pin(request.form.get("current", ""))
        if key is None:
            return render_template("change_pin.html", error=LOCKED_MSG, min_pin=MIN_PIN), 401
        set_pin(data_dir, new)
        wrap_pin(data_dir, key, new)
        session["short_pin"] = False
        return render_template("change_pin.html", error=None, done=True, min_pin=MIN_PIN)

    @app.post("/lock")
    def lock():
        vault.lock()
        session.clear()
        return redirect("unlock")

    @app.route("/recovery-code", methods=["GET", "POST"])
    def recovery_code():
        if request.method == "GET":
            return redirect("mcp-token")
        key = check_pin(request.form.get("pin", ""))
        if key is None:
            return connect_page(error="Wrong PIN, so no new recovery code was made.", status=401)
        return recovery_page(new_recovery(data_dir, key))

    @app.get("/manifest.webmanifest")
    def manifest():
        return send_from_directory(Path(app.static_folder), "manifest.webmanifest", mimetype="application/manifest+json")

    def integration_notice() -> dict | None:
        """What the add-on did to the Kela integration at start-up (integration_install.py), if not yet dismissed."""
        try:
            n = json.loads((data_dir / INTEGRATION_STATUS).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(n, dict) or n.get("action") not in ("installed", "updated"):
            return None
        version = str(n.get("version", ""))
        return {"action": n["action"], "version": version if re.fullmatch(r"\d{1,4}(\.\d{1,4}){0,3}", version) else ""}

    @app.get("/")
    def home():
        upcoming = tracker.upcoming(today())
        soon = {r.id for r in tracker.due_soon(today())}
        return render_template("home.html", due=upcoming, soon=soon, profiles=profiles.list(), active=active_id(),
                               short_pin=session.get("short_pin"), tracked=request.args.get("tracked"),
                               integration=integration_notice(), titles=form_titles,
                               waiting=jobs.waiting(active_id()), photo_pages=len(photos.pages(active_id())),
                               drafts=[a for a in store.list_for(active_id()) if a.status == "draft"])

    @app.post("/integration-notice/dismiss")
    def dismiss_integration_notice():
        (data_dir / INTEGRATION_STATUS).unlink(missing_ok=True)
        return redirect("../")

    @app.route("/profile", methods=["GET", "POST"])
    def profile():
        pid = chosen_profile(request.form.get("profile"))  # the person the page was showing
        p, problem = profiles.load(pid), None
        if request.method == "POST":
            old, p = p, Profile(**{k: request.form.get(k, "").strip()[:200] for k in Profile.__dataclass_fields__})
            bad = [PROFILE_LABELS[k] for k in PROFILE_LABELS
                   if getattr(p, k) != getattr(old, k) and not detail_ok(k, getattr(p, k))]
            if not bad:
                profiles.save(pid, p)
                return redirect("profile?saved=1")
            problem = "Please check: " + ", ".join(bad) + ". Nothing was saved."
        return render_template("profile.html", p=p, problem=problem, profiles=profiles.list(), active=pid,
                               apps=store.list_for(pid), titles=form_titles,
                               saved=request.args.get("saved"), notice=request.args.get("notice")), 400 if problem else 200

    @app.post("/profiles/select")
    def profiles_select():
        pid = request.form.get("id", "")
        if profiles.has(pid):
            session["profile"] = pid
        nxt = request.form.get("next", "profile")
        return redirect(rel(nxt if nxt in ("", "profile", "scan", "photos") else "profile"))

    @app.post("/profiles/new")
    def profiles_new():
        try:
            session["profile"] = profiles.create(request.form.get("label", ""))
        except ValueError:
            return redirect("../profile?notice=name")
        return redirect("../profile")

    @app.post("/profiles/<pid>/delete")
    def profiles_delete(pid: str):
        try:
            profiles.delete(pid)
            store.delete_for_profile(pid)
            jobs.discard_for_profile(pid)
            photos.discard(pid)
        except KeyError:
            abort(404)
        except ValueError:
            return redirect("../../profile?notice=last")
        if session.get("profile") == pid:
            session.pop("profile")
        return redirect("../../profile")

    def purge_filled() -> None:
        """Filled forms hold personal data: every one older than a day goes, whatever the form."""
        if not filled_dir.is_dir():
            return
        cutoff = time.time() - FILLED_MAX_AGE
        for old in filled_dir.glob("*.pdf"):
            if old.stat().st_mtime < cutoff:
                old.unlink(missing_ok=True)

    purge_filled()  # at start-up too, so nothing outlives a day even if no form is filled again

    def fill_sealed(blank: Path, mapping: dict, prof: Profile, name: str, extra=None) -> list[str]:
        """Fill in a RAM temp folder, then keep only the sealed copy in filled/."""
        purge_filled()
        filled_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(filled_dir, 0o700)
        with ram_tmpdir() as tmp:
            out = Path(tmp) / "out.pdf"
            unfilled = fill_form(blank, mapping, prof, out, extra=extra)
            write_private(filled_dir / name, current_sealer().seal(out.read_bytes(), f"filled/{name}"))
        return unfilled

    def get_blank() -> Path:
        """Cached blank SV 4, refreshed daily; a stale copy is used only if the refresh fails."""
        forms_dir.mkdir(parents=True, exist_ok=True)
        blank = forms_dir / "SV4e.pdf"
        if not blank.exists() or time.time() - blank.stat().st_mtime > FORM_MAX_AGE:
            try:
                fetch(SV4_URL, blank)
            except (ValueError, OSError):
                if not blank.exists():
                    raise
        return blank

    def prepare_sv4(pid: str) -> tuple[str, list[str]]:
        name = f"SV4-{uuid.uuid4().hex}.pdf"
        for attempt in (1, 2):
            blank = get_blank()
            try:
                prof = profiles.load(pid)
                mapping = with_copies(SV4_MAPPING, blank)
                unfilled = fill_sealed(blank, mapping, prof, name)
                record_filled(pid, "SV4", "en", blank, mapping, prof, None, name)
                return name, unfilled
            except BAD_PDF:
                blank.unlink(missing_ok=True)  # corrupt cache: download again once
                if attempt == 2:
                    raise
        raise AssertionError("unreachable")

    @app.route("/travel", methods=["GET", "POST"])
    def travel():
        def page(error=None, status=200):
            return render_template("travel.html", error=error, profiles=profiles.list(), active=active_id()), status

        if request.method == "GET":
            return page()
        f = request.form
        pid = chosen_profile(f.get("profile"))
        mode, provider = f.get("mode", "own_car"), f.get("provider", "public")
        try:
            km = float(f.get("one_way_km", "") or 0)  # a Kela taxi needs no distance
        except ValueError:
            km = float("nan")
        if mode not in MODES or provider not in PROVIDERS:
            return page("Please choose how you travel and where the treatment is.", 400)
        if not math.isfinite(km) or km < 0 or km > MAX_KM or (mode == "own_car" and km == 0):
            return page(f"Please enter the one-way distance in km (more than 0, at most {MAX_KM}).", 400)
        answers = TripAnswers(
            mode=mode,
            provider=provider,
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
                download_name, unfilled = prepare_sv4(pid)
                forms = ["SV 4"]
            except (ValueError, OSError, *BAD_PDF) as exc:
                LOG.warning("SV 4 could not be prepared: %s", type(exc).__name__)
                warning = "Could not download or fill the SV 4 form. Use the online claim in OmaKela instead."

        return render_template(
            "result.html",
            advice=advice,
            steps=build_checklist(advice, unfilled, forms, SV4_LABELS),
            download_name=download_name,
            who=dict(profiles.list()).get(pid, ""),
            warning=warning,
            playbook=playbook,
            stale=is_stale(playbook, today()),
        )

    form_index = FormIndex.load()
    form_titles = {f.code: f.title() for f in form_index.forms}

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
        q = request.args.get("q", "").strip()[:100]
        results = form_index.search(q, lang) if q else []
        return render_template("forms.html", q=q, lang=lang, results=results, code=normalize_code(q) if q else None, count=len(form_index.forms))

    def with_copies(mapping: dict[str, str], blank: Path) -> dict[str, str]:
        """Kela repeats some fields on later pages as '<name>copy' (e.g. the ID at the top of page 3)."""
        names = {w.name for w in form_widgets(blank)}
        out = dict(mapping)
        for field, attr in mapping.items():
            if f"{field}copy" in names:
                out[f"{field}copy"] = attr
        return out

    def field_map(guesses, blank: Path) -> dict[str, str]:
        return with_copies({g.field: g.attr for g in guesses if g.attr}, blank)

    def form_context(code: str, lang: str):
        entry = entry_for(code)
        lang = entry.language_for(lang)
        blank = cached_blank(entry, lang)
        return entry, lang, blank, guess_fields(blank)

    def needed_attrs(guesses) -> list[str]:
        """The profile details this form uses, as fields a person can type (a name is last and first name)."""
        out: list[str] = []
        for g in guesses:
            for attr in (("last_name", "first_name") if g.attr == "kela_name" else (g.attr,)):
                if attr in PROFILE_LABELS and attr not in out:
                    out.append(attr)
        return out

    def detail_ok(attr: str, value: str) -> bool:
        """An empty detail is fine; a typed one must be valid."""
        return not value or SCAN_VALID.get(attr, lambda v: len(v) <= 100)(value)

    def posted_details(attrs: list[str], prof: Profile) -> tuple[Profile, Profile, list[str], list[str]]:
        """What was typed on the form page: (details for this form, details for the profile, cleared attrs, refused
        labels). Clearing a detail leaves it off this form only; the profile keeps it."""
        form, keep = replace(prof), replace(prof)
        cleared, bad = [], []
        for attr in attrs:
            raw = request.form.get(f"p_{attr}")
            if raw is None:
                continue
            value = raw.strip()[:200]
            if value == getattr(prof, attr):
                continue
            if not detail_ok(attr, value):
                bad.append(PROFILE_LABELS[attr])
                continue
            setattr(form, attr, value)
            if value:
                setattr(keep, attr, value)
            else:
                cleared.append(attr)
        return form, keep, cleared, bad

    def record_filled(pid: str, code: str, lang: str, blank: Path, mapping: dict, prof: Profile, extra, pdf: str) -> int:
        """Keep a filled form as one of this person's applications: a draft, as the app filled it."""
        fields = []
        for w in form_widgets(blank):
            if w.kind == "check":
                on = (extra or {}).get(w.name) == w.on_value
                fields.append(Field(f"{w.name}|{w.on_value}", w.label, "check", w.page + 1, "on" if on else ""))
            else:
                value = getattr(prof, mapping[w.name], "") if w.name in mapping else ""
                fields.append(Field(w.name, w.label, "text", w.page + 1, value or (extra or {}).get(w.name, "")))
        return store.add(pid, code, "", lang, today().isoformat(), fields, now().isoformat(timespec="seconds"),
                         status="draft", pdf=pdf)

    def preview_page(entry, lang, blank, guesses, pid, problem=None, status=200):
        prof = profiles.load(pid)
        if request.method == "POST":  # show what was typed again, so nothing is lost
            for attr in needed_attrs(guesses):
                if request.form.get(f"p_{attr}") is not None:
                    setattr(prof, attr, request.form.get(f"p_{attr}", "").strip()[:200])
        rows = [
            {"label": g.label or g.field, "attr": g.attr, "has_value": bool(g.attr and getattr(prof, g.attr, ""))}
            for g in guesses if g.attr
        ]
        other = len(guesses) - len(rows)
        prev, carried = previous_answers(entry.code, blank, field_map(guesses, blank), pid)
        previous = None
        if prev:
            previous = {"code": display_code(prev.form_code), "date": prev.form_date,
                        "answers": sum(1 for v in carried.values() if not v.startswith("/")),
                        "ticks": sum(1 for v in carried.values() if v.startswith("/"))}
        draft = next((a for a in store.list_for(pid) if a.form_code == entry.code and a.status == "draft"), None)
        details = [(a, PROFILE_LABELS[a], getattr(prof, a)) for a in needed_attrs(guesses)]
        return render_template("form_preview.html", entry=entry, lang=lang, error=None, problem=problem, rows=rows, other=other,
                               previous=previous, draft=draft, profiles=profiles.list(), active=pid, details=details,
                               who=dict(profiles.list()).get(pid, "")), status

    @app.get("/forms/<code>")
    def form_preview(code: str):
        lang = lang_arg(request.args.get("lang"))
        entry = entry_for(code)
        try:
            entry, lang, blank, guesses = form_context(code, lang)
        except (ValueError, OSError, *BAD_PDF) as exc:
            LOG.warning("form %s could not be read: %s", entry.code, type(exc).__name__)
            return render_template("form_preview.html", entry=entry, lang=lang, error="Could not download or read the form from kela.fi.", rows=[]), 502
        return preview_page(entry, lang, blank, guesses, chosen_profile(request.args.get("profile")))

    def previous_answers(code: str, blank: Path, mapping: dict[str, str], pid: str):
        """(application, its reusable answers by field name of this blank) from this person's saved copies.

        The newest copy that holds answers of its own: one with only profile details would hide the older,
        fuller one."""
        widgets = form_widgets(blank)
        newest = None
        for a in store.list_for(pid):
            if a.form_code != code:
                continue
            answers = fit(a.fields, widgets, keep=carried_over)
            newest = newest or (a, answers)
            if any(name not in mapping for name in answers):
                return a, answers
        return newest or (None, {})

    @app.get("/forms/<code>/pages/<int:number>.png")
    def form_page_picture(code: str, number: int):
        entry = entry_for(code)
        try:
            png = page_png(cached_blank(entry, entry.language_for(lang_arg(request.args.get("lang")))), number)
        except (ValueError, OSError, subprocess.SubprocessError, *BAD_PDF) as exc:
            LOG.warning("page %s of %s could not be drawn: %s", number, entry.code, type(exc).__name__)
            abort(502)
        if png is None:
            abort(404)
        resp = send_file(png, mimetype="image/png")
        resp.headers["Cache-Control"] = "private, max-age=86400"  # the blank form only; its address changes with it
        return resp

    @app.post("/forms/<code>/fill")
    def form_fill(code: str):
        lang = lang_arg(request.form.get("lang"))
        pid = chosen_profile(request.form.get("profile"))
        try:
            entry, lang, blank, guesses = form_context(code, lang)
        except (ValueError, OSError, *BAD_PDF) as exc:
            LOG.warning("form %s could not be read: %s", code, type(exc).__name__)
            return render_template("form_preview.html", entry=entry_for(code), lang=lang, error="Could not fill the form.", rows=[]), 502
        saved = profiles.load(pid)
        prof, keep, cleared, bad = posted_details(needed_attrs(guesses), saved)
        changed = keep != saved
        if bad:
            return preview_page(entry, lang, blank, guesses, pid, status=400,
                                problem="Please check: " + ", ".join(bad) + ". Nothing was saved or filled.")
        if changed:  # new or corrected details belong to the person, for every later form
            profiles.save(pid, keep)
        try:
            name = f"{entry.code}-{uuid.uuid4().hex}.pdf"
            mapping = field_map(guesses, blank)
            extra = None
            if request.form.get("use_previous") == "on":
                off = {*cleared, *(["kela_name"] if {"first_name", "last_name"} & set(cleared) else [])}
                extra = {k: v for k, v in previous_answers(entry.code, blank, mapping, pid)[1].items() if mapping.get(k) not in off}
            fill_sealed(blank, mapping, prof, name, extra=extra)
            app_id = record_filled(pid, entry.code, lang, blank, mapping, prof, extra, name)
        except (ValueError, OSError, *BAD_PDF) as exc:
            LOG.warning("form %s could not be filled: %s", code, type(exc).__name__)
            return render_template("form_preview.html", entry=entry, lang=lang, error="Could not fill the form.", rows=[]), 502
        return redirect(f"../../applications/{app_id}?filled={name}&profile={'1' if changed else '0'}")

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
    photos = Photos(data_dir / "photos", current_sealer)

    def form_label(entry: FormEntry, lang: str = "fi") -> str:
        return f"{display_code(entry.code)} – {entry.title(lang)}"

    def scan_page(error=None, form="", lang="fi", status=200):
        label = dict(profiles.list()).get(active_id(), "")
        options = [form_label(e) for e in form_index.forms]
        return render_template("scan.html", error=error, who=label, profiles=profiles.list(), active=active_id(),
                               form=form, lang=lang, options=options, waiting=jobs.waiting(active_id()),
                               photo_pages=len(photos.pages(active_id()))), status

    UNKNOWN_FORM = "Unknown form. Pick one from the list or leave it empty."

    def form_hint(form: str, lang: str) -> tuple[str, str] | None:
        """(code, language) of the form picked for an upload, None if left empty; LookupError if there is no such form."""
        if not form:
            return None
        entry = form_index.get(re.split(r"\s+[–-]\s+", form, maxsplit=1)[0])
        if not entry:
            raise LookupError(form)
        return entry.code, entry.language_for(lang)

    def private_picture(data: bytes):
        resp = send_file(BytesIO(data), mimetype="image/png" if data.startswith(b"\x89PNG") else "image/jpeg")
        resp.headers["Cache-Control"] = "no-store"  # someone's papers: not left behind in the browser
        return resp

    def photos_view(pid: str, error=None, form="", lang="fi", status=200):
        return render_template("photos.html", error=error, who=dict(profiles.list()).get(pid, ""), profiles=profiles.list(),
                               active=pid, pages=photos.pages(pid), form=form, lang=lang,
                               options=[form_label(e) for e in form_index.forms]), status

    @app.get("/photos")
    def photos_page():
        return photos_view(active_id())

    @app.post("/photos/add")
    def photos_add():
        pid = chosen_profile(request.form.get("profile"))
        as_json = request.accept_mimetypes.best == "application/json"
        error, count = None, 0
        shots = [f for f in request.files.getlist("file") if f and f.filename]
        try:
            for f in shots:
                count = photos.add(pid, f.read())
            if not shots:
                error = "Please take or choose a photo."
        except ValueError as exc:
            error = str(exc)
        if as_json:
            return ({"ok": False, "error": error}, 400) if error else {"ok": True, "pages": count}
        return photos_view(pid, error, status=400) if error else redirect("../photos")

    @app.get("/photos/<page_id>.jpg")
    def photos_picture(page_id: str):
        data = photos.picture(active_id(), page_id)
        if data is None:
            abort(404)
        return private_picture(data)

    @app.post("/photos/<page_id>/<action>")
    def photos_change(page_id: str, action: str):
        if not photos.change(active_id(), page_id, action):
            abort(404)
        return redirect("../../photos" + ("" if action == "remove" else f"#p-{page_id}"))

    @app.post("/photos/read")
    def photos_read():
        """Hand the cleaned pages over to be read; from then on they are an upload waiting for a check."""
        pid = chosen_profile(request.form.get("profile"))
        form, lang = request.form.get("form", "").strip()[:200], lang_arg(request.form.get("lang"))
        try:
            hint = form_hint(form, lang)
        except LookupError:
            return photos_view(pid, UNKNOWN_FORM, form, lang, 400)
        pages = photos.cleaned(pid)
        if not pages:
            return photos_view(pid, "Take a photo first.", form, lang, 400)
        job_id = jobs.start(pid, [("photo.jpg", p) for p in pages], keep=request.form.get("keep") == "on", form_hint=hint)
        photos.discard(pid)
        return redirect(f"../scan/job/{job_id}")

    @app.post("/photos/discard")
    def photos_discard():
        photos.discard(chosen_profile(request.form.get("profile")))
        return redirect("../photos")

    @app.route("/scan", methods=["GET", "POST"])
    def scan():
        if request.method == "GET":
            jobs.cleanup()
            entry = form_index.get(request.args.get("form", ""))
            lang = lang_arg(request.args.get("lang"))
            return scan_page(form=form_label(entry) if entry else "", lang=lang)
        pid = chosen_profile(request.form.get("profile"))
        lang = lang_arg(request.form.get("lang"))
        form = request.form.get("form", "").strip()[:200]
        uploads = [(f.filename or "", f.read()) for f in request.files.getlist("file") if f and f.filename]
        if not uploads or len(uploads) > MAX_FILES or any(ext_for(data) is None for _, data in uploads):
            return scan_page("Please choose PDF, PNG or JPG files (up to 6).", form, lang, 400)
        try:
            hint = form_hint(form, lang)
        except LookupError:
            return scan_page(UNKNOWN_FORM, form, lang, 400)
        job_id = jobs.start(pid, uploads, keep=request.form.get("keep") == "on", form_hint=hint)
        return redirect(f"scan/job/{job_id}")

    def application_page(mode, app_data, person, notes, candidates, action, status=200, saved=False, filled=None,
                         profile_updated=False, problem=None, used=(), pictures=()):
        entry = form_index.get(app_data["form_code"] or "")
        groups: dict[int, list] = {}
        for i, f in enumerate(app_data["fields"]):
            groups.setdefault(f.page, []).append((i, f))
        return render_template("application.html", mode=mode, a=app_data, entry=entry, person=person,
                               profiles=profiles.list(), notes=notes, candidates=candidates, action=action,
                               groups=sorted(groups.items()), display_code=display_code, saved=saved, filled=filled,
                               profile_updated=profile_updated, problem=problem, used=used, pictures=pictures), status

    def review_page(job, action: str, **typed):
        r = job.result
        person = job.profile_id if profiles.has(job.profile_id) else active_id()
        cands = [(a, SCAN_LABELS[a], r.candidates[a]) for a in SCAN_ATTRS if a in r.candidates]
        data = {"form_code": r.form_code or "", "form_version": r.form_version, "language": r.language,
                "form_date": r.form_date, "date_unsure": r.date_unsure, "fields": r.fields, "originals": [], "id": None,
                "keep": job.keep}
        typed.setdefault("pictures", [f"scan/job/{job.id}/page/{n}" for n in range(1, len(job.pictures()) + 1)])
        return application_page("review", {**data, **typed.pop("data", {})}, typed.pop("person", person), r.notes, cands, action, **typed)

    @app.get("/scan/job/<job_id>")
    def scan_job(job_id: str):
        job = jobs.get(job_id)
        if not job:
            abort(404)
        if job.status != "done":
            return render_template("scan_wait.html", job=job)
        return review_page(job, f"{job_id}/save")

    @app.get("/scan/job/<job_id>/page/<int:number>")
    def scan_job_picture(job_id: str, number: int):
        job = jobs.get(job_id)
        data = jobs.picture(job, number) if job else None
        if data is None:
            abort(404)
        return private_picture(data)

    def posted_values(fields) -> list[str]:
        out = []
        for i, f in enumerate(fields):
            if f.kind == "check":
                out.append("on" if request.form.get(f"c{i}") == "on" else "")
            else:
                out.append(clean_answer(request.form.get(f"v{i}", "")))
        return out

    def posted_head():
        person = request.form.get("profile", "")
        if not profiles.has(person):
            abort(400)
        raw_code = request.form.get("form_code", "").strip()[:20]
        code = normalize_code(raw_code) or ""
        raw_date = request.form.get("form_date", "").strip()
        try:
            form_date = date.fromisoformat(raw_date).isoformat() if raw_date else ""
        except ValueError:
            form_date = ""
        return person, code, form_date, raw_code if raw_code and not code else None

    def as_typed(fields, bad_code: str, form_date: str) -> dict:
        """The page's data as it was typed, to show it again after a refused form code."""
        return {"form_code": bad_code, "form_date": form_date,
                "fields": [replace(f, value=v) for f, v in zip(fields, posted_values(fields), strict=True)]}

    def code_problem(bad_code: str) -> str:
        return f"“{bad_code}” is not a form code. It looks like SV 4 or Y 77; leave it empty if you don't know it. Nothing was saved yet."

    @app.post("/scan/job/<job_id>/save")
    def scan_save(job_id: str):
        job = jobs.get(job_id)
        if not job or job.status != "done":
            abort(404)
        person, code, form_date, bad_code = posted_head()
        r = job.result
        if bad_code:
            return review_page(job, rel(f"scan/job/{job_id}/save"), data=as_typed(r.fields, bad_code, form_date), person=person,
                               problem=code_problem(bad_code), status=400,
                               used=[a for a in SCAN_ATTRS if request.form.get(f"use_{a}") == "on"])
        values = posted_values(r.fields)
        fields = [Field(f.name, f.label, f.kind, f.page, v, f.unsure and v == f.value)
                  for f, v in zip(r.fields, values, strict=True)]
        app_id = store.add(person, code, r.form_version, r.language, form_date, fields, now().isoformat(timespec="seconds"),
                           originals=job.sealed_files() if job.keep else None)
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
        return redirect(f"../../../applications/{app_id}?saved={'profile' if changed else '1'}")

    @app.post("/scan/job/<job_id>/discard")
    def scan_discard(job_id: str):
        jobs.discard(job_id)
        return redirect("../../../scan")

    def stored_data(a) -> dict:
        return {"id": a.id, "form_code": a.form_code, "form_version": a.form_version, "language": a.language,
                "form_date": a.form_date, "fields": a.fields, "originals": a.originals, "status": a.status}

    @app.route("/applications/<int:app_id>", methods=["GET", "POST"])
    def application(app_id: int):
        a = store.get(app_id)
        if not a:
            abort(404)
        if request.method == "POST":
            person, code, form_date, bad_code = posted_head()
            if bad_code:
                return application_page("stored", {**stored_data(a), **as_typed(a.fields, bad_code, form_date)}, person, [], [],
                                        f"{app_id}", status=400, problem=code_problem(bad_code))
            store.update(app_id, profile_id=person, form_code=code, form_date=form_date, values=posted_values(a.fields))
            return redirect(f"{app_id}?saved={make_pdf(app_id) if request.form.get('then') == 'pdf' else '1'}")
        filled = request.args.get("filled", "") or a.pdf
        filled = filled if FILLED_RE.fullmatch(filled) and (filled_dir / filled).is_file() else None
        return application_page("stored", stored_data(a), a.profile_id, [], [], f"{app_id}",
                                saved=request.args.get("saved"), filled=filled,
                                pictures=[f"applications/{app_id}/original/{o}" for o in a.originals if o.endswith((".jpg", ".png"))],
                                profile_updated=request.args.get("profile") == "1")

    def make_pdf(app_id: int) -> str:
        """Fill the form with this application's saved answers; returns what to tell the person."""
        a = store.get(app_id)
        entry = entry_for(a.form_code) if a.form_code else None
        if entry is None or not a.fields:
            return "mismatch"
        lang = entry.language_for(a.language)
        try:
            blank = cached_blank(entry, lang)
            fitted = fit_same_form(a.fields, form_widgets(blank))
            if fitted is None:
                return "mismatch"
            values, left_out = fitted
            name = f"{entry.code}-{uuid.uuid4().hex}.pdf"
            fill_sealed(blank, {}, Profile(), name, extra=values)
        except (ValueError, OSError, *BAD_PDF) as exc:
            LOG.warning("PDF of a saved %s could not be made: %s", entry.code, type(exc).__name__)
            return "nopdf"
        store.set_pdf(app_id, name)
        return "partial" if left_out else "pdf"

    @app.get("/applications/<int:app_id>/form")
    def application_form(app_id: int):
        """The form's own pages, with a box to tap for each answer."""
        a = store.get(app_id)
        if not a:
            abort(404)
        if not a.form_code or not a.fields:
            return redirect(f"../{app_id}?saved=noview")
        entry = entry_for(a.form_code)
        lang = entry.language_for(a.language)
        try:
            blank = cached_blank(entry, lang)
            placed = place(a.fields, form_widgets(blank))
            sizes = page_sizes(blank)
        except (ValueError, OSError, *BAD_PDF) as exc:
            LOG.warning("form %s could not be shown: %s", entry.code, type(exc).__name__)
            return redirect(f"../{app_id}?saved=noview")
        if not is_same_form(a.fields, placed):
            return redirect(f"../{app_id}?saved=noview")
        return render_template("form_view.html", a=a, entry=entry, lang=lang, pages=view_pages(a.fields, placed, sizes),
                               gone=sum(1 for f, w in zip(a.fields, placed, strict=True) if f.value and not w),
                               version=int(blank.stat().st_mtime), who=dict(profiles.list()).get(a.profile_id, ""))

    @app.post("/applications/<int:app_id>/answers")
    def application_answers(app_id: int):
        """Save the answers just given in the form view (v<n>: text, c<n>: tick)."""
        a = store.get(app_id)
        if not a:
            abort(404)
        answers: dict[int, str] = {}
        for key, raw in request.form.items():
            if key == "csrf":
                continue
            m = ANSWER_RE.fullmatch(key)
            i = int(m.group(2)) if m else -1
            if not m or i >= len(a.fields) or (m.group(1) == "c") != (a.fields[i].kind == "check"):
                abort(400)
            answers[i] = ("on" if raw == "on" else "") if m.group(1) == "c" else clean_answer(raw)
        if not answers:
            abort(400)
        store.set_answers(app_id, answers)
        return {"ok": True}

    @app.post("/applications/<int:app_id>/pdf")
    def application_pdf(app_id: int):
        if not store.get(app_id):
            abort(404)
        return redirect(f"../{app_id}?saved={make_pdf(app_id)}")

    @app.post("/applications/<int:app_id>/status")
    def application_status(app_id: int):
        status = request.form.get("status", "")
        if status not in STATUSES:
            abort(400)
        try:
            store.set_status(app_id, status)
        except KeyError:
            abort(404)
        return redirect(f"../{app_id}")

    @app.post("/applications/<int:app_id>/delete")
    def application_delete(app_id: int):
        store.delete(app_id)
        return redirect("../../profile")

    @app.get("/applications/<int:app_id>/original/<name>")
    def application_original(app_id: int, name: str):
        data = store.original_bytes(app_id, name)
        if data is None:
            abort(404)
        kind = {"pdf": "application/pdf", "png": "image/png", "jpg": "image/jpeg"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
        return send_file(BytesIO(data), as_attachment=True, download_name=name, mimetype=kind)

    def prepare_for(code: str, lang: str, pid: str):
        """Download (cached), match and fill a form for one profile; returns name, filled and missing labels."""
        entry = entry_for(code)
        lang = entry.language_for(lang)
        if not profiles.has(pid):
            raise ToolError("Unknown profile id. Use list_profiles to see the ids.")
        try:
            blank = cached_blank(entry, lang)
            guesses = guess_fields(blank)
        except (OSError, ValueError, *BAD_PDF):
            raise ToolError(f"Could not download or read {display_code(entry.code)} from kela.fi.") from None
        prof = profiles.load(pid)
        name = f"{entry.code}-{uuid.uuid4().hex}.pdf"
        mapping = field_map(guesses, blank)
        fill_sealed(blank, mapping, prof, name)
        record_filled(pid, entry.code, lang, blank, mapping, prof, None, name)
        used = [g for g in guesses if g.attr]
        return {
            "form": entry.code, "language": lang,
            "filled": [for_claude(g.label or g.field) for g in used if getattr(prof, g.attr, "")],
            "needs_input": [for_claude(g.label or g.field) for g in used if not getattr(prof, g.attr, "")],
            "other_fields_left_blank": len(guesses) - len(used),
            "download": f"download/{name}",
            "where": "Saved as a draft. In Kela helper it is listed on Home (with that person chosen) and on their Profile page.",
            "note": "Fields are matched by their printed label and can be wrong. The person must check the PDF before using it.",
        }

    def for_claude(text: str) -> str:
        """Text from a PDF, cut down to printable characters, before it reaches Claude."""
        return re.sub(r"[^\w .,:;()/–-]", "", str(text), flags=re.UNICODE)[:80]

    def t_find_forms(a):
        lang = lang_arg(a.get("language"))
        return [{"code": f.code, "title": for_claude(f.title(lang)), "language": f.language_for(lang)}
                for f in form_index.search(a.get("query", ""), lang)]

    def t_advise(a):
        adv = decide_travel(TripAnswers(
            mode=a["mode"], provider=a["provider"], one_way_km=float(a["one_way_km"]),
            treatment_kela_reimbursable=bool(a.get("treatment_kela_reimbursable")),
            provider_orders_single_trip=bool(a.get("provider_orders_single_trip")),
            after_the_fact=bool(a.get("after_the_fact"))))
        return {"route": adv.route, "needs_sv67": adv.needs_sv67, "notes": adv.notes}

    def t_profiles(a):
        share = settings().get("share_names_with_claude", False)
        return [{"id": i, "name": l if share else f"Profile {n}"} for n, (i, l) in enumerate(profiles.list(), 1)]

    def t_prepare(a):
        if not normalize_code(a["form_code"]):
            raise ToolError("form_code must look like SV4 or Y77")
        try:
            return prepare_for(a["form_code"], lang_arg(a.get("language")), a["profile_id"])
        except BAD_PDF:
            raise ToolError("Could not read the form.") from None

    def t_deadlines(a):
        within = a.get("within_days", 400)
        return [{"benefit": r.benefit_id, "claim_by": r.deadline.isoformat() if r.deadline else None}
                for r in tracker.due_soon(today(), within_days=within)]

    S = lambda props, req=(): {"type": "object", "properties": props, "required": list(req)}  # noqa: E731
    mcp_tools = {
        "find_forms": ({"description": "Find Kela forms by name or code, in Finnish (default) or English.",
                        "inputSchema": S({"query": {"type": "string"}, "language": {"enum": ["fi", "en"]}}, ["query"])}, t_find_forms),
        "advise_travel": ({"description": "Which route (taxi, OmaKela claim, SV 4, SV 67) fits a trip. Never submits anything.",
                           "inputSchema": S({"mode": {"enum": list(MODES)}, "provider": {"enum": list(PROVIDERS)},
                                             "one_way_km": {"type": "number", "minimum": 0.1, "maximum": MAX_KM},
                                             "treatment_kela_reimbursable": {"type": "boolean"},
                                             "provider_orders_single_trip": {"type": "boolean"}, "after_the_fact": {"type": "boolean"}},
                                            ["mode", "provider", "one_way_km"])}, t_advise),
        "list_profiles": ({"description": "Profile ids, and names only if the person chose to share them. Never personal details.",
                           "inputSchema": S({})}, t_profiles),
        "prepare_form": ({"description": "Download a Kela form and fill the matched personal-detail fields from a profile. "
                                         "Returns field labels only; the person downloads the PDF in the app.",
                          "inputSchema": S({"form_code": {"type": "string"}, "profile_id": {"type": "string"},
                                            "language": {"enum": ["fi", "en"]}}, ["form_code", "profile_id"])}, t_prepare),
        "pending_deadlines": ({"description": "Claims being tracked and their claim-by dates.",
                               "inputSchema": S({"within_days": {"type": "integer", "minimum": 0, "maximum": 3650}})}, t_deadlines),
    }

    @app.post("/mcp")
    def mcp_endpoint():
        who = request.remote_addr or "?"
        if mcp_limiter.blocked(who):
            return {"error": "too many wrong tokens, try again later"}, 429
        header = request.headers.get("Authorization", "")
        if not mcpserver.token_ok(data_dir, header):
            LOG.warning("MCP: wrong or missing token (%d recent from this client)", mcp_limiter.failed(who))
            return {"error": "unauthorized"}, 401
        try:
            key = unwrap_token(data_dir, mcpserver.bearer(header))
        except KeysUnreadable:
            key = None
        if key is not None:  # for this request only; the app's own lock is untouched
            g.sealer = Sealer(key)
        msg = request.get_json(silent=True)
        if not isinstance(msg, dict):
            return {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}, 400
        try:
            out = mcpserver.handle(msg, mcp_tools)
        except ValueError:  # e.g. a 0.3 file not yet resealed (nobody has unlocked since the update)
            out = {"jsonrpc": "2.0", "id": msg.get("id"),
                   "result": {"isError": True, "content": [{"type": "text", "text": MIGRATE_FIRST_MSG}]}}
        return ("", 202) if out is None else out

    def connect_page(token=None, error=None, status=200):
        return render_template("mcp_token.html", token=token, exists=mcpserver.has_token(data_dir), error=error,
                               share=settings().get("share_names_with_claude", False)), status

    @app.route("/mcp-token", methods=["GET", "POST"])
    def mcp_token():
        if request.method == "GET":
            return connect_page()
        key = check_pin(request.form.get("pin", ""))
        if key is None:
            return connect_page(error="Wrong PIN, so no token was made.", status=401)
        token = mcpserver.new_token(data_dir)
        wrap_token(data_dir, key, token)  # Claude's tools can open the data with this token
        return connect_page(token=token)

    @app.post("/mcp-token/delete")
    def mcp_token_delete():
        mcpserver.delete_token(data_dir)
        drop_token(data_dir)
        return redirect("../mcp-token")

    @app.post("/mcp-token/share")
    def mcp_token_share():
        save_settings(share_names_with_claude=request.form.get("share") == "on")
        return redirect("../mcp-token")

    @app.get("/download/<path:name>")
    def download(name: str):
        if not FILLED_RE.fullmatch(name):
            abort(404)
        path = filled_dir / name
        if not path.is_file():
            abort(404)
        try:
            data = current_sealer().open(path.read_bytes(), f"filled/{name}")
        except ValueError:
            abort(404)
        return send_file(BytesIO(data), as_attachment=True, download_name=name, mimetype="application/pdf")

    @app.post("/track")
    def track():
        try:
            paid_on = date.fromisoformat(request.form.get("paid_on", "").strip())
            deadline = claim_deadline(paid_on)
        except (ValueError, OverflowError):  # not a date, or one with no deadline after it
            abort(400)
        benefit = re.sub(r"[^a-z0-9]", "", request.form.get("benefit_id", "sv4").lower())[:20] or "sv4"
        tracker.add(benefit, paid_on, deadline)
        return redirect("./?tracked=1")

    @app.post("/track/<int:rid>/delete")
    def track_delete(rid: int):
        tracker.delete(rid)
        return redirect("../../")

    app.extensions["kela"] = {"vault": vault, "profiles": profiles, "store": store, "tracker": tracker, "jobs": jobs}
    return app


def create_app_from_env() -> Flask:
    """Entry point for gunicorn in the add-on: data dir from KELA_DATA_DIR."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return create_app(Path(os.environ.get("KELA_DATA_DIR", "./data")))


def main() -> None:
    data_dir = Path(os.environ.get("KELA_DATA_DIR", "./data"))
    host = os.environ.get("KELA_HOST", "127.0.0.1")
    create_app(data_dir).run(host=host, port=8099)
