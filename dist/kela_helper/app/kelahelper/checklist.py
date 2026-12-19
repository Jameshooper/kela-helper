"""Turn a travel decision into plain steps for the final, manual part in OmaKela or by phone."""
from __future__ import annotations

from kelahelper.travel import Advice

SV67 = "Ask your healthcare provider for the SV 67 certificate (Todistus matkakorvausta varten)."


def build_checklist(advice: Advice, unfilled: list[str], forms: list[str], labels: dict[str, str] | None = None) -> list[str]:
    if advice.route == "not_reimbursed":
        return [" ".join(advice.notes) or "This trip is not reimbursed."]

    steps: list[str] = []
    if unfilled:
        names = [(labels or {}).get(u, u) for u in unfilled]
        steps.append("Fill these fields by hand in the form (they were not in your profile): " + ", ".join(names)
                     + ". Add them on the Profile page and they fill in automatically next time.")

    if advice.route == "book_taxi":
        if advice.needs_sv67:
            steps.append(SV67)
        steps.append("Book through the regional Kela taxi number, by 2 pm the day before the trip.")
        steps.append("Show your Kela card to the driver; you pay only the copayment (at most EUR 25 one way).")
        return steps

    if advice.route == "check_with_kela":
        steps.append(advice.notes[0] if advice.notes else "This case is on a boundary.")
        steps.append("Call Kela (www.kela.fi/call-kela) to confirm whether SV 67 is needed before you claim.")
        return steps

    if advice.needs_sv67:
        steps.append(SV67)
    for form in forms:
        steps.append(f"Open the filled {form} in Adobe Reader, check every field, add the trips and sign it.")
    steps.append("Log in to OmaKela (www.kela.fi/omakela), choose Tee hakemus, pick the travel reimbursement and send the claim.")
    if advice.needs_sv67:
        steps.append("Send the SV 67 certificate through OmaKela after the claim. A photo of a paper copy is fine.")
    steps.append("Claim within six months of the trip.")
    return steps
