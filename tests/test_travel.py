from kelahelper.travel import TripAnswers, decide_travel


def trip(**kw) -> TripAnswers:
    base = dict(mode="own_car", provider="public", one_way_km=50.0,
                treatment_kela_reimbursable=True, provider_orders_single_trip=False,
                after_the_fact=False)
    base.update(kw)
    return TripAnswers(**base)


def test_taxi_before_trip_books_taxi_and_needs_sv67():
    a = decide_travel(trip(mode="taxi"))
    assert a.route == "book_taxi"
    assert a.needs_sv67 is True
    assert any("25" in n for n in a.notes)


def test_taxi_ordered_by_provider_needs_no_sv67():
    a = decide_travel(trip(mode="taxi", provider_orders_single_trip=True))
    assert a.route == "book_taxi"
    assert a.needs_sv67 is False


def test_taxi_after_the_fact_not_reimbursed():
    assert decide_travel(trip(mode="taxi", after_the_fact=True)).route == "not_reimbursed"


def test_own_car_150km_public_needs_no_sv67():
    a = decide_travel(trip(one_way_km=150))
    assert a.needs_sv67 is False
    assert a.route == "claim_omakela"


def test_own_car_250km_public_needs_sv67():
    assert decide_travel(trip(one_way_km=250)).needs_sv67 is True


def test_own_car_exactly_200km_says_check_with_kela():
    assert decide_travel(trip(one_way_km=200)).route == "check_with_kela"


def test_private_provider_not_reimbursable_is_not_reimbursed():
    a = decide_travel(trip(provider="private", treatment_kela_reimbursable=False))
    assert a.route == "not_reimbursed"
    assert any("not reimbursed" in n.lower() for n in a.notes)


def test_private_provider_reimbursable_needs_sv67():
    a = decide_travel(trip(mode="public", provider="private"))
    assert a.needs_sv67 is True
    assert a.route == "claim_omakela"


def test_claim_routes_state_the_25_euro_deductible_and_to_claim_small_trips():
    for kw in (dict(one_way_km=30), dict(one_way_km=250), dict(mode="public"), dict(mode="public", provider="private")):
        notes = " ".join(decide_travel(trip(**kw)).notes)
        assert "EUR 25" in notes and "EUR 300" in notes and "claim" in notes.lower(), kw
