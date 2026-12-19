"""Decide how a health-related trip is reimbursed. Rules come from kela.fi (see playbooks/travel_taxi.yaml)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal


DEDUCTIBLE_NOTE = (
    "You pay the first EUR 25 of each one-way trip yourself (EUR 300 a year at most). "
    "Claim even short, cheap trips: they still count toward the annual maximum."
)


@dataclass
class TripAnswers:
    mode: Literal["taxi", "own_car", "public"]
    provider: Literal["public", "private"]
    one_way_km: float
    treatment_kela_reimbursable: bool
    provider_orders_single_trip: bool
    after_the_fact: bool


@dataclass
class Advice:
    route: Literal["book_taxi", "claim_omakela", "claim_form_sv4", "not_reimbursed", "check_with_kela"]
    needs_sv67: bool
    notes: list[str] = field(default_factory=list)


def decide_travel(a: TripAnswers) -> Advice:
    if a.mode == "taxi" and a.after_the_fact:
        return Advice("not_reimbursed", False,
                      ["A taxi cannot be reimbursed after the trip; it must be booked through the Kela taxi number."])
    if a.provider == "private" and not a.treatment_kela_reimbursable:
        return Advice("not_reimbursed", False,
                      ["Travel to a private provider is only reimbursed when the treatment itself is reimbursed by Kela. Travel is not reimbursed here."])

    if a.mode == "taxi":
        return Advice("book_taxi", not a.provider_orders_single_trip, [
            "Book through the regional Kela taxi number; book by 2 pm the day before.",
            "You pay a copayment of at most EUR 25 per one-way trip.",
        ])

    if a.provider == "private":
        return Advice("claim_omakela", True,
                      ["Private provider: ask them for the SV 67 certificate and attach it.", DEDUCTIBLE_NOTE])

    if a.mode == "own_car":
        if a.one_way_km > 200:
            return Advice("claim_omakela", True, ["Over 200 km one way by own car: SV 67 is needed.", DEDUCTIBLE_NOTE])
        if a.one_way_km == 200:
            return Advice("check_with_kela", False,
                          ["Exactly 200 km one way is on the boundary; check with Kela whether SV 67 is needed.", DEDUCTIBLE_NOTE])
        return Advice("claim_omakela", False, ["Own car under 200 km one way: 0.33 EUR/km is paid on the part above the EUR 25 deductible, no SV 67.", DEDUCTIBLE_NOTE])

    return Advice("claim_omakela", False, ["Public transport: claim afterwards in OmaKela or on form SV 4.", DEDUCTIBLE_NOTE])
