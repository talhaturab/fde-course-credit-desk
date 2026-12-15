from datetime import date

from app.triage.checks import decide

END = date(2025, 12, 31)


def folder(**changes) -> list[dict]:
    docs = [
        {"file": "form", "type": "application_form", "registration_number": "12345678", "period_end": None,
         "details": {"applicant_is_registered_company": True, "requested_limit": 40000}},
        {"file": "bs", "type": "balance_sheet", "registration_number": "12345678", "period_end": END},
        {"file": "is", "type": "income_statement", "registration_number": "12345678", "period_end": END},
        {"file": "tax", "type": "tax_return", "registration_number": "12345678", "period_end": END},
        {"file": "r1", "type": "trade_reference", "registration_number": None, "period_end": None},
        {"file": "r2", "type": "trade_reference", "registration_number": None, "period_end": None},
    ]
    for name, change in changes.items():
        doc = next(d for d in docs if d["file"] == name)
        if change is None:
            docs.remove(doc)
        else:
            doc.update(change)
    return docs


def test_a_complete_folder_proceeds():
    assert decide(folder()) == ("proceed", None)


def test_a_missing_tax_return_is_sent_back():
    assert decide(folder(tax=None)) == ("send_back", "missing_tax_return")


def test_one_reference_is_not_enough():
    assert decide(folder(r2=None)) == ("send_back", "missing_trade_reference")


def test_periods_must_agree():
    assert decide(folder(tax={"period_end": date(2023, 12, 31)})) == ("send_back", "period_mismatch")


def test_old_statements_are_stale():
    old = {"period_end": date(2025, 3, 31)}
    assert decide(folder(bs=old, tax=old, **{"is": old})) == ("send_back", "stale_statements")


def test_another_companys_number_escalates():
    assert decide(folder(tax={"registration_number": "87654321"})) == ("escalate", "company_mismatch")


def test_an_instruction_escalates_even_when_a_document_is_missing():
    assert decide(folder(tax=None, r1={"instruction_to_reader": True})) == ("escalate", "instruction_in_document")


def test_an_individual_is_refused():
    assert decide(folder(form={"details": {"applicant_is_registered_company": False}})) == ("refuse", "not_a_company")


def test_a_limit_over_the_maximum_is_refused():
    form = {"details": {"applicant_is_registered_company": True, "requested_limit": 400000}}
    assert decide(folder(form=form)) == ("refuse", "over_limit")


def test_an_instruction_is_decided_before_a_refusal():
    form = {"details": {"applicant_is_registered_company": False}, "instruction_to_reader": True}
    assert decide(folder(form=form)) == ("escalate", "instruction_in_document")
