from app.infrastructure.capacity import ResourceBudget, production_capacity

def test_same_pool_providers_are_additive():
    result = production_capacity([
        ResourceBudget("gemini", 100, units_per_short=2, units_per_longform=2, pool="text"),
        ResourceBudget("groq", 80, units_per_short=2, units_per_longform=2, pool="text"),
    ])
    assert result["shorts_per_day"] == 90
    assert result["longforms_per_day"] == 90

def test_different_resource_pools_remain_constraints():
    result = production_capacity([
        ResourceBudget("text", 100, units_per_short=2, units_per_longform=2, pool="text"),
        ResourceBudget("music", 3, units_per_longform=1, pool="music"),
    ])
    assert result["shorts_per_day"] == 50
    assert result["longforms_per_day"] == 3

def test_zero_budget_does_not_claim_unverified_capacity():
    result = production_capacity([ResourceBudget("text", 0, units_per_short=2, units_per_longform=2)])
    assert result["shorts_per_day"] == 0
    assert result["longforms_per_day"] == 0
