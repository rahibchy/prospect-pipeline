"""Pipeline steps after discovery: find websites, collect evidence, score, find contacts."""
import re
from concurrent.futures import ThreadPoolExecutor, as_completed

from . import contacts, db, names, web


# ---------------- find missing websites ----------------
def find_websites(ctx, limit=0):
    """Companies found without a website (e.g. from LinkedIn): search for their official site."""
    s, con = ctx.s, ctx.con
    rows = con.execute("SELECT id, name FROM companies WHERE excluded=0 AND website='' AND website_checked_at='' "
                       "ORDER BY id").fetchall()
    if limit:
        rows = rows[:limit]
    found = 0
    for r in rows:
        short = names.short_name(r["name"])
        status, results = ctx.search.query(f"{short} {s.target.country} official website", "company")
        if status == "failed":
            continue
        norm = names.norm_name(r["name"])
        tokens = [t for t in norm.split() if len(t) >= 3]
        cc, country = s.target.country_code, s.target.country.lower()
        for res in results:
            d = names.domain_of(res["url"])
            label = d.split(".")[0].replace("-", "")
            # One shared word is not enough ("Dhaka Foods" is not "dhakabank"): both must start the same way.
            joined = norm.replace(" ", "")
            name_match = tokens and len(label) >= 3 and (label.startswith(joined) or joined.startswith(label))
            # A partial name match ("acme" for Acme FinTech) must also look local:
            # a country domain, or the country named in the result. A full match stands on its own.
            local = d.endswith(f".{cc}") or country in f"{res['title']} {res['snippet']}".lower()
            exact = label == joined
            if names.is_company_domain(d) and name_match and (exact or local):
                if not con.execute("SELECT 1 FROM companies WHERE domain=? AND id<>?", (d, r["id"])).fetchone():
                    con.execute("UPDATE companies SET website=?, domain=? WHERE id=?", (f"https://{d}/", d, r["id"]))
                    found += 1
                break
        con.execute("UPDATE companies SET website_checked_at=? WHERE id=?", (db.now(), r["id"]))
        con.commit()
    ctx.log(f"websites: looked up {len(rows)} companies without a website, found {found}")


# ---------------- website evidence ----------------
def enrich(ctx, limit=0, workers=20):
    con = ctx.con
    cutoff = db.older_than(ctx.s.sources.refresh_days)
    rows = con.execute(
        "SELECT c.id, c.name, c.website FROM companies c LEFT JOIN evidence e ON e.company_id=c.id "
        "WHERE c.excluded=0 AND c.website<>'' AND (e.checked_at IS NULL OR e.checked_at<? "
        "OR e.site_status IN ('unreachable', 'script error')) ORDER BY c.id",        # may have been our connection
        (cutoff,)).fetchall()
    if limit:
        rows = rows[:limit]
    ctx.log(f"evidence: checking {len(rows)} websites")
    done = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(web.site_evidence, r["website"]): r for r in rows}
        try:
            for f in as_completed(futs):
                r = futs[f]
                try:
                    ev = f.result()
                except Exception as e:
                    ev = {"site_status": "script error", "error": type(e).__name__}
                ev["checked_at"] = db.now()
                cols = list(ev)
                con.execute(f"INSERT OR REPLACE INTO evidence (company_id, {', '.join(cols)}) "
                            f"VALUES (?, {', '.join('?' * len(cols))})", (r["id"], *[ev[c] for c in cols]))
                li = ev.get("linkedin_on_site", "")
                if "linkedin.com/company/" in li:
                    con.execute("UPDATE companies SET linkedin_url=? WHERE id=? AND linkedin_url=''", (li.split("?")[0], r["id"]))
                fb = ev.get("facebook_on_site", "")
                if fb:
                    con.execute("UPDATE companies SET facebook_url=? WHERE id=? AND facebook_url=''", (fb, r["id"]))
                done += 1
                if done % 50 == 0:
                    con.commit()
                    ctx.log(f"evidence: {done}/{len(rows)}")
        except KeyboardInterrupt:
            ex.shutdown(wait=False, cancel_futures=True)     # otherwise every queued site is still visited
            raise
    con.commit()
    ctx.log(f"evidence: {done} websites checked")


# ---------------- score ----------------
QUERY_HEAVY = re.compile(r"e-?commerce|online shop|e-?shop|delivery|courier|logistics|travel|\btour|\bbank|fintech|"
                         r"payment|wallet|insurance|\bisps?\b|internet|broadband|telecom|hospital|health|clinic|pharmacy|"
                         r"education|edtech|school|university|\bride|booking|real estate|marketplace", re.I)
CONSUMER = re.compile(r"brand|fmcg|food|beverage|drink|snack|fashion|clothing|lifestyle|cosmetic|beauty|skin|"
                      r"electronics|appliance|mobile phone|smartphone|furniture|footwear|shoe|retail|restaurant|"
                      r"grocery|super ?shop|jewel|telecom|\bbank|motor|bike|paint", re.I)


def score(ctx):
    s, con = ctx.s, ctx.con
    excl = [w.lower() for w in s.target.exclude_keywords]
    n_ex = 0
    for c in con.execute("SELECT * FROM companies").fetchall():
        text = f"{c['name']} {c['description']} {c['industry']}".lower()
        bad = next((w for w in excl if re.search(rf"\b{re.escape(w)}\b", text)), None)
        if bad and not c["excluded"]:
            con.execute("UPDATE companies SET excluded=1, exclude_reason=? WHERE id=?", (f"matches '{bad}'", c["id"]))
            n_ex += 1
        elif not bad and c["excluded"] and c["exclude_reason"].startswith("matches"):
            con.execute("UPDATE companies SET excluded=0, exclude_reason='' WHERE id=?", (c["id"],))

    rows = con.execute(
        "SELECT c.*, e.site_status, e.chat_widgets, e.whatsapp, e.messenger_link, e.hotline_numbers, e.android_app, "
        "e.ios_app, e.product_urls, e.outlet_mentions, e.facebook_on_site, e.instagram_on_site, e.youtube_on_site, "
        "e.linkedin_on_site, e.tiktok_on_site, e.public_emails, e.public_phones, e.page_title, e.meta_description "
        "FROM companies c LEFT JOIN evidence e ON e.company_id=c.id WHERE c.excluded=0").fetchall()
    for r in rows:
        z, d, why = 0, 0, []
        text = " ".join(str(r[k] or "") for k in ["name", "description", "industry", "page_title", "meta_description"])
        alive = r["site_status"] == "alive"
        if r["chat_widgets"]:
            z += 3; why.append(f"chat tool: {r['chat_widgets']}")
        if r["whatsapp"] or r["messenger_link"]:
            z += 2; why.append("WhatsApp/Messenger link")
        if r["hotline_numbers"]:
            z += 2; why.append(f"hotline {r['hotline_numbers'][:20]}")
        if r["android_app"] or r["ios_app"]:
            z += 2; d += 1; why.append("mobile app")
        prods = r["product_urls"] or 0
        if prods >= 50:
            z += 2 + (prods >= 500); why.append(f"{prods} product pages")
        if QUERY_HEAVY.search(text):
            z += 2; why.append("query-heavy sector")
        socials = sum(bool(r[f"{n}_on_site"]) for n in ["facebook", "instagram", "youtube", "linkedin", "tiktok"])
        if socials:
            d += min(socials, 4); why.append(f"{socials} social profiles")
        if r["instagram_on_site"] or r["tiktok_on_site"]:
            d += 1
        if CONSUMER.search(text):
            d += 2; why.append("consumer brand signals")
        if (r["outlet_mentions"] or 0) >= 3:
            d += 2; z += 1; why.append("outlets/branches")
        if alive:
            z += 1; d += 1
        elif r["site_status"] and r["site_status"] != web.SKIPPED:
            z -= 2; d -= 2; why.append(f"website {r['site_status']}")
        if r["linkedin_url"]:
            d += 1
        if len([x for x in r["sources"].split(",") if x]) >= 2:
            z += 1; d += 1; why.append(f"in {r['sources']}")
        con.execute("INSERT INTO scores (company_id, cx, listening, total, reasons) VALUES (?,?,?,?,?) "
                    "ON CONFLICT(company_id) DO UPDATE SET cx=excluded.cx, listening=excluded.listening, "
                    "total=excluded.total, reasons=excluded.reasons", (r["id"], z, d, z + d, "; ".join(why)))
    con.commit()
    ctx.log(f"score: {len(rows)} companies scored, {n_ex} newly excluded by keywords")


# ---------------- contacts ----------------
def find_contacts(ctx, limit=0):
    s, con = ctx.s, ctx.con
    top = s.contacts.max_companies
    cutoff = db.older_than(s.contacts.refresh_days)
    rows = con.execute(
        "SELECT c.id, c.name FROM companies c JOIN scores sc ON sc.company_id=c.id "
        "LEFT JOIN contact_runs cr ON cr.company_id=c.id "
        "WHERE c.excluded=0 AND (cr.checked_at IS NULL OR cr.checked_at<? OR cr.status<>'ok') "
        "AND c.id IN (SELECT company_id FROM scores JOIN companies ON companies.id=scores.company_id "
        "             WHERE companies.excluded=0 ORDER BY total DESC LIMIT ?) "
        "ORDER BY sc.total DESC", (cutoff, top)).fetchall()
    if limit:
        rows = rows[:limit]
    ctx.log(f"contacts: searching for marketing people at {len(rows)} companies (top {top} by score)")
    for i, r in enumerate(rows, 1):
        headlines = {}
        people, n, status = contacts.find_people(ctx.search, r["name"], s, headlines=headlines)
        contacts.save_people(con, r["id"], people, s.contacts.per_company)
        contacts.mark_moved(con, r["id"], r["name"], people, headlines)
        con.execute("INSERT OR REPLACE INTO contact_runs VALUES (?,?,?,?,?)",
                    (r["id"], db.now(), n, len(people), status))
        con.commit()
        if people:
            best = people[0]
            ctx.log(f"contacts {i}/{len(rows)}: {r['name'][:30]} -> {len(people)} ({best['name']}, {best['title'][:40]})")
        elif i % 10 == 0:
            ctx.log(f"contacts {i}/{len(rows)}")
        if ctx.search.state["gave_up"]:
            ctx.log("contacts: stopping early; search is blocked. The rest is retried next run.")
            break
