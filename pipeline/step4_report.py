"""
Step 4: build 02_REVIEW/PROSPECT_EVIDENCE.xlsx for fit judgement.

Joins Enricher/ENRICH_OUTPUT.csv with company details from the raw workbook and adds
plain evidence flags. It does NOT score fit: the flags only make the evidence quick to
scan and sort. Sheets: README, Coverage, Evidence.
"""
import datetime as dt
import os
import sys

import pandas as pd

import config as C


def yes(s):
    return s.fillna("").astype(str).str.strip().ne("")


def main():
    if not os.path.exists(C.ENRICH_OUTPUT):
        print("[step4] no ENRICH_OUTPUT.csv yet; nothing to report.")
        return 0
    inp = pd.read_csv(C.ENRICH_INPUT, dtype=str, encoding="utf-8-sig")
    out = pd.read_csv(C.ENRICH_OUTPUT, dtype=str, encoding="utf-8-sig").fillna("")
    out = out.drop_duplicates("Company ID", keep="last")
    out = out[out["Company ID"].isin(inp["Company ID"])]
    cm = pd.read_excel(C.raw_workbook(), sheet_name="Companies_Master", dtype=str,
                       usecols=["Company ID", "Industry", "Source Names", "City", "Business Description",
                                "Products/Services", "Phone", "Email", "General Email"])
    cm["Business Description"] = cm["Business Description"].fillna("").str.slice(0, 300)

    df = out.merge(cm, on="Company ID", how="left")
    n = lambda c: pd.to_numeric(df[c], errors="coerce").fillna(0).astype(int)
    df["Has chat tool"] = yes(df["chat_widgets"])
    df["Has WhatsApp/Messenger"] = df["whatsapp"].eq("yes") | df["messenger_link"].eq("yes")
    df["Has hotline"] = yes(df["hotline_numbers"])
    df["Has app"] = df["android_app"].eq("yes") | df["ios_app"].eq("yes")
    df["Product pages"] = n("product_urls")
    df["Social profiles on site"] = sum(yes(df[f"{s}_on_site"]).astype(int)
                                        for s in ["facebook", "instagram", "youtube", "linkedin", "tiktok"])
    df["Evidence count"] = (df[["Has chat tool", "Has WhatsApp/Messenger", "Has hotline", "Has app"]].sum(axis=1)
                            + (df["Product pages"] >= 50) + (df["Social profiles on site"] >= 3)
                            + (n("outlet_mentions") >= 3))
    lead = ["Company ID", "Company Name", "Pile", "Industry", "Source Names", "City", "final_url", "site_status",
            "Evidence count", "Has chat tool", "chat_widgets", "Has WhatsApp/Messenger", "Has hotline",
            "hotline_numbers", "Has app", "Product pages", "Social profiles on site", "outlet_mentions",
            "search_status", "linkedin_company_from_search", "page_title", "meta_description",
            "Business Description", "Products/Services", "Phone", "Email", "General Email", "search_snippets"]
    rest = [c for c in df.columns if c not in lead]
    df = df[lead + rest].sort_values(["Pile", "Evidence count"], ascending=[True, False])

    cov = []
    for pile, g in inp.groupby("Pile"):
        e = df[df["Pile"] == pile]
        ss = e["search_status"].replace("", "not searched").value_counts()
        cov.append({"Pile": pile, "In input": len(g), "Enriched": len(e), "Still to do": len(g) - len(e),
                    "Site alive": int((e["site_status"] == "alive").sum()),
                    "Site down / no site": int((e["site_status"] != "alive").sum()),
                    **{f"Search {k}": int(ss.get(k, 0)) for k in ["ok", "none", "failed", "unverified", "not searched"]},
                    "Chat tool found": int(e["Has chat tool"].sum()), "App found": int(e["Has app"].sum())})
    cov = pd.DataFrame(cov)
    tot = cov.drop(columns="Pile").sum(numeric_only=True)
    cov = pd.concat([cov, pd.DataFrame([{"Pile": "TOTAL", **tot.to_dict()}])], ignore_index=True)

    readme = pd.DataFrame([
        ("Built", dt.datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Produced by", "pipeline/step4_report.py"),
        ("What this is", "Public evidence per company, for CX platform / social listening fit judgement. Not a fit score."),
        ("Evidence count", "How many of these were found: chat tool, WhatsApp/Messenger link, hotline, app, "
                           "50+ product pages, 3+ social profiles, 3+ outlet mentions. A sorting aid only."),
        ("search_status", "ok = results; none = verified no results; failed / unverified = search still to redo "
                          "(the next run with search does it); blank = not searched"),
    ], columns=["Item", "Detail"])

    os.makedirs(C.REVIEW_DIR, exist_ok=True)
    path = os.path.join(C.REVIEW_DIR, "PROSPECT_EVIDENCE.xlsx")
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        readme.to_excel(w, sheet_name="README", index=False)
        cov.to_excel(w, sheet_name="Coverage", index=False)
        df.to_excel(w, sheet_name="Evidence", index=False)
        ws = w.sheets["Evidence"]
        ws.freeze_panes = "C2"
        ws.auto_filter.ref = ws.dimensions
        for col, width in zip("ABCDEFGH", [11, 34, 13, 30, 14, 12, 34, 12]):
            ws.column_dimensions[col].width = width
    t = cov.iloc[-1]
    print(f"[step4] {int(t['Enriched'])}/{int(t['In input'])} companies enriched, {int(t['Still to do'])} to do. "
          f"Search ok {int(t['Search ok'])}, none {int(t['Search none'])}, still to redo "
          f"{int(t['Search failed'] + t['Search unverified'] + t['Search not searched'])}. "
          f"Wrote 02_REVIEW/PROSPECT_EVIDENCE.xlsx")
    return 0


if __name__ == "__main__":
    sys.exit(main())
