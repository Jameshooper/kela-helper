from kelahelper.checklist import build_checklist
from kelahelper.travel import Advice


def text(steps: list[str]) -> str:
    return "\n".join(steps)


def test_taxi_checklist_says_book_by_phone_not_omakela():
    steps = build_checklist(Advice("book_taxi", True, []), [], [])
    t = text(steps)
    assert "Kela taxi number" in t and "SV 67" in t
    assert "Tee hakemus" not in t


def test_claim_checklist_names_tee_hakemus_and_attachments():
    steps = build_checklist(Advice("claim_omakela", True, []), [], ["SV 4"])
    t = text(steps)
    assert "Tee hakemus" in t and "SV 67" in t and "SV 4" in t


def test_unfilled_fields_listed_first():
    steps = build_checklist(Advice("claim_omakela", False, []), ["TX 1005"], ["SV 4"])
    assert "TX 1005" in steps[0]


def test_not_reimbursed_has_single_explanatory_step():
    steps = build_checklist(Advice("not_reimbursed", False, ["Travel is not reimbursed here."]), [], [])
    assert steps == ["Travel is not reimbursed here."]


def test_check_with_kela_says_to_call():
    steps = build_checklist(Advice("check_with_kela", False, ["Boundary case."]), [], [])
    assert "Kela" in text(steps) and len(steps) >= 2


def test_unfilled_fields_use_human_labels_and_point_to_profile():
    steps = build_checklist(Advice("claim_omakela", False, []), ["TX 1005", "TX 9999"], ["SV 4"],
                            labels={"TX 1005": "Bank account number"})
    assert "Bank account number" in steps[0] and "TX 1005" not in steps[0]
    assert "TX 9999" in steps[0] and "Profile" in steps[0]
