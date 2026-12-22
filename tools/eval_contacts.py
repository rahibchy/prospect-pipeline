"""
Measures the contact finder against a hand-built list of companies and their known marketing contacts.
The list is not in this repository. Give your own as an XLSX with a header row and these columns, in
order: organisation, brand, person, role, LinkedIn link.

  python tools/eval_contacts.py            # all organisations
  python tools/eval_contacts.py --orgs 15  # first 15 organisations only

For each organisation it runs the same searches the pipeline runs and reports:
  found     the known person's LinkedIn profile is among the people returned
  any       at least one marketing person was returned
Results use the shared search cache, so a rerun is fast.
"""
import argparse
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import openpyxl

from prospector import contacts, db, settings
from prospector.search import Search


def slug(url):
    m = re.search(r"linkedin\.com/in/([^/?#\s]+)", url or "", re.I)
    return m.group(1).lower().rstrip("/") if m else ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orgs", type=int, default=0)
    ap.add_argument("--file", default="hand_built_prospects.xlsx")
    ap.add_argument("--config", default="", help="settings file (default: target.toml)")
    a = ap.parse_args()
    path = os.path.join(settings.ROOT, a.file)
    if not os.path.exists(path):
        ap.error(f"{path} not found; pass your own list with --file")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    s = settings.load(a.config or None)
    con = db.connect(s.storage.database)
    search = Search(s, con, lambda m: print("   ", m, flush=True))

    ws = openpyxl.load_workbook(path).active
    known = {}
    for org, brand, person, role, link, *_ in list(ws.iter_rows(values_only=True))[1:]:
        org = re.split(r"\s*/\s*", (org or "").strip())[0]
        for sl in (slug(x) for x in str(link or "").split(";")):
            if org and sl:
                known.setdefault(org, set()).add(sl)
    orgs = list(known)[: a.orgs or None]

    hit = anyp = total_known = total_found = 0
    for org in orgs:
        people, n, status = contacts.find_people(search, org, s)
        got = {slug(p["linkedin_url"]) for p in people}
        found = known[org] & got
        mk = [p for p in people if p["role_match"]]
        hit += bool(found)
        anyp += bool(mk)
        total_known += len(known[org])
        total_found += len(found)
        top = "; ".join(f"{p['name']} ({p['title'][:40]})" for p in people[:3])
        print(f"{'FOUND' if found else ('some ' if mk else 'none ')} | {org[:32]:32} | {len(people)} people | {status} | {top}",
              flush=True)
    print(f"\nOrganisations: {len(orgs)}. Known contact found for {hit} ({hit / max(len(orgs), 1):.0%}). "
          f"At least one marketing person found for {anyp} ({anyp / max(len(orgs), 1):.0%}). "
          f"Known people found: {total_found}/{total_known}. Searches: {search.stats}")


if __name__ == "__main__":
    main()
