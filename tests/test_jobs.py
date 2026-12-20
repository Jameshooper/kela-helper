import json
import os
import stat
import threading
import time

import pytest

from kelahelper.applications import Field
from kelahelper.jobs import ScanJobs
from kelahelper.reader import ReadResult
from kelahelper.vault import Locked, Sealer, Vault

SEALER = Sealer(bytes(32))

JPG = b"\xff\xd8\xff\xe0photo"


def result():
    return ReadResult("SV4", "02.23", "fi", "", [Field("TX 1", "Henkilötunnus", "text", 1, "131052-308T")], {}, [])


def jobs(tmp_path, run=None, background=False):
    return ScanJobs(tmp_path / "jobs", run or (lambda files, hint: result()), lambda: SEALER, background=background)


def edit_meta(path, **changes):
    ctx = f"jobs/{path.parent.name}/job.json"
    data = json.loads(SEALER.open(path.read_bytes(), ctx))
    data.update(changes)
    path.write_bytes(SEALER.seal(json.dumps(data).encode(), ctx))


def test_job_runs_and_keeps_result(tmp_path):
    seen = {}

    def run(files, hint):
        seen["data"] = [f.read_bytes() for f in files]
        seen["suffixes"], seen["hint"] = [f.suffix for f in files], hint
        seen["dir"] = files[0].parent
        return result()

    j = jobs(tmp_path, run)
    jid = j.start("me", [("a.jpg", JPG), ("b.pdf", b"%PDF-1.4")], keep=True, form_hint=("SV4", "fi"))
    job = j.get(jid)
    assert job.status == "done" and job.result == result()
    assert job.profile_id == "me" and job.keep and job.form_hint == ("SV4", "fi")
    assert [p.suffix for p in job.files] == [".jpg", ".pdf"] == seen["suffixes"]
    assert seen["data"] == [JPG, b"%PDF-1.4"]  # the reader sees plain bytes...
    assert not seen["dir"].exists()  # ...in a temp folder removed after the read
    for f in (tmp_path / "jobs" / jid).iterdir():  # ...while everything on disk is sealed
        assert f.read_bytes().startswith(b"KH2")
    assert seen["hint"] == ("SV4", "fi")


def test_failed_run_is_reported_without_details(tmp_path):
    def run(files, hint):
        raise RuntimeError("secret path /data/x")

    job = (j := jobs(tmp_path, run)).get(j.start("me", [("a.jpg", JPG)], keep=False))
    assert job.status == "failed" and job.error == "Could not read the file." and job.result is None


def test_background_job_finishes(tmp_path):
    j = jobs(tmp_path, background=True)
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    for _ in range(40):
        if j.get(jid).status != "reading":
            break
        time.sleep(0.05)
    assert j.get(jid).status == "done"


def test_discard_removes_files(tmp_path):
    j = jobs(tmp_path)
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    j.discard(jid)
    assert j.get(jid) is None and not (tmp_path / "jobs" / jid).exists()


def test_cleanup_drops_old_jobs(tmp_path):
    j = jobs(tmp_path)
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    edit_meta(tmp_path / "jobs" / jid / "job.json", created=time.time() - 90000)
    j.cleanup()
    assert j.get(jid) is None


def test_new_job_replaces_same_persons_old_job(tmp_path):
    j = jobs(tmp_path)
    old = j.start("me", [("a.jpg", JPG)], keep=False)
    other = j.start("anna", [("a.jpg", JPG)], keep=False)
    new = j.start("me", [("a.jpg", JPG)], keep=False)
    assert j.get(old) is None and j.get(new) is not None and j.get(other) is not None


def test_get_rejects_bad_ids(tmp_path):
    j = jobs(tmp_path)
    assert j.get("../x") is None and j.get("") is None and j.get("0" * 32) is None


def test_job_files_are_private(tmp_path):
    j = jobs(tmp_path)
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    d = tmp_path / "jobs" / jid
    assert stat.S_IMODE(d.stat().st_mode) == 0o700
    for f in d.iterdir():
        assert stat.S_IMODE(f.stat().st_mode) == 0o600


def test_stale_reading_job_reports_failed(tmp_path):
    gate = threading.Event()
    j = jobs(tmp_path, background=True, run=lambda files, hint: gate.wait(5) and result())
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    edit_meta(tmp_path / "jobs" / jid / "job.json", created=time.time() - 700)
    job = j.get(jid)
    gate.set()  # free the single reader thread for the next test
    assert job.status == "failed" and job.error


def test_discard_for_profile(tmp_path):
    j = jobs(tmp_path)
    mine = j.start("me", [("a.jpg", JPG)], keep=False)
    other = j.start("anna", [("a.jpg", JPG)], keep=False)
    j.discard_for_profile("me")
    assert j.get(mine) is None and j.get(other) is not None


def test_read_finishes_after_vault_locks(tmp_path):
    vault = Vault()
    state = {"epoch": vault.open(bytes(32))}
    gate = threading.Event()

    def sealer():
        s = vault.sealer(state["epoch"])
        if s is None:
            raise Locked("locked")
        return s

    def run(files, hint):
        gate.wait(5)
        return result()

    j = ScanJobs(tmp_path / "jobs", run, sealer, background=True)
    jid = j.start("me", [("a.jpg", JPG)], keep=False)
    vault.lock()  # idle lock while the read runs
    gate.set()
    time.sleep(0.5)
    state["epoch"] = vault.open(bytes(32))  # the person unlocks again
    assert j.get(jid).status == "done"


def test_locked_jobs_cannot_start(tmp_path):
    def locked():
        raise Locked("locked")
    with pytest.raises(Locked):
        ScanJobs(tmp_path / "jobs", lambda f, h: result(), locked, background=False).start("me", [("a.jpg", JPG)], keep=False)


def test_start_up_while_locked_keeps_recent_jobs(tmp_path):
    jid = jobs(tmp_path).start("me", [("a.jpg", JPG)], keep=False)

    def locked():
        raise Locked("locked")
    ScanJobs(tmp_path / "jobs", lambda f, h: result(), locked)  # add-on restart: cleanup runs locked
    assert (tmp_path / "jobs" / jid).is_dir()
