"""SQLite store. One row per company (merged across sources), plus evidence, contacts, scores and a search cache."""
import json
import sqlite3
import time

from . import names

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL, norm_name TEXT, domain TEXT DEFAULT '', website TEXT DEFAULT '',
    linkedin_url TEXT DEFAULT '', facebook_url TEXT DEFAULT '', phone TEXT DEFAULT '', email TEXT DEFAULT '',
    city TEXT DEFAULT '', address TEXT DEFAULT '', description TEXT DEFAULT '', industry TEXT DEFAULT '',
    founded TEXT DEFAULT '', sources TEXT DEFAULT '', found_by TEXT DEFAULT '',
    excluded INTEGER DEFAULT 0, exclude_reason TEXT DEFAULT '',
    website_checked_at TEXT DEFAULT '', first_seen TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_companies_norm ON companies(norm_name);
CREATE INDEX IF NOT EXISTS ix_companies_domain ON companies(domain);

CREATE TABLE IF NOT EXISTS source_items (
    source TEXT, item_id TEXT, company_id INTEGER, raw_json TEXT, fetched_at TEXT,
    PRIMARY KEY (source, item_id)
);

CREATE TABLE IF NOT EXISTS evidence (
    company_id INTEGER PRIMARY KEY,
    url_tried TEXT, site_status TEXT, final_url TEXT, page_title TEXT, meta_description TEXT,
    chat_widgets TEXT, whatsapp TEXT, messenger_link TEXT, hotline_numbers TEXT, android_app TEXT, ios_app TEXT,
    outlet_mentions INTEGER, sitemap_urls INTEGER, product_urls INTEGER,
    facebook_on_site TEXT, instagram_on_site TEXT, youtube_on_site TEXT, linkedin_on_site TEXT, tiktok_on_site TEXT,
    public_emails TEXT, public_phones TEXT, contact_page TEXT, error TEXT, checked_at TEXT
);

CREATE TABLE IF NOT EXISTS contacts (
    id INTEGER PRIMARY KEY,
    company_id INTEGER, name TEXT, name_key TEXT, title TEXT, linkedin_url TEXT DEFAULT '',
    seniority INTEGER DEFAULT 0, role_match INTEGER DEFAULT 0, company_match TEXT, is_current INTEGER DEFAULT 1,
    email TEXT DEFAULT '', phone TEXT DEFAULT '', kind TEXT, source TEXT, source_url TEXT, snippet TEXT,
    rank_score INTEGER DEFAULT 0, found_at TEXT,
    UNIQUE (company_id, name_key)
);

CREATE TABLE IF NOT EXISTS contact_runs (
    company_id INTEGER PRIMARY KEY, checked_at TEXT, queries INTEGER, found INTEGER, status TEXT
);

CREATE TABLE IF NOT EXISTS scores (
    company_id INTEGER PRIMARY KEY, cx INTEGER, listening INTEGER, total INTEGER, reasons TEXT,
    judge_cx TEXT DEFAULT '', judge_listening TEXT DEFAULT '', judge_reason TEXT DEFAULT '', judged_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS search_cache (
    provider TEXT, query TEXT, kind TEXT, status TEXT, results_json TEXT, fetched_at TEXT,
    PRIMARY KEY (provider, query)
);

CREATE TABLE IF NOT EXISTS runs (
    step TEXT, key TEXT, done_at TEXT, PRIMARY KEY (step, key)
);
"""

FILLABLE = ["website", "linkedin_url", "facebook_url", "phone", "email", "city", "address",
            "description", "industry", "founded"]


def now():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def connect(path):
    con = sqlite3.connect(path, timeout=120)
    con.row_factory = sqlite3.Row
    # WAL: a reader never blocks a writer, and writes wait their turn instead of failing.
    con.execute("PRAGMA busy_timeout=120000")
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(SCHEMA)
    return con


def find_company(con, name, website=""):
    d = names.domain_of(website)
    if names.is_company_domain(d):
        row = con.execute("SELECT * FROM companies WHERE domain=?", (d,)).fetchone()
        if row:
            return row
    n = names.norm_name(name)
    if n:
        rows = con.execute("SELECT * FROM companies WHERE norm_name=?", (n,)).fetchall()
        # Same name but a different real domain is a different company.
        for r in rows:
            if not r["domain"] or not names.is_company_domain(d) or r["domain"] == d:
                return r
    return None


def upsert_company(con, rec, source):
    """rec: dict with 'name' and any FILLABLE fields. Existing values are kept; empty ones are filled."""
    name = (rec.get("name") or "").strip()
    if not name:
        return None
    rec = {k: (str(v).strip() if v is not None else "") for k, v in rec.items()}
    website = rec.get("website", "")
    d = names.domain_of(website)
    if not names.is_company_domain(d):
        if "facebook.com" in d and not rec.get("facebook_url"):
            rec["facebook_url"] = website
        website, d = "", ""
        rec["website"] = ""
    row = find_company(con, name, website)
    t = now()
    if row:
        sets, vals = [], []
        for f in FILLABLE:
            if rec.get(f) and not row[f]:
                sets.append(f"{f}=?"); vals.append(rec[f])
        if d and not row["domain"] and not con.execute("SELECT 1 FROM companies WHERE domain=?", (d,)).fetchone():
            sets.append("domain=?"); vals.append(d)
        srcs = [s for s in row["sources"].split(",") if s]
        if source not in srcs:
            sets.append("sources=?"); vals.append(",".join(srcs + [source]))
        if sets:
            sets.append("updated_at=?"); vals.append(t)
            con.execute(f"UPDATE companies SET {', '.join(sets)} WHERE id=?", (*vals, row["id"]))
        return row["id"]
    cols = ["name", "norm_name", "domain", "sources", "found_by", "first_seen", "updated_at"] + FILLABLE
    vals = [name, names.norm_name(name), d, source, rec.get("found_by", source), t, t] + [rec.get(f, "") for f in FILLABLE]
    cur = con.execute(f"INSERT INTO companies ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", vals)
    return cur.lastrowid


def save_source_item(con, source, item_id, company_id, raw):
    con.execute("INSERT OR REPLACE INTO source_items VALUES (?,?,?,?,?)",
                (source, str(item_id), company_id, json.dumps(raw, ensure_ascii=False)[:20000], now()))


def mark_done(con, step, key):
    con.execute("INSERT OR REPLACE INTO runs VALUES (?,?,?)", (step, key, now()))


def done_within(con, step, key, days):
    row = con.execute("SELECT done_at FROM runs WHERE step=? AND key=?", (step, key)).fetchone()
    return bool(row) and row["done_at"] >= time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))


def older_than(days):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
