"""The outreach list keeps what the team typed in it. All data is fictional."""
from openpyxl import load_workbook

import build_prospect_list as bpl


def test_a_second_list_on_the_same_day_keeps_the_teams_notes(tmp_path):
    path = str(tmp_path / "Prospect_List_2026-12-30.xlsx")
    fresh = lambda: [{"company": {"Company": "Example Shoes"}, "people": []}]
    bpl.write(fresh(), path)
    book = load_workbook(path)
    sheet = book.active
    head = [c.value for c in sheet[1]]
    typed = {"Status": "Contacted", "Owner": "Sam", "Notes": "Call back Monday"}
    for name, value in typed.items():
        sheet.cell(row=2, column=head.index(name) + 1, value=value)
    book.save(path)

    blocks = bpl.carry_over(fresh(), bpl.previous_list(str(tmp_path)))

    assert {name: blocks[0]["company"][name] for name in typed} == typed
