"""v22: more Done / Due keywords, read from every Prime Bank remark on the dashboard (Naim, 03-12-2026)."""
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from report_builder.summary import TripView, analyze


def _t(i, code, remarks, status=5):
    return {"id": i, "type_code": code, "status_code": status, "remarks": remarks, "comment": "", "appointments": [],
            "created_at": datetime(2026, 11, 21, 13, 53), "end_time": datetime(2026, 11, 23, 12, 0)}


def _sum(trips, role="APPLICANT", who="App"):
    return analyze([TripView(t, role, who) for t in trips], True, "BS")


def test_office_not_stationed_and_new_signatory_signed():
    office = ("The applicant is not stationed at the head office due to his field-based sales responsibilities. He is currently working "
              "in the Rangpur Division.Information ok.Loi signed Infront of me. \nPrevious signatory not available. \n"
              "New signatory name is : A. Rahman\nDesignation : Assistant Manager")
    s = _sum([_t(1, "HOUSE", "Information ok.Found House Number-House no-45."), _t(2, "OFFICE", office)])
    assert s.due == "App Office (Not stationed at given office)"
    assert "LOI" in s.done and "Signatory not available" not in s.due


def test_loi_signed_not_in_front_of_me_is_done_in_every_spelling():
    for r in ("Information ok.LOI signed not infront of me.", "Information ok.loi did not sign in front of me.the loi was submitted at the reception.",
              "Information ok. Loi didn't sign infront of me for entry restrictions.", "Information ok. Loi signed in front not of me.",
              "Information ok. LOI wasn't signed in front of me.", "Information ok. loi verified not infornt of me"):
        s = _sum([_t(1, "OFFICE", r)])
        assert s.due == "0", (r, s.due)
        assert "LOI" in s.done and "(" not in s.done, (r, s.done)          # v22: good news is not written in brackets


def test_previous_signatory_replaced_by_another_is_not_a_problem():
    s = _sum([_t(1, "OFFICE", "Information ok. Previous loi signatory will not sign the loi second time. LOI signed by another signatory, "
                              "signatory name: Md. Karim.")])
    assert s.due == "0" and "LOI" in s.done
    s = _sum([_t(1, "OFFICE", "Information ok. Previous loi signatory will not sign the loi second time.")])
    assert "LOI (Will not verify again)" in s.due


def test_office_keywords_stay_due_even_with_information_ok():
    cases = {
        "Information ok.the applicant works in the field and does not have a specific office.": "Not stationed at given office",
        "Information ok. applicant doesn't job at file mention address.": "Not stationed at given office",
        "Information ok. Applicant transfer to dhaka office.": "Not stationed at given office",
        "Information ok. He left this job.": "No longer employed at given office",
        "Information ok. The applicant had retired on the 30th November.": "No longer employed at given office",
        "Information ok. The applicant said he doesn't need the loan now.": "Applicant not taking the loan",
    }
    for r, note in cases.items():
        s = _sum([_t(1, "OFFICE", r)])
        assert s.due == f"App Office ({note})", (r, s.due)


def test_house_keywords():
    assert _sum([_t(1, "HOUSE", "Applicant now didn't live in this house. He lived in Bosundhora.")]).due.startswith("App House (Does not live")
    assert _sum([_t(1, "HOUSE", "Applicant house shift others address.")]).due == "App House (Moved to another address)"
    assert _sum([_t(1, "HOUSE", "He has not responded. People around him do not recognize him.")]).due.startswith("App House (Call not received")


def test_loi_problem_keywords():
    assert "LOI not genuine" in _sum([_t(1, "OFFICE", "The accountant said this LOI is fake.")]).due
    assert "LOI not genuine" in _sum([_t(1, "OFFICE", "HR said that he did not issue this loi to the applicant.")]).due
    assert "Hard copy not verified" in _sum([_t(1, "OFFICE", "LOI does not verify hard copy or hand to hand.")]).due
    assert "LOI to be verified from issuing office" in _sum([_t(1, "OFFICE",
                                                                "This certificate was not given by the dhaka office, so the dhaka office will not verify this.")]).due


def test_bank_keywords():
    assert _sum([_t(1, "BANK", "Applicant didn't help to withdraw bank statement.")]).due == "BS (Applicant help needed)"
    assert _sum([_t(1, "BANK", "This account is not active, that's why can't withdraw bank statement.")]).due.startswith("BS (Account not active")
    assert _sum([_t(1, "BANK", "Signature card not updated.")]).due == "BS (Signature not updated)"
    assert _sum([_t(1, "BANK", "This authorisation latter can't be accept on the bank.")]).due == "BS (Authorisation letter not accepted)"


def test_picture_and_spelling_remarks_are_not_problems():
    for r in ("Information ok. Entry restrictions area, can't take proper pictures.", "Information ok. Applicant name spelling mismatch.",
              "Information ok. No visible holding number."):
        assert _sum([_t(1, "OFFICE", r)]).due == "0", r
