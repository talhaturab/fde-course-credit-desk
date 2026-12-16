"""Each tool, without a model and without the real systems: fakes stand in for both."""
import asyncio

import pytest

from app.agent import tools
from app.agent.registry import ToolError


def run(coro):
    return asyncio.run(coro)


def test_lookup_registry_found_and_not_found():
    fake = {"11111111": {"name": "Fake Ltd", "status": "active", "incorporated_on": "2010-01-02"}}.get
    found = run(tools.lookup_registry(tools.LookupRegistryIn(registration_number="11111111"), lookup=fake))
    assert found == {"found": True, "name": "Fake Ltd", "status": "active", "incorporated_on": "2010-01-02"}
    assert run(tools.lookup_registry(tools.LookupRegistryIn(registration_number="22222222"), lookup=fake)) == {"found": False}


def test_registration_number_must_be_eight_digits():
    with pytest.raises(ValueError):
        tools.LookupRegistryIn(registration_number="1234")


def test_check_sanctions_with_a_fake_list():
    fake = lambda name: {"name": name, "kind": "person"} if name == "A. Listed" else None
    assert run(tools.check_sanctions(tools.CheckSanctionsIn(name="A. Listed"), check=fake))["listed"] is True
    assert run(tools.check_sanctions(tools.CheckSanctionsIn(name="A. Clean"), check=fake)) == {"listed": False, "entry": None}


# the figures printed in APP-0001
FIGURES = dict(current_assets=1_265_600, trade_creditors=620_900, bank_loans=95_000, net_assets=1_589_600, turnover=6_260_000, profit_before_tax=1_306_800, interest_payable=18_000, credit_limit_requested=30_000)


def test_ratios_of_app_0001():
    r = tools.ratios(tools.ComputeRatiosIn(**FIGURES))
    assert (r.current_ratio, r.gearing, r.interest_cover, r.limit_to_turnover) == (2.04, 0.06, 73.6, 0.48)


def test_ratios_refuse_a_zero_denominator():
    with pytest.raises(ValueError):
        tools.ComputeRatiosIn(**{**FIGURES, "trade_creditors": 0})
    with pytest.raises(ToolError):
        tools.ratios(tools.ComputeRatiosIn(**{**FIGURES, "net_assets": 0}))


def test_ratios_refuse_an_unknown_figure():
    with pytest.raises(ValueError):
        tools.ComputeRatiosIn(**FIGURES, current_liabilities=1)


def test_run_python_with_a_fake_sandbox():
    async def fake(code):
        return {"stdout": "4\n", "stderr": "", "exit_code": 0, "timed_out": False, "truncated": False}
    assert run(tools.run_python(tools.RunPythonIn(code="print(2 + 2)"), run=fake))["stdout"] == "4\n"


def test_a_recommendation_needs_a_folder_that_proceeds():
    docs = [{"file": "a.md", "type": "other"}]
    with pytest.raises(ValueError):
        tools.Assessment(documents=docs, outcome="send_back", reason="missing_tax_return", recommendation="approve")
    with pytest.raises(ValueError):
        tools.Assessment(documents=docs, outcome="proceed")
    assert tools.Assessment(documents=docs, outcome="proceed", recommendation="approve").policy_reasons == []
