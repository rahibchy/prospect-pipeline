"""Company name and domain normalisation, used to merge the same company from different sources."""
import re
from urllib.parse import urlparse

LEGAL = (r"\b(limited|ltd|plc|pvt|private|inc|llc|co|company|corporation|corp|group|of companies|industries|"
         r"bangladesh|bd|the)\b")

# Domains that are never a company's own website.
NOT_COMPANY_DOMAINS = (
    "facebook.com", "fb.com", "instagram.com", "linkedin.com", "twitter.com", "x.com", "youtube.com",
    "tiktok.com", "wikipedia.org", "google.", "bing.com", "daraz.com.bd", "amazon.", "blogspot.",
    "wordpress.com", "wixsite.com", "medium.com", "crunchbase.com", "zoominfo.com", "rocketreach.co",
    "dnb.com", "f6s.com", "ensun.io", "clutch.co", "glassdoor.", "bdjobs.com", "tracxn.com",
    "techbehemoths.com", "info-clipper.com", "bitscale.ai", "revenuebase.ai", "e-cab.net", "basis.org.bd",
    "prothomalo.com", "thedailystar.net", "tbsnews.net", "dhakatribune.com", "bssnews.net", "pinterest.",
    "apple.com", "play.google.com", "github.com", "yelp.", "justdial.", "yellowpages", "goodfirms.co",
    "opencorporates.com", "bizdirectory", "companieslist", "wikimapia.org", "foodpanda.com.bd",
    "linktr.ee", "bit.ly", "business.site", "wa.me",
)


def norm_name(name):
    s = (name or "").lower()
    s = re.sub(r"\(.*?\)", " ", s)
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9ঀ-৿ ]+", " ", s)
    s = re.sub(LEGAL, " ", s)
    return re.sub(r"\s+", " ", s).strip()


def short_name(name):
    """Name as people write it: 'Acme Limited' -> 'Acme'."""
    s = re.sub(r"\(.*?\)", " ", name or "")
    s = re.sub(r"(?i)\b(limited|ltd\.?|plc|pvt\.?|private|inc\.?|llc|company|corporation|corp\.?)\b", " ", s)
    s = re.sub(r"[\s,.\-]+$", "", re.sub(r"\s+", " ", s)).strip()
    return s or (name or "").strip()


def domain_of(url):
    url = (url or "").strip()
    if not url:
        return ""
    url = re.sub(r"^https?://www(?=https?://)", "", url)
    if "://" not in url:
        url = "http://" + url
    host = (urlparse(url).hostname or "").lower()
    host = re.sub(r"^(www\d?|m)\.", "", host)
    return host if "." in host else ""


def is_company_domain(domain):
    return bool(domain) and not any(_matches(domain, bad) for bad in NOT_COMPANY_DOMAINS)


def _matches(domain, bad):
    """'x.com' matches x.com and www.x.com but not acmex.com; 'amazon.' matches any amazon.<country>."""
    if bad.endswith("."):
        return f".{bad}" in f".{domain}"
    if "." not in bad:                       # a word used in many directory domains, e.g. "yellowpages"
        return bad in domain
    return domain == bad or domain.endswith("." + bad)
