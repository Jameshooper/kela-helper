# Encrypted data and Koti-style app: implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Encrypt every personal file Kela helper writes, unlocked only by the PIN, a recovery code or the Claude token. Add a `custom_components/kela` integration that gives a "Kela" sidebar page and a home-screen icon, the way Koti does.

**Architecture:** A random 32-byte data key is wrapped in `keys.json` and held only in worker memory (`Vault`). Each store gets a `sealer` callable that returns the current `Sealer` (AES-256-GCM, `KH1` file format). The app sets it per request from the vault, or for `/mcp` from the token. Background reads capture it at start. A migration seals existing files on the first unlock. The integration registers a `panel_custom` web component that opens the add-on's ingress page in a frame, copying Koti's Food-tab code.

**Tech Stack:** Python 3.12, Flask, sqlite3, `cryptography` (AESGCM, HKDF), hashlib.scrypt, Home Assistant custom integration (panel_custom, config flow), vanilla JS web component, pytest, pytest-homeassistant-custom-component (separate venv).

**Spec:** `docs/superpowers/specs/2026-12-20-encryption-and-koti-style-design.md`

## Global Constraints

- Branch `claude/encryption-koti-1797740713`; commit after each task; never commit a model name.
- Sealed file format: `b"KH1"` + 12-byte nonce + AESGCM ciphertext (tag included), AAD `b"KH1"`.
- Data key: 32 random bytes (`secrets.token_bytes(32)`), never logged, never in the session cookie, never written unwrapped.
- PIN and recovery wrap keys: `hashlib.scrypt(secret, salt=16 random bytes, n=2**15, r=8, p=1, maxmem=64*1024*1024, dklen=32)`. The salt is separate from `pin.json`'s salt.
- Token wrap key: HKDF-SHA256(token, salt=16 random bytes, info=b"kela-token-wrap", length=32). The token is high-entropy, so scrypt is not needed.
- Recovery code: 24 characters from `ABCDEFGHJKLMNPQRSTUVWXYZ23456789`, shown as 6 groups of 4 joined by `-`. Input is normalised by upper-casing and dropping spaces and dashes.
- Idle lock: 900 seconds without a browser request.
- Not encrypted: `forms/` cache, forms index, `pin.json`, `keys.json`, `secret_key`, `mcp_token.sha256`.
- Temp folders for reads and fills go under `/dev/shm` when it exists and is writable, else the system temp dir. They are deleted when the read or fill ends.
- Add-on version becomes `0.3.0`. After any change to `kelahelper/` or `addon/`, run `addon/build.sh dist/kela_helper`.
- Integration: domain `kela`, panel path `kela`, web component `kela-panel`, static URL `/kela_static`, icon `mdi:file-document-edit`, `require_admin=True`, localStorage marker `kela-app`.
- Copy: unlock-page link "Forgot PIN?"; missing-key error "Your saved data is encrypted, but its key file (keys.json) is missing, so it cannot be opened. Restore keys.json from a backup."; token-wrap error "Kela helper's data is locked for Claude. Make a new token on the Connect page."

## Review Focus

1. **An idle lock or another session's lock while a background read runs.** The read still finishes and its result can be saved. The worker holds the sealer it got at start. Test: Task 6 `test_read_finishes_after_vault_locks`.
2. **The add-on stops halfway through the migration.** The next unlock finishes the job with no data lost and none sealed twice. The sqlite conversion is one transaction. Test: Task 7 `test_migration_resumes_after_partial_run`.
3. **An old cookie after an idle lock or restart.** If someone else unlocks, the old cookie must still be refused, because the session's epoch must match the vault's. Test: Task 8 `test_old_cookie_refused_after_relock`.
4. **Repeated wrong recovery codes.** They count toward the same 5-try, 15-minute lockout as the PIN, and the error text matches the PIN's. Test: Task 8 `test_wrong_recovery_codes_lock_out`.
5. **A Claude token made before the update** (it has no wrap in `keys.json`). `find_forms` still works; tools that need data return the token-wrap error. Test: Task 9 `test_old_token_without_wrap_gets_clear_error`.

---

### Task 1: Sealer and in-memory vault

**Files:**
- Create: `kelahelper/vault.py`
- Modify: `pyproject.toml` (add `"cryptography"` to dependencies; version `0.3.0`)
- Test: `tests/test_vault.py`

**Interfaces:**
- Produces:
  - `MAGIC = b"KH1"`
  - `class Locked(ValueError)`
  - `class Sealer(key: bytes)` with `.seal(data: bytes) -> bytes` and `.open(blob: bytes) -> bytes`. `open` raises `ValueError` on a bad tag or a missing magic.
  - `is_sealed(blob: bytes) -> bool`
  - `ram_tmpdir() -> tempfile.TemporaryDirectory`
  - `class Vault(idle: float = 900, clock: Callable[[], float] = time.monotonic)` with:
    - `.open(key: bytes) -> str`: returns a new epoch from `secrets.token_hex(16)`;
    - `.sealer(epoch: str | None) -> Sealer | None`: checks the epoch and the idle time, then touches;
    - `.current() -> Sealer | None`: no epoch check and no touch; used by tests and by the migration right after unlock;
    - `.key() -> bytes | None`: the raw key, used only to re-wrap it in `/mcp-token` and `/recovery-code`;
    - `.lock() -> None`;
    - `.unlocked() -> bool`.
  - The vault uses a `threading.Lock` around the key, epoch and last-touch values.

- [ ] **Step 1: Write failing tests**

```python
def test_seal_round_trip_and_format():
    s = Sealer(bytes(32)); blob = s.seal(b"hello")
    assert blob[:3] == b"KH1" and b"hello" not in blob and s.open(blob) == b"hello"
    assert s.seal(b"hello") != blob  # random nonce

def test_open_rejects_tamper_and_wrong_key():
    blob = bytearray(Sealer(bytes(32)).seal(b"x")); blob[-1] ^= 1
    with pytest.raises(ValueError): Sealer(bytes(32)).open(bytes(blob))
    with pytest.raises(ValueError): Sealer(b"\1" * 32).open(Sealer(bytes(32)).seal(b"x"))
    with pytest.raises(ValueError): Sealer(bytes(32)).open(b"plain")

def test_vault_idle_lock_and_epoch():
    t = [0.0]; v = Vault(idle=900, clock=lambda: t[0])
    e = v.open(bytes(32))
    assert v.sealer(e) is not None and v.sealer("other") is None
    t[0] = 899; assert v.sealer(e) is not None      # touched at 899
    t[0] = 899 + 901; assert v.sealer(e) is None and not v.unlocked()

def test_reopen_gives_new_epoch():
    v = Vault(); e1 = v.open(bytes(32)); e2 = v.open(bytes(32))
    assert e1 != e2 and v.sealer(e1) is None

def test_ram_tmpdir_falls_back_without_dev_shm(monkeypatch):
    monkeypatch.setattr("kelahelper.vault.RAM_DIR", "/nonexistent")
    with ram_tmpdir() as d: assert Path(d).is_dir()
```

- [ ] **Step 2: Run them and see them fail**

Run: `.venv/bin/pytest tests/test_vault.py -q`
Expected: ImportError for `kelahelper.vault`.

- [ ] **Step 3: Implement `kelahelper/vault.py`, then install the dependency**

Use `RAM_DIR = "/dev/shm"`. `ram_tmpdir` uses it only if `os.path.isdir(RAM_DIR) and os.access(RAM_DIR, os.W_OK)`. Install with `.venv/bin/pip install -e .`.

- [ ] **Step 4: Run them and see them pass**

Run: `.venv/bin/pytest tests/test_vault.py -q`. Expected: 5 passed.

- [ ] **Step 5: Commit**: `git commit -m "Add sealer and in-memory vault for encrypted data"`

---

### Task 2: Wrapped keys, recovery codes and the shared lockout

**Files:**
- Create: `kelahelper/keys.py`
- Modify: `kelahelper/auth.py`
- Test: `tests/test_keys.py`, `tests/test_auth.py`

**Interfaces:**
- Consumes: `Sealer` (Task 1).
- Produces:
  - in `keys.py`, the wrap functions:
    - `keys_exist(data_dir) -> bool`
    - `create_keys(data_dir, pin: str) -> tuple[bytes, str]`: returns (data key, recovery code) and writes `keys.json` with `pin` and `recovery` entries.
    - `unwrap_pin(data_dir, pin) -> bytes | None`
    - `unwrap_recovery(data_dir, code) -> bytes | None`
    - `unwrap_token(data_dir, token) -> bytes | None`
    - `wrap_pin(data_dir, key, pin) -> None`
    - `new_recovery(data_dir, key) -> str`
    - `wrap_token(data_dir, key, token) -> None`
  - in `keys.py`, the code helpers:
    - `format_code(raw24: str) -> str`
    - `normalise_code(text: str) -> str`
  - `keys.json` shape: `{"version": 1, "pin": {"salt","nonce","ct"}, "recovery": {...}, "token": {...}}`, all hex. It is written with `write_private`.
  - in `auth.py`:
    - `locked_out(data_dir, now) -> bool`
    - `record_failure(data_dir, now) -> None`
    - `clear_failures(data_dir) -> None`
    - `verify_pin` now uses these three, with the same behaviour as before.

- [ ] **Step 1: Write failing tests**

```python
def test_create_and_unwrap_each_way(tmp_path):
    key, code = create_keys(tmp_path, "123456")
    assert len(key) == 32 and re.fullmatch(r"([A-HJ-NP-Z2-9]{4}-){5}[A-HJ-NP-Z2-9]{4}", code)
    assert unwrap_pin(tmp_path, "123456") == key and unwrap_pin(tmp_path, "654321") is None
    assert unwrap_recovery(tmp_path, code.lower().replace("-", " ")) == key
    assert unwrap_recovery(tmp_path, "A" * 24) is None
    wrap_token(tmp_path, key, "kh_abc"); assert unwrap_token(tmp_path, "kh_abc") == key
    assert unwrap_token(tmp_path, "kh_other") is None

def test_keys_file_holds_no_key_or_secret(tmp_path):
    key, code = create_keys(tmp_path, "123456"); raw = (tmp_path / "keys.json").read_bytes()
    for s in (key, key.hex().encode(), b"123456", normalise_code(code).encode()): assert s not in raw
    assert stat.S_IMODE((tmp_path / "keys.json").stat().st_mode) == 0o600

def test_rewrap_pin_and_new_recovery(tmp_path):
    key, old = create_keys(tmp_path, "123456")
    wrap_pin(tmp_path, key, "999999"); assert unwrap_pin(tmp_path, "123456") is None
    new = new_recovery(tmp_path, key); assert unwrap_recovery(tmp_path, old) is None
    assert unwrap_recovery(tmp_path, new) == key

def test_unwrap_token_without_entry(tmp_path):
    create_keys(tmp_path, "123456"); assert unwrap_token(tmp_path, "kh_x") is None
```

In `test_auth.py`: `test_record_failure_shares_pin_lockout`. Call `record_failure` five times, then `locked_out(..., now)` is True, and `verify_pin` with the right PIN returns False until `now + 15 min`.

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_keys.py tests/test_auth.py -q`

- [ ] **Step 3: Implement `keys.py` and refactor `auth.py`**

- [ ] **Step 4: Run them and see them pass**: same command; all pass.

- [ ] **Step 5: Commit**: `git commit -m "Wrap the data key with PIN, recovery code and Claude token"`

---

### Task 3: Sealed profiles

**Files:**
- Modify: `kelahelper/profiles.py`, `kelahelper/profile.py`
- Test: `tests/test_profiles.py`, `tests/test_profile.py`

**Interfaces:**
- Consumes: `Sealer`, `Locked` (Task 1).
- Produces:
  - `ProfileStore(data_dir, sealer: Callable[[], Sealer])`.
  - The init only makes the folder: it writes nothing and moves nothing (the old `profile.json` moves in Task 7).
  - `_read()` returns `{"me": "Me"}` while `index.json` is missing.
  - New methods: `load(pid) -> Profile` and `save(pid, profile) -> None`.
  - `profile.py` keeps `Profile` and adds `profile_from_json(data: bytes) -> Profile` and `profile_to_json(p) -> bytes`. Remove `load_profile` and `save_profile`; their callers move to `ProfileStore.load` and `ProfileStore.save`.

- [ ] **Step 1: Write failing tests.** Use a fixture `sealer = Sealer(bytes(32))` and `store = ProfileStore(tmp_path, lambda: sealer)`.

```python
def test_profiles_on_disk_are_sealed(tmp_path, store):
    pid = store.create("Anna Virtanen"); store.save(pid, Profile(first_name="Anna", iban="FI2112345600000785"))
    for f in (tmp_path / "profiles").iterdir():
        raw = f.read_bytes(); assert raw.startswith(b"KH1") and b"Anna" not in raw and b"FI21" not in raw
    assert store.load(pid).iban == "FI2112345600000785"

def test_new_store_writes_nothing(tmp_path, store):
    assert list((tmp_path / "profiles").iterdir()) == [] and store.list() == [("me", "Me")]

def test_locked_store_raises(tmp_path):
    def locked(): raise Locked("locked")
    s = ProfileStore(tmp_path, locked); s.create  # construct is fine
    with pytest.raises(Locked): s.create("Anna")

def test_load_missing_profile_is_empty(tmp_path, store):
    assert store.load("me") == Profile()
```

Change the existing profile tests to use `store.load` and `store.save`.

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_profiles.py tests/test_profile.py -q`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run them and see them pass**: same command.

- [ ] **Step 5: Commit**: `git commit -m "Seal profiles on disk"`

---

### Task 4: Sealed applications database

**Files:**
- Modify: `kelahelper/applications.py`
- Test: `tests/test_applications.py`

**Interfaces:**
- Consumes: `Sealer` (Task 1).
- Produces:
  - `ApplicationStore(db_path, originals_dir, sealer: Callable[[], Sealer])`.
  - Schema: `CREATE TABLE IF NOT EXISTS records (id INTEGER PRIMARY KEY AUTOINCREMENT, blob BLOB NOT NULL)`, with `PRAGMA secure_delete=ON` on every connection.
  - The blob is the sealed JSON of every `Application` attribute except `id` and `originals`.
  - Public methods keep their signatures: `add`, `get`, `list_for`, `latest_for`, `update`, `delete`, `delete_for_profile`. `list_for` decrypts every row and filters and sorts in Python with the same order as before.
  - `add(..., originals: list[Path] | None)` copies already-sealed files byte for byte into `originals/<id>/page-N<ext>`.
  - `original_path` is replaced by `original_bytes(app_id, name) -> bytes | None`, which returns decrypted bytes.
  - `insert_with_id(app_id, app: Application) -> None` is for the migration.

- [ ] **Step 1: Write failing tests**

```python
def test_db_holds_no_plaintext(tmp_path, store):
    store.add("me", "SV4", "1", "fi", "2026-01-02", [Field("a", "Henkilötunnus", "text", 1, "010190-123A")], "2026-12-20T10:00:00")
    raw = (tmp_path / "applications.db").read_bytes()
    assert b"010190-123A" not in raw and b"SV4" not in raw and b"me" not in raw.replace(b"records", b"")

def test_originals_copied_sealed_and_read_back(tmp_path, store):
    src = tmp_path / "in-1.jpg"; src.write_bytes(SEALER.seal(b"\xff\xd8photo"))
    i = store.add("me", "SV4", "1", "fi", "", [], "t", originals=[src])
    on_disk = (tmp_path / "originals" / str(i) / "page-1.jpg").read_bytes()
    assert on_disk.startswith(b"KH1") and store.original_bytes(i, "page-1.jpg") == b"\xff\xd8photo"
    assert store.original_bytes(i, "../applications.db") is None
```

Change the existing tests that call `original_path` to call `original_bytes`. Keep the ordering, update and delete tests as they are.

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_applications.py -q`

- [ ] **Step 3: Implement**

- [ ] **Step 4: Run them and see them pass**: same command.

- [ ] **Step 5: Commit**: `git commit -m "Seal stored applications and kept originals"`

---

### Task 5: Sealed deadlines tracker

**Files:**
- Modify: `kelahelper/tracker.py`
- Test: `tests/test_tracker.py`

**Interfaces:**
- Produces:
  - `Tracker(db_path, sealer: Callable[[], Sealer])`.
  - Table: `CREATE TABLE IF NOT EXISTS entries (id INTEGER PRIMARY KEY AUTOINCREMENT, blob BLOB NOT NULL)`. The blob is sealed JSON `{"benefit_id", "submitted_on", "deadline"}`.
  - `due_soon` decrypts and filters in Python, with the same result as before.
  - `insert_with_id(row_id, benefit_id, submitted_on: str, deadline: str | None)` is for the migration.

- [ ] **Step 1: Write a failing test.** In `test_tracker_rows_are_sealed`, add a row and check that the raw db bytes contain no `b"sv4"` and no ISO date. Keep the existing `due_soon` tests, now with a sealer.
- [ ] **Step 2: Run it and see it fail**: `.venv/bin/pytest tests/test_tracker.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run it and see it pass.**
- [ ] **Step 5: Commit**: `git commit -m "Seal tracker rows"`

---

### Task 6: Sealed uploads, and reads in RAM

**Files:**
- Modify: `kelahelper/jobs.py`, `kelahelper/reader.py` (both `tempfile.TemporaryDirectory()` calls become `ram_tmpdir()`)
- Test: `tests/test_jobs.py`

**Interfaces:**
- Consumes: `Sealer`, `ram_tmpdir` (Task 1).
- Produces:
  - `ScanJobs(root, run, sealer: Callable[[], Sealer], background=True)`.
  - `start` calls `self.sealer()` once and passes that `Sealer` to the worker thread. It writes `in-N.ext` and `job.json` sealed.
  - The worker decrypts the inputs into a `ram_tmpdir()`, calls `run(plain_paths, hint)`, deletes the folder, then writes the sealed result.
  - `get` and `cleanup` read with `self.sealer()`. A `job.json` that does not open counts as unreadable, the same as now.
  - `Job.files` stays the list of sealed paths, which Task 4's `add` copies.
  - Remove the unused `set_profile` (a deferred minor).

- [ ] **Step 1: Write failing tests**

```python
def test_job_files_sealed_and_reader_sees_plain(tmp_path):
    seen = {}
    def run(files, hint): seen["bytes"] = files[0].read_bytes(); seen["dir"] = files[0].parent; return ReadResult.empty()
    jobs = ScanJobs(tmp_path / "jobs", run, lambda: SEALER, background=False)
    jid = jobs.start("me", [("a.jpg", b"\xff\xd8secret")], keep=True)
    assert seen["bytes"] == b"\xff\xd8secret" and not seen["dir"].exists()
    for f in (tmp_path / "jobs" / jid).iterdir(): assert f.read_bytes().startswith(b"KH1")
    assert jobs.get(jid).status == "done"

def test_read_finishes_after_vault_locks(tmp_path):
    vault = Vault(); epoch = vault.open(bytes(32)); gate = threading.Event()
    def run(files, hint): gate.wait(5); return ReadResult.empty()
    jobs = ScanJobs(tmp_path / "jobs", run, lambda: vault.sealer(epoch) or _raise_locked(), background=True)
    jid = jobs.start("me", [("a.jpg", b"\xff\xd8x")], keep=False)
    vault.lock(); gate.set(); time.sleep(0.5)
    vault2_epoch = vault.open(bytes(32)); epoch = vault2_epoch
    assert jobs.get(jid).status == "done"
```

If `ReadResult` has no `empty()`, use the constructor the existing job tests use.

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_jobs.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass**: run `tests/test_jobs.py` and `tests/test_reader.py`.
- [ ] **Step 5: Commit**: `git commit -m "Seal pending uploads and read them in RAM"`

---

### Task 7: Migration of existing data

**Files:**
- Create: `kelahelper/migrate.py`
- Test: `tests/test_migrate.py`

**Interfaces:**
- Consumes:
  - `Sealer`, `is_sealed` (Task 1)
  - `ApplicationStore.insert_with_id` (Task 4)
  - `Tracker.insert_with_id` (Task 5)
- Produces:
  - `sealed_data_exists(data_dir) -> bool`. It is True if any file under `profiles/`, `originals/`, `jobs/` or `filled/` starts with `KH1`, or `applications.db` has a non-empty `records` table, or `tracker.db` has a non-empty `entries` table.
  - `encrypt_existing(data_dir, sealer) -> int`, which returns the number of items sealed:
    1. Move the legacy `data_dir/profile.json` to `profiles/me.json` when `profiles/me.json` is missing.
    2. For every regular file in `profiles/`, `originals/**`, `jobs/**` and `filled/` that does not start with `KH1`, replace it with `write_private(path, sealer.seal(bytes))`.
    3. If `applications.db` has the old `applications` table, then in one transaction: read every old row with its fields, insert each as a sealed record with the same id, and drop `application_fields` and `applications`. Then run `VACUUM`.
    4. If `tracker.db` has the old `submissions` table, do the same into `entries`, keeping the ids, then `VACUUM`.
  - It is idempotent: running it again returns 0.

- [ ] **Step 1: Write failing tests.** Build a pre-0.3 data dir with the old code paths' formats, written directly as plaintext JSON and the old sqlite schema with one application, two fields and one tracker row.

```python
def test_migration_seals_everything_and_keeps_data(tmp_path, old_data):
    n = encrypt_existing(tmp_path, SEALER); assert n > 0
    for f in tmp_path.rglob("*"):
        if f.is_file() and f.name not in {"pin.json", "secret_key", "keys.json", "mcp_token.sha256"} and "forms" not in f.parts:
            assert b"010190-123A" not in f.read_bytes() and b"Anna" not in f.read_bytes()
    store = ApplicationStore(tmp_path / "applications.db", tmp_path / "originals", lambda: SEALER)
    a = store.get(old_data.app_id); assert a.fields[0].value == "010190-123A" and a.originals == ["page-1.jpg"]
    assert ProfileStore(tmp_path, lambda: SEALER).load("me").first_name == "Anna"
    assert encrypt_existing(tmp_path, SEALER) == 0

def test_migration_resumes_after_partial_run(tmp_path, old_data):
    (tmp_path / "profiles" / "me.json").write_bytes(SEALER.seal((tmp_path / "profiles" / "me.json").read_bytes()))
    encrypt_existing(tmp_path, SEALER)
    assert ProfileStore(tmp_path, lambda: SEALER).load("me").first_name == "Anna"  # not sealed twice

def test_sealed_data_exists(tmp_path, old_data):
    assert not sealed_data_exists(tmp_path); encrypt_existing(tmp_path, SEALER); assert sealed_data_exists(tmp_path)
```

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_migrate.py -q`
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and see them pass.**
- [ ] **Step 5: Commit**: `git commit -m "Migrate existing data to sealed files"`

---

### Task 8: App: unlock, setup, recovery, idle lock

**Files:**
- Modify: `kelahelper/app.py`, `kelahelper/templates/unlock.html`, `kelahelper/templates/mcp_token.html`, `tests/conftest.py`, and every test that built stores or read profile files directly.
- Create: `kelahelper/templates/recovery_code.html`, `kelahelper/templates/forgot_pin.html`
- Test: `tests/test_unlock.py`

**Interfaces:**
- Consumes: Tasks 1–7.
- Produces:
  - `create_app(..., clock: Callable[[], float] = time.monotonic)` builds `Vault(clock=clock)`.
  - `app.extensions["kela"] = {"vault", "profiles", "store", "tracker", "jobs"}`.
  - `current_sealer()` returns `g.sealer` or raises `Locked`. It is passed to every store.
  - Gate: open endpoints are `unlock`, `setup_pin`, `forgot_pin`, `manifest`, `static`, `mcp_endpoint`. Otherwise it requires a PIN to be set, then `vault.sealer(session.get("epoch"))`. If that is None, it clears the session and redirects to `unlock`. If not, it sets `g.sealer`.
  - `unlock` POST, in order:
    1. `verify_pin` fails: show the existing error, 401.
    2. `keys_exist` is False and `sealed_data_exists` is True: show the missing-key error, 500.
    3. `keys_exist` is False: `create_keys`, open the vault, `encrypt_existing`, then render `recovery_code.html` with the code.
    4. Otherwise: `unwrap_pin`, open the vault, `encrypt_existing` (finishes a half-done run), redirect to `./`.
  - Setting `session["epoch"]` replaces `session["unlocked"]`.
  - `setup_pin` POST: `set_pin`, `create_keys`, open the vault, render the recovery page.
  - `/forgot-pin` (GET and POST: `code`, `pin`, `pin2`):
    1. `locked_out`: show the same lockout error as the PIN, 401.
    2. `unwrap_recovery` gives None: `record_failure`, show that error, 401.
    3. The PINs don't match or `set_pin` raises: 400.
    4. Otherwise: `set_pin`, `wrap_pin`, `clear_failures`, open the vault, redirect to `./`.
  - `/recovery-code` POST (gated): `new_recovery`, render the recovery page.
  - The Connect page has a "Make a new recovery code" button.
  - The recovery page shows the code once and says "Write this down and keep it somewhere safe. It is the only way back in if you forget your PIN." It has a "Continue" link to `./`.
  - `conftest.make_client` unlocks as before, so tests that need the key use `app.extensions["kela"]`.

- [ ] **Step 1: Write failing tests in `tests/test_unlock.py`**

```python
def test_setup_shows_recovery_code_and_unlocks(tmp_path): ...
    # POST setup-pin → 200, page has a code matching the format; GET / → 200; keys.json exists

def test_first_unlock_after_update_migrates_and_shows_code(tmp_path, old_data): ...
    # pin.json + old plaintext data, no keys.json → POST unlock shows code; profile files start KH1; profile page shows Anna

def test_missing_keys_with_sealed_data_refuses(tmp_path): ...
    # after setup, delete keys.json, new client POST unlock → 500 with the missing-key copy; files untouched

def test_idle_lock_needs_pin_again(tmp_path): ...
    # clock t; unlock; t += 901; GET profile → redirect to unlock

def test_old_cookie_refused_after_relock(tmp_path): ...
    # client A unlocks; vault.lock(); client B unlocks; client A GET profile → redirect to unlock

def test_forgot_pin_with_recovery_code(tmp_path): ...
    # new PIN works, old PIN fails, data still readable

def test_wrong_recovery_codes_lock_out(tmp_path): ...
    # 5 wrong codes → the right code is also refused for 15 minutes (now + 16 min works)

def test_new_recovery_code_replaces_old(tmp_path): ...

def test_no_plaintext_after_using_the_app(tmp_path): ...
    # create profile with an IBAN, track a deadline, save an application; grep every file under data/
    # except the not-encrypted list for the IBAN and person name → none
```

- [ ] **Step 2: Run them and see them fail**: `.venv/bin/pytest tests/test_unlock.py -q`
- [ ] **Step 3: Implement the app wiring and templates.** Change the routes that used `load_profile(active_path())` and `save_profile` to `profiles.load(active_id())` and `profiles.save(active_id(), ...)`. Add a "Forgot PIN?" link to `forgot-pin` on the unlock page.
- [ ] **Step 4: Run the whole suite and fix the tests that read the disk directly**

Run: `.venv/bin/pytest -q`. Expected: all pass. The earlier count was 281 passed and 4 skipped, plus the new tests. Rewrite any test that read profile JSON, the db or the filled folder directly to go through `app.extensions["kela"]` stores, or through `Sealer(...)` from `vault.current()`.

- [ ] **Step 5: Commit**: `git commit -m "Unlock the data key with the PIN; recovery code and idle lock"`

---

### Task 9: Sealed filled PDFs, downloads and the Claude token

**Files:**
- Modify: `kelahelper/app.py`, `kelahelper/mcpserver.py`
- Test: `tests/test_app.py`, `tests/test_mcp.py`, `tests/test_applications_routes.py`

**Interfaces:**
- Consumes: Tasks 1, 2, 8.
- Produces:
  - Filling (in `prepare_sv4`, `form_fill` and `prepare_for`): fill into `ram_tmpdir()/out.pdf`, then `write_private(filled_dir/name, sealer.seal(bytes))`.
  - `/download/<name>` and `/applications/<id>/original/<name>`: open the bytes and send them with `send_file(BytesIO(...), as_attachment=True, download_name=name)`. Keep the 404 for names with a path or a bad extension.
  - `mcp_token` POST: `token = new_token(...)`, then `wrap_token(data_dir, vault.key(), token)`. `Sealer` exposes no key, so the route uses the key bytes that the vault returns through a new `Vault.key() -> bytes | None`, used only here and in `/recovery-code`.
  - `/mcp`: after `token_ok`, `g.sealer = Sealer(k)` if `unwrap_token` returns a key `k`. Otherwise `g.sealer` stays unset, and the tools that need data raise `Locked` with the token-wrap copy.
  - `mcpserver.handle` already turns a `ValueError` into an `isError` result.

- [ ] **Step 1: Write failing tests**

```python
def test_filled_pdf_sealed_on_disk_and_downloads_plain(tmp_path, blank_form): ...
    # fill a form; the file in data/filled starts KH1; GET download/<name> starts b"%PDF"

def test_original_download_is_plain(tmp_path): ...

def test_mcp_tools_work_with_new_token_while_app_is_locked(tmp_path): ...
    # make token in app; vault.lock(); POST /mcp list_profiles with token → profile names

def test_old_token_without_wrap_gets_clear_error(tmp_path): ...
    # mcpserver.new_token directly (no wrap); find_forms ok; list_profiles → isError with the token-wrap copy
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite**: `.venv/bin/pytest -q`; all pass.
- [ ] **Step 5: Commit**: `git commit -m "Seal filled PDFs; Claude token unlocks data per request"`

---

### Task 10: Add-on packaging

**Files:**
- Modify:
  - `addon/config.yaml` (version `"0.3.0"`)
  - `addon/README.md`: a section on encryption: what is encrypted, the recovery code, the idle lock, "keep keys.json with your backups", and turning off "Show in sidebar" once the integration is installed.
  - `kelahelper/mcpserver.py` (serverInfo version `"0.3"`)
- Rebuild: `dist/kela_helper`
- Test: `tests/test_addon_config.py`, `tests/test_packaging.py`

- [ ] **Step 1: Write a failing test**: `test_cryptography_is_a_dependency`, which checks that `"cryptography"` is in the pyproject dependencies, and that config.yaml's version is `0.3.0`.
- [ ] **Step 2: Run it and see it fail.**
- [ ] **Step 3: Change the files, then run `addon/build.sh dist/kela_helper`.**
- [ ] **Step 4: Test and build the image**: run `.venv/bin/pytest -q`. Then build the image if docker is available: `docker build dist/kela_helper`. If it isn't, run `pip install --dry-run cryptography --platform manylinux2014_aarch64 --only-binary=:all:` to confirm an aarch64 wheel exists.
- [ ] **Step 5: Commit**: `git commit -m "Add-on 0.3.0: encrypted data"`

---

### Task 11: Koti-style integration `custom_components/kela`

**Files:**
- Create:
  - `custom_components/kela/__init__.py`
  - `custom_components/kela/const.py`
  - `custom_components/kela/manifest.json`
  - `custom_components/kela/config_flow.py`
  - `custom_components/kela/panel.py`
  - `custom_components/kela/strings.json`
  - `custom_components/kela/translations/en.json`
  - `custom_components/kela/brand/icon.png` (a copy of `kelahelper/static/icon-192.png`)
  - `custom_components/kela/www/kela-panel.js`
  - `custom_components/kela/www/app.html`
  - `custom_components/kela/www/app-launch.js`
  - `custom_components/kela/www/app.webmanifest`
  - `custom_components/kela/www/apple-touch-icon.png` (180 px, resized from icon-512)
  - `custom_components/kela/www/icon-512.png`
  - `hacs.json`
  - `tests_ha/conftest.py`, `tests_ha/test_config_flow.py`, `tests_ha/test_panel.py`, `tests_ha/pytest.ini`
  - `requirements_test_ha.txt` (`pytest-homeassistant-custom-component`)
- Modify: `README.md` (install the integration: by hand or as a HACS custom repository; turn off the add-on's "Show in sidebar"; add the iPhone icon from `/kela_static/app.html`)

**Interfaces:**
- `const.py`:
  - `DOMAIN = "kela"`, `CONF_ADDON = "addon"`, `DEFAULT_ADDON = "local_kela_helper"`
  - `PANEL_PATH = "kela"`, `PANEL_TITLE = "Kela"`, `PANEL_ICON = "mdi:file-document-edit"`
  - `COMPONENT = "kela-panel"`, `STATIC_URL = "/kela_static"`
  - `SLUG_RE = r"^[a-z0-9_]{1,64}$"`
- `manifest.json`: `domain kela`, `name "Kela helper"`, `config_flow true`, `single_config_entry true`, `dependencies ["http", "frontend", "panel_custom"]`, `version "0.1.0"`, `iot_class "local_polling"`, `codeowners ["@jameshooper"]`.
- `config_flow.py`, one `user` step with field `addon`:
  - The default is the first installed add-on slug ending in `kela_helper`, from `homeassistant.components.hassio.get_addons_info(hass)`, wrapped in `try/except`. If none is found, the default is `DEFAULT_ADDON`.
  - A value not matching `SLUG_RE` gives the error `bad_slug`.
  - The entry title is "Kela helper" and the data is `{addon: slug}`.
  - An options flow changes the same field.
- `panel.py`, Koti's `async_register_panel` and `async_remove_panel` with these changes:
  - `require_admin=True`
  - `config={"addon": slug}`
  - `module_url=f"{STATIC_URL}/kela-panel.js?v={version}"`
  - `add_extra_js_url` for `app-launch.js`
  - the static path is registered once
- `kela-panel.js` (custom element `kela-panel`, properties `hass`, `narrow` and `panel`):
  - Show `<ha-menu-button>` (`.hass`, `.narrow`) and the title "Kela" in a top bar.
  - If `!hass.user.is_admin`, show "Only Home Assistant admins can open Kela helper." and nothing more.
  - Otherwise follow Koti's Food tab:
    - `callWS({type:"supervisor/api", endpoint:`/addons/${slug}/info`, method:"get"})`;
    - if the state isn't `started`, show "The Kela helper add-on is not running. Start it in Settings → Add-ons.";
    - require that `ingress_url` starts with `/api/hassio_ingress/`, otherwise show an error;
    - POST `/ingress/session` and set the cookie `ingress_session=<s>;path=/api/hassio_ingress/;SameSite=Strict;Secure`;
    - every 60 s, POST `/ingress/validate_session` with `{session}`, and on failure make a new session;
    - show an `<iframe>` with `src=ingress_url` that fills the rest of the view (`height: calc(100vh - var(--header-height))`, no border).
  - The slug comes from `panel.config.addon` and must match `/^[a-z0-9_]{1,64}$/`.
  - Clear the interval in `disconnectedCallback`.
- `app.html` and `app-launch.js`: Koti's files with `koti` replaced by `kela`, `/koti` by `/kela`, the title "Kela", and the marker `kela-app`. `app.html` also removes `koti-app`, so only one home-screen app redirects when storage is shared (see the note below).
- `app.webmanifest`: `name` and `short_name` "Kela", `start_url "/kela_static/app.html"`, the icons above.
- `hacs.json`: `{"name": "Kela helper", "render_readme": true}`.

- [ ] **Step 1: Set up the HA test venv**

Run: `python3.12 -m venv .venv-ha && .venv-ha/bin/pip install -r requirements_test_ha.txt`. If `python3.12` is missing, use the newest python3 that pytest-homeassistant-custom-component supports. Add `.venv-ha/` to `.gitignore`. Write `tests_ha/pytest.ini` with `[pytest]`, `asyncio_mode = auto`, `pythonpath = ..` and `testpaths = .`.

- [ ] **Step 2: Write failing tests.** Copy Koti's `conftest.py` fixtures `auto_enable_custom_integrations` and `frontend`, plus an `entry` with `data={"addon": "local_kela_helper"}`.

```python
async def test_panel_registered_admin_only(hass, entry, frontend):
    add, _ = frontend; await setup(hass, entry); kw = add.await_args.kwargs
    assert kw["frontend_url_path"] == "kela" and kw["webcomponent_name"] == "kela-panel"
    assert kw["module_url"].startswith("/kela_static/kela-panel.js?v=") and kw["require_admin"] is True
    assert kw["config"] == {"addon": "local_kela_helper"} and kw["sidebar_icon"] == "mdi:file-document-edit"

async def test_unload_removes_panel(hass, entry, frontend): ...

async def test_flow_defaults_to_found_addon(hass):
    with patch("custom_components.kela.config_flow.get_addons_info", return_value={"abc123_kela_helper": {}}):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    # default of the addon field is "abc123_kela_helper"

async def test_flow_rejects_bad_slug(hass): ...   # "x;y" → errors {"addon": "bad_slug"}

async def test_flow_creates_entry(hass): ...

def test_script_only_asks_supervisor_for_the_addon():
    js = (WWW / "kela-panel.js").read_text()
    assert set(re.findall(r'type:\s*"([a-z_/]+)"', js)) == {"supervisor/api"}
    assert "/ingress/session" in js and "/ingress/validate_session" in js and "SameSite=Strict;Secure" in js
    assert "/api/hassio_ingress/" in js and "is_admin" in js

def test_launch_script_uses_kela_marker_and_page():
    js = (WWW / "app-launch.js").read_text()
    assert '"/kela"' in js and '"kela-app"' in js and "koti" not in js
```

- [ ] **Step 3: Run them and see them fail**: `cd tests_ha && ../.venv-ha/bin/pytest -q`

- [ ] **Step 4: Implement the integration files and README section**

- [ ] **Step 5: Run them and see them pass**: `cd tests_ha && ../.venv-ha/bin/pytest -q` (all pass), then `.venv/bin/pytest -q` (main suite still green).

- [ ] **Step 6: Check `app.html` and the panel in a browser**

Run a Playwright check (iPhone 13) on `app.html`: it shows the Share → Add to Home Screen instructions. When `navigator.standalone` is faked, it sets `kela-app` and goes to `/kela`. Then load `kela-panel.js` on a stub page with a fake `hass`, where `callWS` returns `{state:"started", ingress_url:"/api/hassio_ingress/abc/"}` for `info` and `{session:"s"}` for the session. Check that an iframe with that src appears, and that the non-admin and stopped messages appear for those fakes. Save screenshots to the scratchpad.

- [ ] **Step 7: Commit**: `git commit -m "Add Kela sidebar page and home-screen app integration"`

---

### Task 12: Final check

- [ ] Run `.venv/bin/pytest -q` and `cd tests_ha && ../.venv-ha/bin/pytest -q`; both pass.
- [ ] Run the app on a temp data dir that holds pre-0.3 plaintext data (copy the Task 7 fixture). Unlock through the browser at iPhone size and screenshot:
  - the recovery-code page;
  - the unlock page with "Forgot PIN?";
  - the forgot-PIN page;
  - the Connect page with "Make a new recovery code".
- [ ] Grep the temp data dir for the fixture's name, ID code and IBAN; there are no hits outside the not-encrypted list.
- [ ] Rebuild `dist/kela_helper`, push the branch, and open a draft PR whose body follows the template headings, if the repo has a template.

---

**Known limitation (shown to the user, no task):** if an iPhone shares home-screen web-app storage between Koti and Kela, then signing in from the Koti app after opening Kela can land on Kela. Kela's `app.html` removes `koti-app` to keep the two apart, but Koti's `app.html` doesn't remove `kela-app`. The fix belongs in the Koti repo if it ever shows up.
