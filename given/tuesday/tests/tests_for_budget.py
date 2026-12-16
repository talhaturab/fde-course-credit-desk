from app.agent.budget import Budget


def test_steps():
    budget = Budget(max_steps=2)
    assert budget.spent() is None
    budget.charge(0.0)
    budget.charge(0.0)
    assert budget.spent() == "budget_steps"


def test_dollars():
    budget = Budget(max_usd=0.001)
    budget.charge(0.0004)
    assert budget.spent() is None
    budget.charge(0.0007)
    assert budget.spent() == "budget_usd"


def test_seconds():
    assert Budget(max_seconds=0).spent() == "budget_seconds"
