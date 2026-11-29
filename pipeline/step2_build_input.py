"""
Step 2: build Enricher/ENRICH_INPUT.csv.

Takes the hand-picked piles in 01_CLEAN/PILES_MANUAL.csv (Company ID, Company Name, Pile),
keeps only companies the newest scope file retains, and attaches website / social
links from the raw workbook's Companies_Master.

  python step2_build_input.py                 # piled companies only (default)
  python step2_build_input.py --all-retained  # also every other retained company, Pile = "Unsorted"

Existing ENRICH_OUTPUT.csv rows are keyed by Company ID, so adding companies never
redoes finished ones.
"""
import argparse
import os
import sys

import pandas as pd

import config as C

COLS = ["Company ID", "Company Name", "Pile", "Website", "Other Website", "Facebook", "LinkedIn"]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all-retained", action="store_true",
                    help="include retained companies that have no pile yet (Pile = Unsorted)")
    a = ap.parse_args()

    if not os.path.exists(C.PILES_FILE):
        print(f"[step2] missing {C.PILES_FILE}")
        return 1
    piles = pd.read_csv(C.PILES_FILE, dtype=str, encoding="utf-8-sig")
    dupes = piles["Company ID"][piles["Company ID"].duplicated()].tolist()
    if dupes:
        print(f"[step2] PILES_MANUAL.csv lists these IDs twice, fix it first: {dupes[:10]}")
        return 1

    scope = pd.read_csv(C.scope_csv(), dtype=str, encoding="utf-8-sig")
    retained = scope.loc[scope["Scope Decision"] == "Retain", "Company ID"]
    cm = pd.read_excel(C.raw_workbook(), sheet_name="Companies_Master", dtype=str,
                       usecols=["Company ID", "Company Name", "Website", "Other Website", "Facebook", "LinkedIn"])
    cm = cm.set_index("Company ID")

    out_scope = piles[~piles["Company ID"].isin(retained)]
    if len(out_scope):
        print(f"[step2] warning: {len(out_scope)} piled companies are not retained in scope and are skipped: "
              f"{out_scope['Company ID'].tolist()[:10]}")
    rows = piles[piles["Company ID"].isin(retained)][["Company ID", "Pile"]].copy()

    if a.all_retained:
        extra = pd.DataFrame({"Company ID": [c for c in retained if c not in set(rows["Company ID"])]})
        extra["Pile"] = "Unsorted"
        rows = pd.concat([rows, extra], ignore_index=True)

    df = rows.join(cm, on="Company ID")
    df = df[COLS]
    # The raw data has junk prefixes such as "http://wwwhttps://www.facebook.com/...".
    for col in ["Website", "Other Website", "Facebook", "LinkedIn"]:
        df[col] = (df[col].str.strip()
                   .str.replace(r"^https?://www(?=https?://)", "", regex=True))

    if os.path.exists(C.ENRICH_INPUT):
        old = pd.read_csv(C.ENRICH_INPUT, dtype=str, encoding="utf-8-sig")
        added = len(set(df["Company ID"]) - set(old["Company ID"]))
        dropped = len(set(old["Company ID"]) - set(df["Company ID"]))
        print(f"[step2] vs current input: {added} added, {dropped} dropped")
    df.to_csv(C.ENRICH_INPUT, index=False, encoding="utf-8-sig")
    counts = ", ".join(f"{k} {v}" for k, v in df["Pile"].value_counts().items())
    print(f"[step2] wrote {len(df)} companies to Enricher/ENRICH_INPUT.csv ({counts})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
