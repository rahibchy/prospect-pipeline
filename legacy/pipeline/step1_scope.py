"""
Step 1: scope filtering.

Rule SCOPE-BGMEA-01: EXCLUDE a company only if BGMEA is present AND BASIS and e-CAB
are both absent. Otherwise RETAIN. Provenance comes from Company_Source_Records
(aggregated per Company ID) and is cross-checked against Companies_Master.Source Names.

Reads the newest 00_RAW/Bangladesh_Business_Intelligence_v*.xlsx (read-only).
Writes 01_CLEAN/*_v{SCOPE_VERSION}.* and never overwrites an existing version
unless --force is given. Exits with code 1 if any validation check fails.
"""
import argparse
import datetime as dt
import os
import sys

import pandas as pd

import config as C

ASSOC = ["BGMEA", "BASIS", "e-CAB"]


def split_sources(s):
    return {x.strip() for x in str(s or "").split(";") if x.strip() and x.strip().lower() != "nan"}


def reason(srcs):
    has_b, has_e, has_g = "BASIS" in srcs, "e-CAB" in srcs, "BGMEA" in srcs
    if has_g and not (has_b or has_e):
        return "Exclude", "BGMEA-only company"
    if has_b and has_e:
        what = "BASIS and e-CAB provenance"
    elif has_b:
        what = "BASIS provenance"
    elif has_e:
        what = "e-CAB provenance"
    else:
        return "Retain", f"Retained: no BGMEA-only provenance (sources: {'; '.join(sorted(srcs)) or 'none'})"
    return "Retain", f"Retained: {what}" + (" present alongside BGMEA" if has_g else "; no BGMEA")


def metrics(src_sets, n_records):
    def combo(g, b, e):
        return sum(1 for s in src_sets if ("BGMEA" in s) == g and ("BASIS" in s) == b and ("e-CAB" in s) == e)
    retained = sum(1 for s in src_sets if reason(s)[0] == "Retain")
    return [
        ("Total companies", len(src_sets)),
        ("BGMEA-linked", sum(1 for s in src_sets if "BGMEA" in s)),
        ("BGMEA-only", combo(True, False, False)),
        ("BGMEA + BASIS", combo(True, True, False)),
        ("BGMEA + e-CAB", combo(True, False, True)),
        ("BGMEA + BASIS + e-CAB", combo(True, True, True)),
        ("BASIS/e-CAB with no BGMEA", sum(1 for s in src_sets if "BGMEA" not in s and s & C.IN_SCOPE_SOURCES)),
        ("Retained", retained),
        ("Excluded", len(src_sets) - retained),
        ("Total source records (Company_Source_Records)", n_records),
    ]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="overwrite this version's outputs if they exist")
    a = ap.parse_args()

    v = C.SCOPE_VERSION
    out = {k: os.path.join(C.CLEAN_DIR, f"{k}_v{v}.csv")
           for k in ["COMPANY_SCOPE", "EXCLUSION_LOG", "SCOPE_SUMMARY", "SCOPE_VALIDATION"]}
    xlsx = os.path.join(C.CLEAN_DIR, f"PHASE1_SCOPE_v{v}.xlsx")
    raw = C.raw_workbook()
    stamp_file = os.path.join(C.CLEAN_DIR, f"SCOPE_SOURCE_v{v}.txt")
    stamp = f"{os.path.basename(raw)} | {os.path.getsize(raw)} bytes"
    if os.path.exists(out["COMPANY_SCOPE"]) and not a.force:
        built_from = open(stamp_file, encoding="utf-8").read().strip() if os.path.exists(stamp_file) else stamp
        if built_from != stamp:
            print(f"[step1] The raw data has changed since scope v{v} was built.\n"
                  f"        built from: {built_from}\n        newest raw: {stamp}\n"
                  f"        Raise SCOPE_VERSION in pipeline/config.py (keeps v{v} as it is) and run again.")
            return 1
        print(f"[step1] v{v} is up to date with {os.path.basename(raw)}; skipping.")
        return 0

    print(f"[step1] reading {os.path.basename(raw)}")
    cm = pd.read_excel(raw, sheet_name="Companies_Master", dtype=str,
                       usecols=["Company ID", "Company Name", "Source Names", "Source IDs",
                                "Source Count", "Source Provenance Summary"])
    csr = pd.read_excel(raw, sheet_name="Company_Source_Records", dtype=str,
                        usecols=["Source Record ID", "Company ID", "Source Name"])
    cm = cm[cm["Company ID"].notna()].copy()
    csr = csr[csr["Company ID"].notna()].copy()

    rec_sets = csr.groupby("Company ID")["Source Name"].apply(lambda s: {x.strip() for x in s.dropna()}).to_dict()
    cm_sets = {r["Company ID"]: split_sources(r["Source Names"]) for _, r in cm.iterrows()}

    today = dt.date.today().isoformat()
    decisions = [reason(rec_sets.get(cid, set())) for cid in cm["Company ID"]]
    scope = cm.copy()
    scope["Scope Decision"] = [d for d, _ in decisions]
    scope["Scope Reason"] = [r for _, r in decisions]
    scope = scope[["Company ID", "Company Name", "Source Names", "Source IDs", "Source Count",
                   "Source Provenance Summary", "Scope Decision", "Scope Reason"]]

    excl = scope[scope["Scope Decision"] == "Exclude"].copy()
    excl = excl.rename(columns={"Scope Reason": "Exclusion Reason"})
    excl["Exclusion Rule ID"] = C.SCOPE_RULE_ID
    excl["Exclusion Date"] = today
    excl["Processing Version"] = v
    excl = excl[["Company ID", "Company Name", "Source Names", "Source Provenance Summary",
                 "Exclusion Reason", "Exclusion Rule ID", "Exclusion Date", "Processing Version"]]

    ids = list(cm["Company ID"])
    m_company = metrics([cm_sets[c] for c in ids], len(csr))
    m_record = metrics([rec_sets.get(c, set()) for c in ids], len(csr))
    summary = pd.DataFrame([
        {"Processing Version": v, "Scope Rule ID": C.SCOPE_RULE_ID, "Metric": a_[0],
         "Company-Level Calculation": a_[1], "Source-Record-Level Calculation": b_[1],
         "Agreement": "MATCH" if a_[1] == b_[1] else "MISMATCH"}
        for a_, b_ in zip(m_company, m_record)])

    # ---------- validation ----------
    n, n_ret, n_exc = len(scope), (scope["Scope Decision"] == "Retain").sum(), len(excl)
    disagree = [c for c in ids if (cm_sets[c] & set(ASSOC)) != (rec_sets.get(c, set()) & set(ASSOC))]
    unknown = sorted({s for ss in rec_sets.values() for s in ss} - set(ASSOC))
    exc_sets = [rec_sets.get(c, set()) for c in excl["Company ID"]]
    ret_sets = [rec_sets.get(c, set()) for c in scope.loc[scope["Scope Decision"] == "Retain", "Company ID"]]
    checks = [
        ("Company_Scope row count = Companies_Master row count", n == len(cm), n),
        ("Company_Scope Company IDs unique", scope["Company ID"].is_unique, f"{scope['Company ID'].duplicated().sum()} dupes"),
        ("No company dropped (retain+exclude=total)", n_ret + n_exc == n, f"{n_ret}+{n_exc}={n}"),
        ("Exclusion_Log IDs unique", excl["Company ID"].is_unique, ""),
        ("Every excluded company has BGMEA and no BASIS/e-CAB",
         all("BGMEA" in s and not s & C.IN_SCOPE_SOURCES for s in exc_sets), ""),
        ("Every retained company has BASIS or e-CAB", all(s & C.IN_SCOPE_SOURCES for s in ret_sets), ""),
        ("Company-level vs source-record-level agree on all metrics", (summary["Agreement"] == "MATCH").all(), ""),
        ("Companies_Master and Company_Source_Records agree on association presence", not disagree,
         f"{len(disagree)} disagree" + (f": {disagree[:10]}" if disagree else "")),
        ("Every company in CM appears in Company_Source_Records", set(ids) <= set(rec_sets), ""),
        ("No unknown source names", not unknown, "; ".join(unknown)),
        ("Scope Decision has only Retain/Exclude", set(scope["Scope Decision"]) <= {"Retain", "Exclude"}, ""),
        ("No null Company ID", scope["Company ID"].notna().all(), ""),
    ]
    # Compare with the previous version, if there is one, so silent changes get noticed.
    older = [os.path.join(C.CLEAN_DIR, f) for f in os.listdir(C.CLEAN_DIR)
             if f.startswith("COMPANY_SCOPE_v") and f.endswith(".csv") and f != os.path.basename(out["COMPANY_SCOPE"])]
    prev = [max(older, key=C._ver)] if older else []
    if prev:
        old = pd.read_csv(prev[0], dtype=str).set_index("Company ID")["Scope Decision"]
        new = scope.set_index("Company ID")["Scope Decision"]
        changed = sorted(c for c in set(old.index) & set(new.index) if old[c] != new[c])
        added, removed = sorted(set(new.index) - set(old.index)), sorted(set(old.index) - set(new.index))
        detail = f"vs {os.path.basename(prev[0])}: {len(changed)} decisions changed, {len(added)} new, {len(removed)} gone"
        print(f"[step1] {detail}")
        checks.append(("Change report vs previous version (informational)", True, detail))
    val = pd.DataFrame([{"Check": c, "Result": "PASS" if ok else "FAIL", "Detail": d} for c, ok, d in checks])

    with open(stamp_file, "w", encoding="utf-8") as fh:
        fh.write(stamp + "\n")
    for k, df in [("COMPANY_SCOPE", scope), ("EXCLUSION_LOG", excl), ("SCOPE_SUMMARY", summary), ("SCOPE_VALIDATION", val)]:
        df.to_csv(out[k], index=False, encoding="utf-8-sig")
    readme = pd.DataFrame([
        ("Artifact", "Phase 1 - Scope Filtering outputs (Company_Scope, Exclusion_Log, Scope_Summary, Validation)"),
        ("Processing Version", v), ("Scope Rule ID", C.SCOPE_RULE_ID), ("Run Date", today),
        ("Source workbook", f"{os.path.basename(raw)} (read-only; not modified)"),
        ("Authoritative provenance basis", "Company_Source_Records.Source Name, aggregated per Company ID"),
        ("Rule", "EXCLUDE only if BGMEA present AND BASIS absent AND e-CAB absent. Otherwise RETAIN."),
        ("Produced by", "pipeline/step1_scope.py"),
    ], columns=["Item", "Detail"])
    with pd.ExcelWriter(xlsx, engine="openpyxl") as w:
        for name, df in [("README", readme), ("Company_Scope", scope), ("Exclusion_Log", excl),
                         ("Scope_Summary", summary), ("Validation", val)]:
            df.to_excel(w, sheet_name=name, index=False)

    fails = val[val["Result"] == "FAIL"]
    print(f"[step1] {n} companies: {n_ret} retained, {n_exc} excluded. "
          f"{len(val) - len(fails)}/{len(val)} checks pass. Wrote v{v} to 01_CLEAN/")
    if len(fails):
        print(fails.to_string(index=False))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
