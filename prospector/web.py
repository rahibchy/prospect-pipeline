"""Website fetching and evidence extraction (homepage, sitemap, contact page)."""
import re
import threading
from urllib.parse import unquote, urljoin, urlparse
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup

BOT = "ProspectPipeline"
HEADERS = {"User-Agent": f"Mozilla/5.0 (compatible; {BOT}/1.0; +https://github.com/rahibchy/prospect-pipeline)"}
TIMEOUT = (5, 10)
MAX_BYTES = 2_000_000
SKIPPED = "not checked (robots.txt)"

# Script signatures of chat / helpdesk tools. Finding one = the company already handles queries online.
CHAT_SIGNS = {
    "Tawk.to": ("tawk.to",), "Crisp": ("crisp.chat",), "Intercom": ("widget.intercom.io", "intercomcdn"),
    "Zendesk": ("zdassets.com", "zendesk.com/embeddable"), "Zopim": ("zopim",),
    "Freshchat": ("freshchat",), "Freshdesk": ("freshdesk",), "Tidio": ("tidio.co", "tidiochat"),
    "LiveChat": ("livechatinc",), "HubSpot chat": ("hs-scripts", "js.usemessages.com"),
    "Facebook chat plugin": ("customerchat",), "Zoho SalesIQ": ("salesiq",), "Olark": ("olark",),
    "Drift": ("js.driftt.com", "drift.com/"), "JivoChat": ("jivosite", "jivochat"),
    "WhatsApp widget": ("whatsapp-widget", "getbutton.io", "wa-widget"), "Chatwoot": ("chatwoot",),
    "Smartsupp": ("smartsupp",), "Chaport": ("chaport",), "respond.io": ("respond.io",),
    "WATI": ("wati.io",), "ManyChat": ("manychat",),
}
PRODUCT_PATH = re.compile(r"/(product|products|p|item|shop)/", re.I)
HOTLINE = re.compile(r"(?<!\d)(16\d{3}|09\d{9})(?!\d)")                 # BD short codes and 09 numbers
PHONE = re.compile(r"(?<![\d+])(?:\+?880[\s-]?|0)1[3-9]\d{2}[\s-]?\d{6}(?!\d)")  # BD mobiles
PRICE = re.compile(r"(?:\bTk\.?|\bBDT|৳)\s*:?\s*\d[\d,]*", re.I)        # "Tk 16500" is not a hotline
EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
OUTLET = re.compile(r"\b(outlets?|branches|showrooms?|store locator|our stores|find a store)\b", re.I)
BAD_EMAIL = re.compile(r"\.(png|jpe?g|gif|webp|svg)$|example\.|sentry|wixpress|@2x", re.I)

_local = threading.local()


def session():
    if not hasattr(_local, "s"):
        s = requests.Session()
        s.headers.update(HEADERS)
        ad = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
        s.mount("http://", ad); s.mount("https://", ad)
        _local.s = s
    return _local.s


class Page:
    def __init__(self, url, status, text):
        self.url, self.status, self.text = url, status, text


class NotAllowed(Exception):
    """The site's robots.txt asks programs like this one not to read the page."""


_robots = {}


def _robots_for(url):
    """The rules of the site that `url` is on. A missing or unreachable robots.txt sets no rules; a server error on it closes the site."""
    site = "{0.scheme}://{0.netloc}".format(urlparse(url))
    if site not in _robots:
        text, down = "", False
        try:
            r = session().get(site + "/robots.txt", timeout=TIMEOUT)
            down = r.status_code >= 500             # the rules exist but cannot be read: stay out
            if r.status_code == 200:
                got = r.content[:MAX_BYTES].decode("utf-8-sig", "replace")          # -sig drops a leading BOM
                if "<html" not in got[:500].lower():
                    text = got
        except requests.RequestException:
            pass
        rules = RobotFileParser()
        # The standard library reads "*" literally, so "Disallow: /*" would allow everything.
        rules.parse(re.sub(r"(?im)^([ \t]*disallow[ \t]*:[ \t]*)/\*(?=[ \t\r]*(?:#|$))", r"\1/", text).splitlines())
        rules.disallow_all = down
        _robots[site] = (rules, text)
    return _robots[site]


def _check_allowed(url):
    if not _robots_for(url)[0].can_fetch(BOT, url):
        raise NotAllowed(url)


def _decode(raw, content_type, encoding):
    """requests assumes ISO-8859-1 when no charset is sent, which garbles Bangla: ask the page, else UTF-8."""
    if "charset" not in content_type.lower():
        meta = re.search(rb"<meta[^>]+charset=[\"']?([\w-]+)", raw[:4096], re.I)
        encoding = meta.group(1).decode() if meta else "utf-8"
    try:
        return raw.decode(encoding or "utf-8", errors="replace")
    except LookupError:                         # a charset name Python does not know
        return raw.decode("utf-8", errors="replace")


def _fetch(url):
    _check_allowed(url)
    r = session().get(url, timeout=TIMEOUT, allow_redirects=True, stream=True)
    if r.history:
        try:
            _check_allowed(r.url)
        except NotAllowed:
            r.close()
            raise
    raw = b""
    for chunk in r.iter_content(65536):
        raw += chunk
        if len(raw) > MAX_BYTES:
            break
    r.close()
    return Page(r.url, r.status_code, _decode(raw, r.headers.get("content-type", ""), r.encoding))


def get(url):
    try:
        return _fetch(url)
    except requests.exceptions.SSLError:
        raise                                   # a broken certificate is not worked around over plain http
    except requests.RequestException:
        if url.startswith("https://"):
            return _fetch("http://" + url[8:])
        raise


def norm_url(u):
    u = (u or "").strip().split(",")[0].split(" ")[0]
    u = re.sub(r"^https?://www(?=https?://)", "", u)
    if not u or "facebook.com" in u.lower() or "@" in u:
        return ""
    return u if u.startswith("http") else "https://" + u


def count_sitemap(base):
    total = products = 0
    queue, seen = [urljoin(base, "/sitemap.xml"), urljoin(base, "/sitemap_index.xml")], set()
    try:
        queue = re.findall(r"(?im)^sitemap:\s*(\S+)", _robots_for(base)[1]) + queue
    except Exception:
        pass
    while queue and len(seen) < 8:
        sm = queue.pop(0)
        key = re.sub(r"^https?://(www\.)?", "", sm.strip().lower()).rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        try:
            r = get(sm)
            if r.status != 200 or "<" not in r.text[:200]:
                continue
            locs = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", r.text)
            if "<sitemapindex" in r.text[:500]:
                queue.extend(locs)
            else:
                total += len(locs)
                products += sum(1 for l in locs if PRODUCT_PATH.search(l))
        except Exception:
            continue
    return total, products


def _hotlines(text):
    return "; ".join(sorted(set(HOTLINE.findall(PRICE.sub(" ", text)))))[:100]


def _contacts_from(text, links):
    emails = {l[7:].split("?")[0].strip().lower() for l in links if l.lower().startswith("mailto:")}
    emails |= {e.lower() for e in EMAIL.findall(text)}
    emails = {e for e in emails if not BAD_EMAIL.search(e) and len(e) < 80}
    raw = [unquote(l[4:]) for l in links if l.lower().startswith("tel:")] + PHONE.findall(text)
    phones = {norm_phone(p) for p in raw}
    return emails, {p for p in phones if p}


def norm_phone(p):
    """'+880 1711-000000', '01711000000', '8801711000000' -> '+8801711000000'. Other numbers: digits kept."""
    plus = p.strip().startswith("+")
    d = re.sub(r"\D", "", p)
    if not 5 <= len(d) <= 15:
        return ""
    if re.fullmatch(r"01[3-9]\d{8}", d):
        return "+88" + d
    if re.fullmatch(r"8801[3-9]\d{8}", d):
        return "+" + d
    return ("+" if plus else "") + d


def site_evidence(website):
    out = {"url_tried": "", "site_status": "", "final_url": "", "page_title": "", "meta_description": "",
           "chat_widgets": "", "whatsapp": "", "messenger_link": "", "hotline_numbers": "", "android_app": "",
           "ios_app": "", "outlet_mentions": 0, "sitemap_urls": 0, "product_urls": 0, "facebook_on_site": "",
           "instagram_on_site": "", "youtube_on_site": "", "linkedin_on_site": "", "tiktok_on_site": "",
           "public_emails": "", "public_phones": "", "contact_page": "", "error": ""}
    url = norm_url(website)
    out["url_tried"] = url
    if not url:
        out["site_status"] = "no website"
        return out
    try:
        r = get(url)
    except NotAllowed:
        out["site_status"] = SKIPPED
        return out
    except Exception as e:
        out["site_status"], out["error"] = "unreachable", type(e).__name__
        return out
    out["site_status"] = "alive" if r.status < 400 else f"http {r.status}"
    out["final_url"] = r.url
    low = r.text.lower()
    soup = BeautifulSoup(r.text, "html.parser")
    out["page_title"] = (soup.title.get_text(strip=True) if soup.title else "")[:150]
    md = soup.find("meta", attrs={"name": "description"})
    out["meta_description"] = (md.get("content", "") if md else "")[:250]
    out["chat_widgets"] = "; ".join(k for k, pats in CHAT_SIGNS.items() if any(p in low for p in pats))
    anchors = soup.find_all("a")
    links = [a.get("href", "") or "" for a in anchors]
    lj = " ".join(links).lower()
    out["whatsapp"] = "yes" if ("wa.me/" in lj or "api.whatsapp.com" in lj) else ""
    out["messenger_link"] = "yes" if re.search(r"(^|[/.])m\.me/", lj) else ""
    text = soup.get_text(" ", strip=True)
    out["hotline_numbers"] = _hotlines(text)
    out["android_app"] = "yes" if "play.google.com" in lj else ""
    out["ios_app"] = "yes" if "apps.apple.com" in lj else ""
    out["outlet_mentions"] = len(OUTLET.findall(text))
    for net in ["facebook", "instagram", "youtube", "linkedin", "tiktok"]:
        out[f"{net}_on_site"] = next((l for l in links if f"{net}.com/" in l.lower()), "")[:150]
    emails, phones = _contacts_from(text, links)
    # Contact page: where hotlines and team emails usually are.
    contact = next((urljoin(r.url, a.get("href")) for a in anchors
                    if a.get("href") and re.search(r"contact|যোগাযোগ", (a.get("href") + " " + a.get_text(" ")).lower())
                    and not a.get("href", "").lower().startswith(("mailto:", "tel:", "javascript"))), "")
    if contact and urlparse(contact).hostname == urlparse(r.url).hostname:
        try:
            cp = get(contact)
            if cp.status < 400:
                csoup = BeautifulSoup(cp.text, "html.parser")
                ctext = csoup.get_text(" ", strip=True)
                clinks = [a.get("href", "") or "" for a in csoup.find_all("a")]
                e2, p2 = _contacts_from(ctext, clinks)
                emails |= e2; phones |= p2
                out["contact_page"] = cp.url
                if not out["hotline_numbers"]:
                    out["hotline_numbers"] = _hotlines(ctext)
        except Exception:
            pass
    out["public_emails"] = "; ".join(sorted(emails))[:300]
    out["public_phones"] = "; ".join(sorted(phones))[:200]
    if r.status < 400:
        out["sitemap_urls"], out["product_urls"] = count_sitemap(r.url)
    return out
