"""
Finds marketing decision-makers for a company from public LinkedIn search results.

Nothing is fetched from LinkedIn itself: only what search engines show (name, headline,
snippet, profile link). A person is kept only if:
  - the company appears in their headline or snippet (never only in their name or URL),
  - they look based in the target country (country LinkedIn subdomain, or the country named),
  - their headline has a marketing role word, or they are a top executive (kept as a fallback).
Former staff ("Ex-", "Former") are kept but flagged and ranked last.
"""
import re

from . import db, names

SENIORITY = [
    (6, r"\b(chief marketing|cmo|chief brand|chief growth|chief communications?|chief commercial|chief digital)\b"),
    (5, r"\b(head of|director|vice president|vp|general manager|gm|sr\.? general manager|senior general manager)\b"),
    (4, r"\b(deputy general manager|dgm|agm|assistant general manager|senior manager|sr\.? manager|lead|principal)\b"),
    (3, r"\b(manager|incharge|in-charge)\b"),
    (2, r"\b(deputy manager|assistant manager|specialist|strategist)\b"),
    (1, r"\b(executive|officer|associate|coordinator|analyst)\b"),
    (0, r"\b(intern|trainee|student|aspiring|fresher)\b"),
]
EXECUTIVE = re.compile(r"\b(ceo|founder|co-founder|managing director|md|owner|chairman|proprietor|country manager|"
                       r"country lead|chief executive|director)\b", re.I)
COUNTRY_SUBDOMAINS = re.compile(r"^([a-z]{2})\.linkedin\.com$")
ROLE_GAP = (r"(?:head|of|the|and|marketing|brand|brands|manager|management|senior|sr|junior|lead|director|executive|"
            r"officer|assistant|asst|deputy|general|gm|agm|dgm|sales|digital|product|communications?|growth|chief|"
            r"cmo|vp|vice|president|associate|specialist|team|trade|media|pr|content|social|regional|country|national)")
FOREIGN = re.compile(r"\b(UK|USA|US|United States|India|Pakistan|Nepal|Sri Lanka|Singapore|Malaysia|UAE|Dubai|"
                     r"Saudi|Qatar|China|Japan|Korea|Vietnam|Indonesia|Thailand|Philippines|Australia|Canada|"
                     r"Germany|Europe|EMEA|Africa|Kenya|Nigeria|Egypt|Turkey|Afghanistan)\b")


def _norm(text):
    t = (text or "").lower().replace("&", " and ")
    return " " + re.sub(r"\s+", " ", re.sub(r"[^a-z0-9ঀ-৿@]+", " ", t)).strip() + " "


def seniority(headline):
    # "Deputy General Manager" must not count as "General Manager".
    h = re.sub(r"\b(deputy|assistant|asst\.?)\s+general manager\b", "agm", headline.lower())
    for level, pat in SENIORITY:
        if re.search(pat, h):
            # "Deputy/Assistant Manager" must not count as "Manager".
            if level == 3 and re.search(SENIORITY[4][1], h):
                return 2
            return level
    return 1


def parse_result(r):
    """Split a LinkedIn search result into (name, headline, profile_url) or None."""
    url = r.get("url", "")
    m = re.search(r"https?://([a-z]{2,3}\.)?linkedin\.com/in/([^/?#]+)", url, re.I)
    if not m:
        return None
    profile = f"https://{(m.group(1) or 'www.').lower()}linkedin.com/in/{m.group(2).lower()}"
    # Bing titles sometimes run into the next result ("...LinkedInJane Doe - ..."): cut at "LinkedIn".
    title = re.split(r"\s*[|\-–]?\s*LinkedIn", r.get("title", ""))[0]
    parts = [p.strip(" |-–") for p in re.split(r"\s+[-–|]\s+|\s+-\s*\||\|\s+", title)]
    parts = [p for p in parts if p]
    if not parts:
        return None
    name = re.sub(r"\s+", " ", parts[0]).strip()
    headline = " - ".join(parts[1:]).strip()
    headline = re.sub(r"\s*(\.\.\.|…).*$", "", headline).strip(" -|")   # text run in from the next result
    if not name or len(name) > 60 or "linkedin" in name.lower():
        return None
    return name, headline, profile


def company_variants(company_name):
    forms = (names.norm_name(company_name), names.norm_name(names.short_name(company_name)),
             names.short_name(company_name).lower())
    return {v for v in forms if v and len(v) >= 2}


def judge_person(company_name, name, headline, snippet, profile, settings):
    """Returns a dict describing the person's fit, or None to drop them."""
    variants = company_variants(company_name)
    name_n = _norm(name)
    head_n = _norm(headline)
    snip_n = _norm(snippet).replace(name_n, " ")             # the snippet often repeats the person's name
    at_pattern = lambda text: any(re.search(rf"(\bat|@|experience:?|অভিজ্ঞতা:?)\s*{re.escape(v)}\b", text.lower())
                                  for v in variants)
    first_words = {v.split()[0] for v in variants if v.split()}
    if any(f" {v} " in name_n for v in variants) or any(f" {w} " in name_n for w in first_words if len(w) >= 3):
        # The company name overlaps the person's name ("Jane Acme", "Rahim Khan" for
        # Khan Traders): only an explicit "at Acme" / "@ Acme" in the headline counts.
        if not at_pattern(headline):
            return None
    # Only a strong match counts: the company in the job title, or "at / @ / Experience: Company"
    # in the snippet. A company merely mentioned in a career summary is usually a past or other employer.
    hit_head = any(f" {v} " in head_n for v in variants)
    if not (hit_head or at_pattern(snippet)):
        return None

    # Country: a country LinkedIn subdomain (bd.linkedin.com) settles it. A plain www profile must
    # name the country or one of its cities, otherwise multinationals return their global staff.
    cc = settings.target.country_code
    sub = COUNTRY_SUBDOMAINS.match(re.sub(r"^https?://", "", profile).split("/")[0])
    place_words = [settings.target.country] + list(getattr(settings.target, "cities", []))
    named_here = any(re.search(rf"\b{re.escape(w.lower())}\b", (headline + " " + snippet).lower()) for w in place_words)
    if sub and sub.group(1) != cc and not named_here:
        return None
    if not sub and not named_here:
        return None

    # A headline naming another country ("Head of Marketing @ Acme UK") is someone abroad.
    if FOREIGN.search(headline) and not re.search(rf"\b{re.escape(settings.target.country)}\b", headline, re.I):
        return None

    # The marketing role must be in the job title itself; a role word elsewhere in the snippet
    # (e.g. a territory sales manager whose page mentions "trade marketing") does not count.
    words = settings.contacts.role_words
    # Remove the company's own name first, so "Territory Manager at Acme Digital"
    # does not count as a "digital" role.
    title_only = head_n
    for v in sorted(variants, key=len, reverse=True):
        title_only = title_only.replace(f" {_norm(v).strip()} ", " ")
    long_name = _norm(company_name).strip()
    for n_ in range(len(long_name.split()), 0, -1):          # truncated names: "Acme Digita"
        title_only = title_only.replace(" " + " ".join(long_name.split()[:n_]) + " ", " ")
    role = 2 if any(re.search(rf"\b{re.escape(w)}\b", title_only) for w in words) else 0
    is_exec = bool(EXECUTIVE.search(headline))
    if role == 0 and not is_exec:
        return None
    # Former staff of THIS company only: "Ex-Head of Marketing at Acme Pay", "Former Brand Manager, Acme Pay",
    # "Ex Acme Pay". A past employer elsewhere ("Brand Manager at Globex, Ex Initech") does not count.
    gap = rf"(\s+{ROLE_GAP})*"            # only job-title words may sit between "Ex" and the company
    former = any(re.search(rf"\b(ex|former|formerly|previously){gap}\s+(at\s+|@\s*)?{re.escape(v)}\b",
                           " " + head_n + " " + snip_n) for v in variants)
    level = seniority(headline) if headline else 1
    if is_exec:
        level = max(level, 5)
    rank = role * 20 + level * 5 + (0 if former else 15) + (3 if is_exec and role == 0 else 0)
    return {"role_match": role, "seniority": level,
            "is_current": 0 if former else 1, "kind": "marketing" if role else "executive", "rank_score": rank}


def queries(company_name, settings):
    short = names.short_name(company_name)
    c = settings.target.country
    return [f"{short} head of marketing linkedin {c}",
            f"{short} brand manager linkedin {c}",
            f"{short} marketing manager linkedin {c}",
            f"{short} {c} linkedin CEO founder marketing"]      # small companies: the founder decides


def find_people(search, company_name, settings, min_found=2, headlines=None):
    """Runs searches for one company. Returns (people, n_queries, status).
    `headlines`, if given, is filled with every profile seen, kept or not."""
    people, n, failed = {}, 0, 0
    for i, q in enumerate(queries(company_name, settings)):
        marketing = sum(1 for p in people.values() if p["role_match"])
        if i == 2 and marketing >= min_found:
            break                                   # third search only if the first two found too few
        if i == 3 and marketing:
            break                                   # fourth (founder/CEO) search only if no marketing person yet
        status, results = search.query(q, "people", settings.contacts.refresh_days)
        n += 1
        failed += status == "failed"
        for r in results:
            parsed = parse_result(r)
            if not parsed:
                continue
            name, headline, profile = parsed
            cut_off = re.search(r"\.\.\.|…", r.get("title", "").split("LinkedIn")[0])   # may lose the company's name
            if headlines is not None and not cut_off:
                headlines[profile] = headline
            verdict = judge_person(company_name, name, headline, r.get("snippet", ""), profile, settings)
            if not verdict:
                continue
            key = profile
            if key not in people or people[key]["rank_score"] < verdict["rank_score"]:
                people[key] = {"name": name, "title": headline, "linkedin_url": profile,
                               "snippet": r.get("snippet", "")[:300], "source_url": profile, **verdict}
    status = "failed" if failed == n else ("partial" if failed else "ok")
    return sorted(people.values(), key=lambda p: -p["rank_score"]), n, status


def save_people(con, company_id, people, keep):
    for p in people[:keep]:
        key = p["linkedin_url"] or names.norm_name(p["name"])
        con.execute(
            "INSERT INTO contacts (company_id, name, name_key, title, linkedin_url, seniority, role_match, "
            "is_current, kind, source, source_url, snippet, rank_score, found_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(company_id, name_key) DO UPDATE SET title=excluded.title, seniority=excluded.seniority, "
            "role_match=excluded.role_match, is_current=excluded.is_current, "
            "kind=excluded.kind, snippet=excluded.snippet, rank_score=excluded.rank_score, found_at=excluded.found_at",
            (company_id, p["name"], key, p["title"], p["linkedin_url"], p["seniority"], p["role_match"],
             p["is_current"], p["kind"], "web search", p["source_url"], p["snippet"],
             p["rank_score"], db.now()))
    for p in people[keep:]:             # former staff rank last and are cut: still mark a person stored earlier
        if not p["is_current"]:
            con.execute("UPDATE contacts SET is_current=0 WHERE company_id=? AND name_key=?",
                        (company_id, p["linkedin_url"] or names.norm_name(p["name"])))


def mark_moved(con, company_id, company_name, people, headlines):
    """A stored person whose headline named this company and now names another employer has left.
    Not being found again proves nothing, so only that case is marked."""
    variants = company_variants(company_name)
    here = lambda text: any(f" {_norm(v).strip()} " in _norm(text) for v in variants)
    kept = {p["linkedin_url"] for p in people}
    first_words = {_norm(v).split()[0] for v in variants if _norm(v).split()}
    for row in con.execute("SELECT id, title, linkedin_url FROM contacts WHERE company_id=? AND is_current=1 "
                           "AND source='web search'", (company_id,)).fetchall():
        new = headlines.get(row["linkedin_url"])
        if not new or row["linkedin_url"] in kept or not here(row["title"]) or here(new):
            continue
        at = set(re.findall(r"(?:\bat |@ ?)(\w+)", _norm(new)))
        if at and not at & first_words:             # "at Acme" may be "Acme Foods" written short
            con.execute("UPDATE contacts SET is_current=0 WHERE id=?", (row["id"],))
