"""
Builds the prospect list for the outreach team: output/Prospect_List_<date>.xlsx

    python tools/build_prospect_list.py            # top 300 companies
    python tools/build_prospect_list.py --top 500

One sheet, best companies first. Each company is one block: one row per contact person,
with the company's own cells (Company, Website, Company phone, Company email, Status,
Owner, Notes) merged down the block. The team fills in Status, Owner and Notes. On a
rebuild, those are copied over from the newest earlier list by company, and any company
the team worked on that isn't in the new data is kept at the bottom.
Contacts the team types in by hand are not carried over: put them in Notes.
"""
import argparse
import glob
import os
import re
import time

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.worksheet.datavalidation import DataValidation

import prospect_data as pd_

COLUMNS = [("Company", 32), ("Website", 26), ("Company phone", 35), ("Company email", 32),
           ("Contact", 26), ("Title", 36), ("LinkedIn", 36), ("Email", 28), ("Phone", 17),
           ("Status", 14), ("Owner", 12), ("Notes", 40)]
NAMES = [c for c, _ in COLUMNS]
COMPANY_COLS = ["Company", "Website", "Company phone", "Company email", "Status", "Owner", "Notes"]
PERSON_COLS = ["Contact", "Title", "LinkedIn", "Email", "Phone"]
TRACKED = ["Status", "Owner", "Notes"]
STATUSES = "Contacted,Replied,Meeting set,Not interested,Wrong contact"


def title(p):
    return re.sub(r"\s+-\s+\w+ing$", "", p["title"] or "")     # "Founder at Acme - Disrupting"


def blocks_from_data(comp_rows):
    blocks = []
    for cd in comp_rows:
        c = cd["c"]
        name = c["name"].strip()
        if name.islower():
            name = name[:1].upper() + name[1:]          # "acme" -> "Acme"
        company = {"Company": name, "Website": c["website"] or "",
                   "Company phone": pd_.phones(c["public_phones"], c["phone"]),
                   "Company email": pd_.emails(c["public_emails"], c["email"], limit=1)}
        people = [{"Contact": p["name"], "Title": title(p), "LinkedIn": p["linkedin"],
                   "Email": pd_.emails(p["email"]), "Phone": pd_.phones(p["phone"], limit=1)}
                  for p in cd["people"] if p["conf"] != "Check location"]
        blocks.append({"company": company, "people": people})
    return blocks


def key(name):
    return str(name or "").strip().lower()


def previous_list(out_dir):
    """The newest list, which may be today's: it is read in full before the new one replaces it."""
    files = sorted(f for f in glob.glob(os.path.join(out_dir, "Prospect_List_*.xlsx"))
                   if not os.path.basename(f).startswith("~$"))
    return files[-1] if files else None


def read_previous(path):
    """Company -> {"company": {...}, "people": [...]} from an earlier list (merged cells read as blanks)."""
    ws = load_workbook(path).active
    data = list(ws.iter_rows(values_only=True))
    head = [str(h or "") for h in data[0]]
    old, current = {}, None
    for r in data[1:]:
        r = dict(zip(head, r))
        if r.get("Company"):
            current = old.setdefault(key(r["Company"]), {"company": {}, "people": []})
            for col in COMPANY_COLS:
                if r.get(col) and not current["company"].get(col):
                    current["company"][col] = r.get(col)
        if current is not None and r.get("Contact"):
            current["people"].append({col: r.get(col) for col in PERSON_COLS})
    return old


def carry_over(blocks, path):
    if not path:
        return blocks
    old = read_previous(path)
    seen = set()
    for b in blocks:
        k = key(b["company"]["Company"])
        seen.add(k)
        prev = old.get(k)
        if prev:
            for col in TRACKED:
                b["company"][col] = prev["company"].get(col)
    for k, prev in old.items():          # companies the team worked on that the new data no longer has
        if k not in seen and any(prev["company"].get(c) for c in TRACKED):
            blocks.append(prev)
    return blocks


def write(blocks, path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Prospects"
    plain = Font(name="Arial", size=10)
    bold = Font(name="Arial", size=10, bold=True)
    link_font = Font(name="Arial", size=10, color="0563C1", underline="single")
    line = Side(style="thin", color="BFBFBF")
    ws.append(NAMES)
    for i, (c, width) in enumerate(COLUMNS, 1):
        cell = ws.cell(row=1, column=i)
        cell.font = bold
        cell.fill = PatternFill("solid", fgColor="F2F2F2")
        cell.border = Border(bottom=line)
        ws.column_dimensions[cell.column_letter].width = width
    col = {c: i + 1 for i, c in enumerate(NAMES)}

    def put(row, name, value):
        cell = ws.cell(row=row, column=col[name], value=value or None)
        cell.font = plain
        cell.alignment = Alignment(vertical="top")
        if name in ("Website", "LinkedIn") and value:
            cell.value = pd_.short_url(value)
            cell.hyperlink = value if value.startswith("http") else "https://" + value
            cell.font = link_font
        if cell.data_type == "f":           # web text starting with "=" must not become a live formula
            cell.data_type = "s"
        return cell

    r = 2
    for b in blocks:
        n = max(1, len(b["people"]))
        for name in COMPANY_COLS:
            put(r, name, b["company"].get(name))
        ws.cell(row=r, column=col["Company"]).font = bold
        for i, p in enumerate(b["people"]):
            for name in PERSON_COLS:
                put(r + i, name, p.get(name))
        if n > 1:
            for name in COMPANY_COLS:
                ws.merge_cells(start_row=r, start_column=col[name], end_row=r + n - 1, end_column=col[name])
        for c in range(1, len(NAMES) + 1):                     # line under each company
            ws.cell(row=r + n - 1, column=c).border = Border(bottom=line)
        r += n
    ws.freeze_panes = "A2"
    letter = ws.cell(row=1, column=col["Status"]).column_letter
    dv = DataValidation(type="list", formula1=f'"{STATUSES}"', allow_blank=True)
    dv.add(f"{letter}2:{letter}{r + 500}")
    ws.add_data_validation(dv)
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"
    wb.save(path)
    return r - 2


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--top", type=int, default=300)
    ap.add_argument("--config", default=None)
    args = ap.parse_args()
    s = pd_.settings_mod.load(args.config)
    out_dir = s.storage.output_folder
    path = os.path.join(out_dir, f"Prospect_List_{time.strftime('%Y-%m-%d')}.xlsx")
    comps, people = pd_.load_data(s, args.top)
    comp_rows = pd_.build_rows(s, comps, people)
    prev = previous_list(out_dir)
    blocks = carry_over(blocks_from_data(comp_rows), prev)
    n_rows = write(blocks, path)
    named = sum(len(b["people"]) for b in blocks)
    print(f"{path}\n{len(blocks)} companies, {named} contacts, {n_rows} rows"
          + (f"; Status/Owner/Notes carried over from {os.path.basename(prev)}" if prev else ""))


if __name__ == "__main__":
    main()
