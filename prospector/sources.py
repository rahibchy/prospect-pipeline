"""
Company sources. Each one adds companies to the database; the same company found by several
sources is merged (by website domain, else by normalised name).

  search   web search for each target keyword (works for any country, needs no prior data)
  ecab     e-CAB member directory API (Bangladesh e-commerce association)
  basis    BASIS member directory API (Bangladesh software and IT association)
  files    CSV / XLSX files listed in target.toml
"""
import os
import re
import time

import requests

from . import db, names, web
from .settings import ROOT

API_HEADERS = {**web.HEADERS,        # the directories are told who is asking, like every company site
               "X-Requested-With": "XMLHttpRequest", "Accept": "application/json"}


def _get_json(url, tries=3):
    for i in range(tries):
        try:
            r = requests.get(url, headers=API_HEADERS, timeout=30)
            if r.status_code == 200:
                return r.json()
        except (requests.RequestException, ValueError):
            pass
        time.sleep(3 * (i + 1))
    return None


def _clean_html(s):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def _city(address):
    for c in ["Dhaka", "Chattogram", "Chittagong", "Sylhet", "Khulna", "Rajshahi", "Gazipur", "Narayanganj"]:
        if c.lower() in (address or "").lower():
            return "Chattogram" if c == "Chittagong" else c
    return ""


def _directory_contact(con, company_id, name, title, phone, email, source, source_url):
    name = (name or "").strip()
    if not name or len(name) < 3:
        return
    con.execute(
        "INSERT OR IGNORE INTO contacts (company_id, name, name_key, title, phone, email, kind, source, source_url, "
        "is_current, rank_score, found_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (company_id, name, names.norm_name(name) or name.lower(), (title or "").strip(), (phone or "").strip(" ,;"),
         (email or "").strip(), "directory", source, source_url, 1, 5, db.now()))


# ---------------- e-CAB ----------------
HIDDEN_FIELDS = ["email", "phone", "address", "city", "founded", "description"]


def ecab(ctx, limit=0):
    con, log, days = ctx.con, ctx.log, ctx.s.sources.refresh_days
    first = _get_json("https://e-cab.net/get-member-list?page=1")
    if not first:
        log("e-CAB: directory not reachable, skipped")
        return
    last = first["meta"]["last_page"]
    added = 0
    for page in range(1, last + 1):
        if limit and added >= limit:          # whole pages only, so a page marked done really is
            break
        if db.done_within(con, "ecab", f"page:{page}", days):
            continue
        data = first if page == 1 else _get_json(f"https://e-cab.net/get-member-list?page={page}")
        if not data:
            log(f"e-CAB: page {page} failed, will retry next run")
            continue
        for m in data.get("data", []):
            def _flat(items, key):
                out = []
                for it in items or []:
                    v = it.get(key) if isinstance(it, dict) else it
                    out += [str(x) for x in v] if isinstance(v, list) else ([str(v)] if v else [])
                return [x.strip() for x in out if x and x.strip()]
            emails, phones = _flat(m.get("emails"), "email"), _flat(m.get("cell_phones"), "cell_phone")
            addr = m.get("current_office_address") or m.get("address") or ""
            # Members can choose not to show their details publicly (show_information_website = "no").
            # Respect that: keep only the company name, website and social pages.
            private = str(m.get("show_information_website") or "").lower() == "no"
            rec = {"name": m.get("company_name"), "website": m.get("website") or m.get("other_website") or "",
                   "email": next(iter(emails), ""), "phone": m.get("work_phone") or next(iter(phones), ""),
                   "facebook_url": m.get("fb_url") or "", "linkedin_url": m.get("le_url") or "",
                   "address": addr, "city": _city(addr), "founded": m.get("establishment_year") or "",
                   "description": _clean_html(m.get("short_profile") or m.get("service_overview") or "")[:600],
                   "industry": "e-commerce (e-CAB member)"}
            hidden = {k: str(rec[k]).strip() for k in HIDDEN_FIELDS} if private else {}
            rec.update(dict.fromkeys(hidden, ""))
            cid = db.upsert_company(con, rec, "e-CAB")
            if not cid:
                continue
            added += 1
            url = f"https://e-cab.net/company-profile/{m.get('membership_no') or m.get('id')}"
            keep = {k: m.get(k) for k in ["id", "membership_no", "company_name", "website", "fb_url", "le_url",
                                          "show_information_website"]
                    + ([] if private else ["member_category", "establishment_year", "owner_name", "designation"])}
            db.save_source_item(con, "e-CAB", m.get("id"), cid, keep)
            if private:
                # The member may have hidden their details since an earlier run: remove what it stored.
                con.execute("DELETE FROM contacts WHERE company_id=? AND source='e-CAB'", (cid,))
                # Web search supplies no contact details, so with no other source they are all e-CAB's, even when
                # the directory now sends blanks. With other sources, only a value that still matches is known.
                have = set(con.execute("SELECT sources FROM companies WHERE id=?", (cid,)).fetchone()[0].split(","))
                for field, value in hidden.items():
                    ours = {"e-CAB"} if field == "description" else {"e-CAB", "search"}   # search writes descriptions
                    if have <= ours:
                        con.execute(f"UPDATE companies SET {field}='' WHERE id=?", (cid,))
                    else:
                        con.execute(f"UPDATE companies SET {field}='' WHERE id=? AND {field}=?", (cid, value))
                continue
            _directory_contact(con, cid, m.get("owner_name"), m.get("designation") or "Owner (e-CAB listing)",
                               m.get("company_head_phone") or rec["phone"], rec["email"], "e-CAB", url)
            if m.get("rept_authorized_name") and m.get("rept_authorized_name") != m.get("owner_name"):
                _directory_contact(con, cid, m.get("rept_authorized_name"),
                                   m.get("rept_authorized_designation") or "Authorised representative (e-CAB)",
                                   "", "", "e-CAB", url)
        db.mark_done(con, "ecab", f"page:{page}")
        con.commit()
        if page % 10 == 0:
            log(f"e-CAB: page {page}/{last}")
        time.sleep(0.5)
    log(f"e-CAB: {added} member records read")


# ---------------- BASIS ----------------
def basis(ctx, limit=0):
    con, log, days = ctx.con, ctx.log, ctx.s.sources.refresh_days
    first = _get_json("https://basis.org.bd/get-member-list?page=1")
    if not first:
        log("BASIS: directory not reachable, skipped")
        return
    last = first["meta"]["last_page"]
    fresh = {r["item_id"] for r in con.execute("SELECT item_id FROM source_items WHERE source='BASIS' AND fetched_at>=?",
                                               (db.older_than(days),))}
    members = []
    for page in range(1, last + 1):
        data = first if page == 1 else _get_json(f"https://basis.org.bd/get-member-list?page={page}")
        members += [m for m in (data or {}).get("data", []) if m.get("membership_no") and str(m["membership_no"]) not in fresh]
        if limit and len(members) >= limit:
            members = members[:limit]
            break
        time.sleep(0.3)
    log(f"BASIS: {len(members)} profiles to read (new or older than {days} days)")
    done = 0
    for m in members:
        no = m["membership_no"]
        prof = _get_json(f"https://basis.org.bd/get-company-profile/{no}")
        p = (prof or {}).get("member") or {}
        if not p:
            continue
        addr = p.get("address") or ""
        rec = {"name": p.get("company_name") or m.get("company_name"), "website": p.get("website") or "",
               "email": p.get("email") or "", "phone": p.get("phone") or "", "address": addr,
               "city": _city(addr) or ("Dhaka" if str(p.get("district_id")) == "1" else ""),
               "founded": p.get("establishment_year") or "",
               "description": _clean_html(p.get("short_profile") or m.get("short_profile") or "")[:600],
               "industry": "software/IT (BASIS member)" + (f"; {p['affiliate_category']}" if p.get("affiliate_category") else "")}
        cid = db.upsert_company(con, rec, "BASIS")
        if not cid:
            continue
        url = f"https://basis.org.bd/company-profile/{no}"
        db.save_source_item(con, "BASIS", no, cid, {k: p.get(k) for k in ["company_name", "membership_no", "website",
                                                                          "membership_type", "affiliate_category"]})
        rep = p.get("representatives_primary") or {}
        if rep.get("hide_mobile"):          # hidden since an earlier run: remove what it stored
            con.execute("UPDATE contacts SET phone='' WHERE company_id=? AND source='BASIS'", (cid,))
        if rep.get("name"):
            _directory_contact(con, cid, rep.get("name"), rep.get("designation") or "Representative (BASIS listing)",
                               "" if rep.get("hide_mobile") else rep.get("mobile"), rep.get("email"), "BASIS", url)
        done += 1
        con.commit()                      # commit each profile: never hold the database during network calls
        if done % 100 == 0:
            log(f"BASIS: {done} profiles read")
        time.sleep(0.4)
    con.commit()
    log(f"BASIS: {done} profiles read this run")


# ---------------- web search ----------------
LIST_PAGE = re.compile(r"^\s*\d+\s|\b(top|best|leading|list of|directory|ranking|startups|companies|brands)\b"
                       r".*\b(in|of|for)\b|\b(top \d+|\d+ best|best \d+)\b", re.I)
NOT_A_PROSPECT = re.compile(r"\b(association|council|forum|chamber|federation|society|ministry|government|"
                            r"authority|commission|university|college|school|news|magazine|blog|jobs?|careers?)\b", re.I)
SEP = re.compile(r"\s+[|\-–—:·]\s+|\s*\|\s*")


def _company_from_title(title):
    t = re.split(r"LinkedIn", title or "")[0]
    parts = [p.strip(" -|–—:") for p in SEP.split(t) if p.strip(" -|–—:")]
    return parts[0] if parts else ""


def search(ctx, limit=0):
    s, con, log = ctx.s, ctx.con, ctx.log
    country, cc = s.target.country, s.target.country_code
    days = s.sources.refresh_days
    added = 0
    for kw in s.target.keywords:
        for q in (f"site:linkedin.com/company {kw} {country}", f"{kw} company {country}"):
            if limit and added >= limit:
                break
            if db.done_within(con, "discover-search", q, days):
                continue
            status, results = ctx.search.query(q, "company", days)
            if status == "failed":
                continue
            for r in results:
                url, title, snip = r["url"], r["title"], r["snippet"]
                text = f"{title} {snip}".lower()
                host = names.domain_of(url)
                in_country = country.lower() in text or host.startswith(f"{cc}.") or host.endswith(f".{cc}") \
                    or f".{cc}." in host or f".com.{cc}" in host
                name = _company_from_title(title)
                if not name or LIST_PAGE.search(name) or NOT_A_PROSPECT.search(name):
                    continue
                if "linkedin.com/company/" in url:
                    if in_country and len(name) <= 80:
                        cid = db.upsert_company(con, {"name": name, "linkedin_url": url.split("?")[0],
                                                      "description": snip[:300], "found_by": f"search: {kw}"}, "search")
                        added += bool(cid)
                elif names.is_company_domain(host) and in_country and not LIST_PAGE.search(title):
                    if 2 <= len(name) <= 60:
                        cid = db.upsert_company(con, {"name": name, "website": f"https://{host}/",
                                                      "description": snip[:300], "found_by": f"search: {kw}"}, "search")
                        added += bool(cid)
            db.mark_done(con, "discover-search", q)
            con.commit()
        if limit and added >= limit:
            break
        log(f"search: '{kw}' done")
    log(f"search: {added} company mentions found")


# ---------------- files ----------------
NAME_COLS = ["company name", "company_name", "company", "organization", "organisation", "name", "brand"]
COLS = {"website": ["website", "url", "domain", "web"], "email": ["email", "general email"], "phone": ["phone", "mobile"],
        "linkedin_url": ["linkedin"], "facebook_url": ["facebook"], "city": ["city", "district"],
        "description": ["business description", "description", "short profile"], "industry": ["industry"]}


def files(ctx, limit=0):
    import pandas as pd
    for f in ctx.s.sources.import_files:
        path = f if os.path.isabs(f) else os.path.join(ROOT, f)
        if not os.path.exists(path):
            ctx.log(f"import: {f} not found, skipped")
            continue
        if path.lower().endswith((".xlsx", ".xls")):
            sheets = pd.read_excel(path, sheet_name=None, dtype=str)
            df = max(sheets.values(), key=len)
        else:
            df = pd.read_csv(path, dtype=str, encoding="utf-8-sig")
        if limit:
            df = df.head(limit)
        lower = {c.lower().strip(): c for c in df.columns}
        ncol = next((lower[c] for c in NAME_COLS if c in lower), None)
        if not ncol:
            ctx.log(f"import: {f} has no company name column, skipped")
            continue
        label = os.path.basename(path)
        n = 0
        for _, r in df.iterrows():
            rec = {"name": r.get(ncol)}
            for field, opts in COLS.items():
                col = next((lower[c] for c in opts if c in lower), None)
                if col and isinstance(r.get(col), str):
                    rec[field] = r.get(col)
            if isinstance(rec["name"], str) and db.upsert_company(ctx.con, rec, f"file:{label}"):
                n += 1
        ctx.con.commit()
        ctx.log(f"import: {n} companies from {label}")


ALL = {"search": search, "ecab": ecab, "basis": basis, "files": files}
