"""Local applicant profile: stored as JSON on the machine, owner-only permissions."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path

from kelahelper.fsutil import write_private


@dataclass
class Profile:
    first_name: str = ""
    last_name: str = ""
    personal_id: str = ""
    phone: str = ""
    email: str = ""
    iban: str = ""
    address: str = ""

    @property
    def kela_name(self) -> str:
        """Kela forms ask for family name first."""
        if not (self.first_name and self.last_name):
            return ""  # never fill half a name
        return f"{self.last_name} {self.first_name}"


def profile_from_json(data: bytes) -> Profile:
    known = {f.name for f in fields(Profile)}
    return Profile(**{k: v for k, v in json.loads(data).items() if k in known})


def profile_to_json(profile: Profile) -> bytes:
    return json.dumps(asdict(profile), ensure_ascii=False, indent=2).encode("utf-8")


def load_profile(path: Path) -> Profile:
    path = Path(path)
    if not path.exists():
        return Profile()
    data = json.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Profile)}
    return Profile(**{k: v for k, v in data.items() if k in known})


def save_profile(profile: Profile, path: Path) -> None:
    text = json.dumps(asdict(profile), ensure_ascii=False, indent=2)
    write_private(Path(path), text.encode("utf-8"))
