"""Writes output/PROSPECTS_<date>.xlsx (Summary, Companies, Contacts) and a CRM-ready contacts CSV."""
import os
import re
import time

import pandas as pd

COMPANY_SQL = """
SELECT c.id, c.name AS Company, sc.total AS Score, sc.cx AS "CX platform signals", sc.listening AS "Social listening signals",
       sc.judge_cx AS "Claude: CX platform fit", sc.judge_listening AS "Claude: social listening fit", sc.judge_reason AS "Claude: why",
       sc.reasons AS "Evidence", c.website AS Website, c.linkedin_url AS "LinkedIn page", c.facebook_url AS "Facebook page",
       c.phone AS "Phone (directory)", c.email AS "Email (directory)", e.public_phones AS "Phones on website",
       e.public_emails AS "Emails on website", e.hotline_numbers AS Hotline, e.contact_page AS "Contact page",
       c.city AS City, c.industry AS Industry, c.sources AS Sources, c.found_by AS "Found by",
       e.site_status AS "Website status", e.chat_widgets AS "Chat tools", e.product_urls AS "Product pages",
       c.description AS Description
FROM companies c JOIN scores sc ON sc.company_id=c.id LEFT JOIN evidence e ON e.company_id=c.id
WHERE c.excluded=0 ORDER BY sc.total DESC, c.name
"""

CONTACT_SQL = """
SELECT k.company_id, k.name AS Name, k.title AS Title,
       CASE k.kind WHEN 'marketing' THEN 'Marketing decision-maker' WHEN 'executive' THEN 'Top executive'
                   ELSE 'Directory listing' END AS "Contact type",
       k.seniority AS Seniority, CASE k.is_current WHEN 1 THEN 'yes' ELSE 'former?' END AS "Current role",
       k.linkedin_url AS LinkedIn, k.email AS Email, k.phone AS Phone,
       k.source AS Source, k.source_url AS "Source link", k.snippet AS "Search snippet", k.rank_score, k.found_at AS Found
FROM contacts k JOIN companies c ON c.id=k.company_id WHERE c.excluded=0
"""


def run(ctx):
    con, out_dir = ctx.con, ctx.s.storage.output_folder
    comp = pd.read_sql_query(COMPANY_SQL, con)
    comp.insert(0, "Rank", range(1, len(comp) + 1))
    cont = pd.read_sql_query(CONTACT_SQL, con)
    cont = cont.merge(comp[["id", "Rank", "Company", "Score", "Website", "Phones on website", "Emails on website"]],
                      left_on="company_id", right_on="id", how="inner")
    # One LinkedIn profile belongs to one company: keep it where the person's title names the
    # company (else the best-ranked match), and drop it from the others.
    from . import names
    def title_names_company(r):
        n = names.norm_name(r["Company"])
        return bool(n) and f" {n} " in f" {names.norm_name(r['Title'])} "
    has_li = cont["LinkedIn"].fillna("") != ""
    li = cont[has_li].copy()
    li["_own"] = li.apply(title_names_company, axis=1) if len(li) else pd.Series(dtype=bool)
    li = li.sort_values(["_own", "rank_score"], ascending=False).drop_duplicates("LinkedIn").drop(columns="_own")
    cont = pd.concat([li, cont[~has_li]], ignore_index=True)
    cont["type_order"] = cont["Contact type"].map({"Marketing decision-maker": 0, "Top executive": 1, "Directory listing": 2})
    cont = cont.sort_values(["Rank", "type_order", "rank_score"], ascending=[True, True, False])
    cols = ["Rank", "Company", "Score", "Name", "Title", "Contact type", "Seniority", "Current role",
            "LinkedIn", "Email", "Phone", "Website", "Phones on website", "Emails on website", "Source", "Source link",
            "Search snippet", "Found"]

    # By company id, not name: two companies can share a name.
    marketing = cont[cont["Contact type"] == "Marketing decision-maker"].groupby("company_id")
    best = marketing.first()
    comp["Best marketing contact"] = comp["id"].map(lambda i: f"{best.loc[i, 'Name']} - {best.loc[i, 'Title']}"
                                                      if i in best.index else "")
    comp["Best contact LinkedIn"] = comp["id"].map(lambda i: best.loc[i, "LinkedIn"] if i in best.index else "")
    comp["Marketing contacts"] = comp["id"].map(marketing.size()).fillna(0).astype(int)
    lead = ["Rank", "Company", "Score", "Best marketing contact", "Best contact LinkedIn", "Marketing contacts"]
    comp = comp[lead + [c for c in comp.columns if c not in lead and c != "id"]]
    cont = cont[cols]

    total = con.execute("SELECT COUNT(*) FROM companies").fetchone()[0]
    excluded = con.execute("SELECT COUNT(*) FROM companies WHERE excluded=1").fetchone()[0]
    srcs = pd.read_sql_query("SELECT sources FROM companies WHERE excluded=0", con)["sources"].str.split(",").explode()
    searched = con.execute("SELECT COUNT(*), SUM(found>0) FROM contact_runs").fetchone()
    summary = [("Built", time.strftime("%Y-%m-%d %H:%M")), ("Target", ctx.s.target.name),
               ("Companies found", total), ("Excluded by keywords", excluded), ("Companies in this file", len(comp))]
    summary += [(f"  from {k}", int(v)) for k, v in srcs.value_counts().items()]
    summary += [("Companies searched for marketing contacts", searched[0] or 0),
                ("  with at least one person found", int(searched[1] or 0)),
                ("Marketing decision-makers", int((cont["Contact type"] == "Marketing decision-maker").sum())),
                ("Top executives (fallback)", int((cont["Contact type"] == "Top executive").sum())),
                ("Directory contacts (e-CAB / BASIS listings)", int((cont["Contact type"] == "Directory listing").sum())),
                ("How to read", "Companies are ranked by Score (CX platform signals + social listening signals). Contacts come from "
                                "public search results and association directories; check a LinkedIn profile before "
                                "reaching out. 'former?' means the headline suggests they have left.")]
    summary = pd.DataFrame(summary, columns=["Item", "Value"])

    # Directory text sometimes holds control characters that Excel refuses.
    from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
    clean = lambda df: df.apply(lambda col: col.map(lambda v: ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v))
    comp, cont = clean(comp), clean(cont)

    def as_text(ws):                    # web text starting with "=" must not become a live formula
        for row in ws.iter_rows():
            for cell in row:
                if cell.data_type == "f":
                    cell.data_type = "s"

    stamp = time.strftime("%Y-%m-%d_%H%M")
    path = os.path.join(out_dir, f"PROSPECTS_{stamp}.xlsx")
    with pd.ExcelWriter(path, engine="openpyxl") as w:
        summary.to_excel(w, sheet_name="Summary", index=False)
        comp.to_excel(w, sheet_name="Companies", index=False)
        cont.to_excel(w, sheet_name="Contacts", index=False)
        for ws in w.sheets.values():
            as_text(ws)
        for name, widths in [("Summary", [45, 90]), ("Companies", [6, 34, 7, 45, 40, 10]),
                             ("Contacts", [6, 30, 7, 26, 40, 22, 9, 10, 40])]:
            ws = w.sheets[name]
            for i, wd in enumerate(widths):
                ws.column_dimensions[chr(65 + i)].width = wd
            if name != "Summary":
                ws.freeze_panes = "C2"
                ws.auto_filter.ref = ws.dimensions
    crm = cont[cont["Contact type"] != "Directory listing"].copy()
    parts = crm["Name"].str.replace(r"^(Md\.?|Mohammad|Mohammed|Dr\.?)\s+", "", regex=True).str.split(n=1)
    crm.insert(0, "First name", parts.str[0])
    crm.insert(1, "Last name", parts.str[1].fillna(""))
    csv_path = os.path.join(out_dir, f"CONTACTS_{stamp}.csv")
    # The same for the CSV. Plain numbers such as "+8801711000000" run nothing and stay as they are.
    safe = lambda v: "'" + v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) \
        and not re.fullmatch(r"[+\-\d\s;,()]+", v) else v
    crm = crm.apply(lambda col: col.map(safe))
    crm[["First name", "Last name", "Name", "Title", "Company", "LinkedIn", "Email", "Phone", "Website",
         "Phones on website", "Emails on website", "Contact type", "Current role", "Score"]].to_csv(
        csv_path, index=False, encoding="utf-8-sig")
    ctx.log(f"export: {len(comp)} companies, {len(cont)} contacts -> {path} and {csv_path}")
    return path
