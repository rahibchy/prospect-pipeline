"""Prospect and contact data for the prospect list: cleaning, merging duplicate people, choosing the main contact."""
import os
import re
import sqlite3
import sys


ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from prospector import names, settings as settings_mod  # noqa: E402
from prospector.web import norm_phone  # noqa: E402

LEVELS = {6: "C-level", 5: "Head / Director", 4: "Senior manager", 3: "Manager",
          2: "Assistant manager / Specialist", 1: "Executive / Officer", 0: "Entry level"}
KNOWN = ("Web search", "e-CAB directory", "BASIS directory")

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
BAD_EMAIL = re.compile(r"(example\.|sentry|wixpress|\.png$|\.jpg$|\.webp$|@2x|domain\.com|email\.com$)", re.I)


GENERIC = re.compile(r"^(info|contact|hello|support|sales|marketing|care|customercare|help|admin|office|business)@")


def emails(*texts, limit=2):
    out = []
    for t in texts:
        for e in EMAIL.findall(str(t or "")):
            e = e.strip(".").lower()
            if e not in out and not BAD_EMAIL.search(e):
                out.append(e)
    out.sort(key=lambda e: not GENERIC.match(e))      # info@ / sales@ first: safest first contact
    return ", ".join(out[:limit])


def show_phone(p):
    """One readable format: +880 1711-000000 (mobile), +880 9610-000000 (IP line), 16xxx (short hotline)."""
    d = re.sub(r"\D", "", norm_phone(p))
    if not d:
        return ""
    if d.startswith("0") and len(d) in (10, 11):
        d = "88" + d
    if d.startswith("880") and len(d) == 13:
        return f"+880 {d[3:7]}-{d[7:]}"
    if d.startswith("880") and 11 <= len(d) <= 12:
        return f"+880 {d[3:]}"
    return d


def phones(*texts, limit=2):
    out = []
    for t in texts:
        for p in re.split(r"[;,/|]+", str(t or "")):
            s = show_phone(p) if p.strip() else ""
            if re.search(r"12345|345678|000000|999999", re.sub(r"\D", "", s)):
                continue                                   # template numbers left on websites
            if s and s not in out:
                out.append(s)
    return ", ".join(out[:limit])


def short_url(url):
    u = re.sub(r"^https?://(www\.)?", "", (url or "").strip()).rstrip("/")
    return u


def talking_points(r):
    pts = []
    if r["chat_widgets"]:
        pts.append(f"Live chat on website ({r['chat_widgets']})")
    if r["whatsapp"] or r["messenger_link"]:
        pts.append("WhatsApp / Messenger chat link")
    if r["hotline_numbers"]:
        pts.append(f"Customer hotline {r['hotline_numbers'].split(';')[0].strip()}")
    if r["android_app"] or r["ios_app"]:
        pts.append("Mobile app")
    if (r["product_urls"] or 0) >= 50:
        pts.append(f"{r['product_urls']:,} product pages")
    if (r["outlet_mentions"] or 0) >= 3:
        pts.append("Physical outlets or branches")
    nets = [n for k, n in [("facebook_on_site", "Facebook"), ("instagram_on_site", "Instagram"),
                           ("youtube_on_site", "YouTube"), ("tiktok_on_site", "TikTok"),
                           ("linkedin_on_site", "LinkedIn")] if r[k]]
    if nets:
        pts.append("Social: " + ", ".join(nets))
    return "; ".join(pts)


def what_they_do(r):
    t = (r["meta_description"] or r["description"] or r["page_title"] or "").strip()
    t = re.sub(r"\s+", " ", t)
    return t if len(t) <= 180 else t[:177].rsplit(" ", 1)[0] + "..."


def lead_with(z, d):
    if z - d >= 3:
        return "CX platform"
    if d - z >= 3:
        return "Social listening"
    return "Both"


def priority(score):
    return "A" if score >= 19 else ("B" if score >= 16 else "C")


def confidence(company, k, cc):
    """How sure we are the person works at this company today."""
    if k["source"] != "web search":
        return "High"
    host = re.sub(r"^https?://", "", k["linkedin_url"] or "").split("/")[0]
    m = re.match(r"^([a-z]{2})\.linkedin\.com$", host)
    if m and m.group(1) != cc:
        return "Check location"
    title = f" {names.norm_name(k['title'])} "
    variants = {names.norm_name(company), names.norm_name(names.short_name(company))}
    if any(v and f" {v} " in title for v in variants):
        return "High"
    return "Medium"


def load_data(s, top):
    con = sqlite3.connect(f"file:{s.storage.database}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    comps = con.execute(
        "SELECT c.*, sc.cx, sc.listening, sc.total, e.chat_widgets, e.whatsapp, e.messenger_link, "
        "e.hotline_numbers, e.android_app, e.ios_app, e.product_urls, e.outlet_mentions, e.facebook_on_site, "
        "e.instagram_on_site, e.youtube_on_site, e.tiktok_on_site, e.linkedin_on_site, e.public_emails, "
        "e.public_phones, e.contact_page, e.page_title, e.meta_description, cr.status AS search_status "
        "FROM companies c JOIN scores sc ON sc.company_id=c.id LEFT JOIN evidence e ON e.company_id=c.id "
        "LEFT JOIN contact_runs cr ON cr.company_id=c.id "
        "WHERE c.excluded=0 ORDER BY sc.total DESC, c.name LIMIT ?", (top,)).fetchall()
    ids = [c["id"] for c in comps]
    people = con.execute(
        f"SELECT * FROM contacts WHERE company_id IN ({','.join('?' * len(ids))}) AND is_current=1", ids).fetchall()
    run_date = (con.execute("SELECT MAX(checked_at) FROM contact_runs").fetchone()[0] or "")[:10]
    con.close()
    return comps, people, run_date


def rejected():
    path = os.path.join(ROOT, "tools", "contacts_rejected.csv")
    if not os.path.exists(path):
        return set()
    with open(path, encoding="utf-8") as f:
        return {line.split(",", 1)[0].strip().lower() for line in f.readlines()[1:] if line.strip()}


def tidy(text):
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    return t.title() if t.isupper() and len(t) > 3 else t


HONORIFICS = {"md", "mohammad", "mohammed", "muhammad", "mohd", "mr", "mrs", "ms", "dr", "engr", "engn", "eng", "m", "sk"}


def person_key(name):
    return {t for t in re.sub(r"[^a-z ]+", " ", (name or "").lower()).split() if t not in HONORIFICS and len(t) > 1}


def same_person(a, b):
    ka, kb = person_key(a), person_key(b)
    shared = ka & kb
    return bool(shared) and (ka == kb or (len(shared) >= 2 and (ka <= kb or kb <= ka)))


def merge_same_person(ppl):
    """One row per person: a LinkedIn match who is also the directory owner gets the owner's phone and email."""
    groups = []
    for p in ppl:
        for g in groups:
            if any(same_person(p["name"], q["name"]) for q in g):
                g.append(p)
                break
        else:
            groups.append([p])
    out = []
    for g in groups:
        web = sorted([q for q in g if q["src"] == "Web search"],
                     key=lambda q: (q["conf"] != "High", -(q["k"]["rank_score"] or 0)))
        base = dict(web[0] if web else g[0])
        for q in g:
            base["email"] = base["email"] or q["email"]
            base["phone"] = base["phone"] or q["phone"]
        srcs = []
        for q in g:
            if q["src"] not in srcs:
                srcs.append(q["src"])
        base["src"] = " + ".join(sorted(srcs, key=lambda x: KNOWN.index(x) if x in KNOWN else 9))
        if any(q["src"] != "Web search" for q in g):
            base["conf"] = "High"          # the company listed this person itself
        out.append(base)
    return out


def build_rows(s, comps, people):
    cc = s.target.country_code
    skip = rejected()
    by_company = {}
    seen_li = {}
    for k in people:
        if k["linkedin_url"] and k["linkedin_url"].lower() in skip:
            continue
        by_company.setdefault(k["company_id"], []).append(k)
    comp_rows, contact_rows = [], []
    for rank, c in enumerate(comps, 1):
        ppl = []
        for k in by_company.get(c["id"], []):
            conf = confidence(c["name"], k, cc)
            if k["source"] == "web search":
                role = "Marketing" if k["kind"] == "marketing" else "Founder / CEO"
                level = LEVELS.get(k["seniority"], "") if k["kind"] == "marketing" else ""
                src = "Web search"
            else:
                role, level, src = "Owner (directory)", "", f"{k['source']} directory"
            ppl.append({"k": k, "conf": conf, "role": role, "level": level, "src": src, "name": tidy(k["name"]),
                        "title": tidy(k["title"]), "email": k["email"] or "", "phone": k["phone"] or "",
                        "linkedin": k["linkedin_url"] or ""})
        ppl = merge_same_person(ppl)
        # One LinkedIn profile, one company: keep it where the title names the company.
        for p in ppl:
            li = p["linkedin"].lower()
            if li:
                prev = seen_li.get(li)
                if prev is None or (p["conf"] == "High" and prev["conf"] != "High"):
                    if prev is not None:
                        prev["drop"] = True
                    seen_li[li] = p
                else:
                    p["drop"] = True

        def order(p):
            k = p["k"]
            hi = p["conf"] == "High"
            if p["role"] == "Marketing" and hi and k["seniority"] >= 3:
                tier = 0
            elif p["role"] == "Founder / CEO" and hi:
                tier = 1
            elif p["role"] == "Marketing" and hi:
                tier = 2
            elif p["role"] == "Owner (directory)" or p["email"] or p["phone"]:
                tier = 3
            else:
                tier = 4
            return (tier, -(k["seniority"] or 0), -(k["rank_score"] or 0))
        ppl.sort(key=order)
        c_dict = {"rank": rank, "c": c, "people": ppl}
        comp_rows.append(c_dict)
    # Apply drops after every company is seen.
    for cd in comp_rows:
        cd["people"] = [p for p in cd["people"] if not p.get("drop")]
        for p in cd["people"]:
            contact_rows.append((cd, p))
    return comp_rows, contact_rows
