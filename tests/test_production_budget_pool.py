from app.infrastructure.production_budget import budgets_from_provider_rows


def test_verified_provider_rows_form_an_additive_pool():
    rows = [
        {'id':'a','capabilities_json':'["text_generation"]','remaining':40,'metadata_json':'{"resource_pool":"text"}'},
        {'id':'b','capabilities_json':'["text_generation"]','remaining':60,'metadata_json':'{"resource_pool":"text"}'},
        {'id':'c','capabilities_json':'["text_generation"]','remaining':0,'metadata_json':'{"resource_pool":"text"}'},
    ]
    budgets=budgets_from_provider_rows(rows, capability='text_generation', units_per_short=2)
    assert sum(b.daily_units for b in budgets) == 100
    assert {b.pool for b in budgets} == {'text'}
