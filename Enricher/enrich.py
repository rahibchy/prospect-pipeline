"""
TechGarlic enricher: collects public evidence for CX platform / social listening fit judgement.
It does NOT judge fit. It only gathers facts; judgement happens afterwards.

SETUP (once)
  pip install requests beautifulsoup4 ddgs

RUN (from this folder, or via ..\\run_pipeline.bat)
  python enrich.py                 # websites only (fast, no search)
  python enrich.py --search        # also web-search each company (Bing first, other engines as fallback)
  python enrich.py --limit 20      # quick test on the first 20 companies still to do
  python enrich.py --workers 30    # more parallel website checks (default 20)
  python enrich.py --retry-failed  # also re-check websites that were unreachable last time

  With --search, any company whose search is missing, failed, or "unverified" (the empty
  results from the old, broken search) is searched again. Its website data is kept.

  Safe to stop (Ctrl+C), close, or lose power: every finished company is saved at once,
  and a rerun continues where it left off.
  Output:  ENRICH_OUTPUT.csv
  Details: enrich_log.txt     (one line per company)

search_status values:
  ok          results found
  none        no results, and a test query proved the engines were answering (a real empty)
  failed      engines refused / blocked us; retried on the next --search run
  unverified  "no results" from before 2026-11-18, when blocking was mistaken for empty; retried
  (blank)     never searched
"""
import argparse, csv, os, re, sys, threading, time, random
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
import urllib3
urllib3.disable_warnings()

HERE = os.path.dirname(os.path.abspath(__file__))
INPUT, OUTPUT, LOG = (os.path.join(HERE, f) for f in ("ENRICH_INPUT.csv", "ENRICH_OUTPUT.csv", "enrich_log.txt"))
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                         "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"}
TIMEOUT = (5, 10)          # (connect, read) seconds: dead sites are dropped fast
MAX_BYTES = 2_000_000      # stop reading huge pages

SITE_FIELDS = ["url_tried", "site_status", "final_url", "page_title", "meta_description", "chat_widgets",
               "whatsapp", "messenger_link", "hotline_numbers", "tel_links", "android_app", "ios_app",
               "outlet_mentions", "sitemap_urls", "product_urls", "facebook_on_site", "instagram_on_site",
               "youtube_on_site", "linkedin_on_site", "tiktok_on_site"]
SEARCH_FIELDS = ["search_snippets", "linkedin_company_from_search", "search_status"]
FIELDS = (["Company ID", "Company Name", "Pile"] + SITE_FIELDS
          + ["search_snippets", "linkedin_company_from_search", "error", "search_status", "checked_at"])

# Script signatures of chat / helpdesk tools. Finding one = the company already handles queries.
CHAT_SIGNS = {
    "Tawk.to": ("tawk.to",), "Crisp": ("crisp.chat",), "Intercom": ("widget.intercom.io", "intercomcdn"),
    "Zendesk": ("zdassets.com", "zendesk.com/embeddable"), "Zopim": ("zopim",),
    "Freshchat": ("freshchat",), "Freshdesk": ("freshdesk",), "Tidio": ("tidio.co", "tidiochat"),
    "LiveChat": ("livechatinc",), "HubSpot chat": ("hs-scripts", "js.usemessages.com"),
    "Facebook chat plugin": ("customerchat",), "Messenger widget": ("xfbml.customerchat",),
    "Zoho SalesIQ": ("salesiq",), "Olark": ("olark",), "Drift": ("js.driftt.com", "drift.com/"),
    "JivoChat": ("jivosite", "jivochat"), "WhatsApp widget": ("whatsapp-widget", "getbutton.io", "wa-widget"),
    "Chatwoot": ("chatwoot",), "Smartsupp": ("smartsupp",), "Chaport": ("chaport",),
    "respond.io": ("respond.io",), "WATI": ("wati.io",), "ManyChat": ("manychat",),
}
PRODUCT_PATH = re.compile(r"/(product|products|p|item|shop)/", re.I)
HOTLINE = re.compile(r"(?<!\d)(16\d{3}|09\d{9})(?!\d)")          # BD short-code & 09 numbers
OUTLET = re.compile(r"\b(outlets?|branches|showrooms?|store locator|our stores|find a store)\b", re.I)


def norm_url(u):
    u = (u or "").strip().split(",")[0].split(" ")[0]
    u = re.sub(r"^https?://www(?=https?://)", "", u)
    if not u or "facebook.com" in u.lower() or "@" in u:
        return ""
    if not u.startswith("http"):
        u = "https://" + u
    return u


_local = threading.local()


def _session():
    if not hasattr(_local, "s"):
        _local.s = requests.Session()
        _local.s.headers.update(HEADERS)
        ad = requests.adapters.HTTPAdapter(pool_connections=4, pool_maxsize=4, max_retries=0)
        _local.s.mount("http://", ad); _local.s.mount("https://", ad)
    return _local.s


class _Resp:
    def __init__(self, r, text):
        self.url, self.status_code, self.text = r.url, r.status_code, text


def _fetch(url):
    r = _session().get(url, timeout=TIMEOUT, verify=False, allow_redirects=True, stream=True)
    raw = b""
    for chunk in r.iter_content(65536):
        raw += chunk
        if len(raw) > MAX_BYTES:
            break
    r.close()
    return _Resp(r, raw.decode(r.encoding or "utf-8", errors="replace"))


def get(url):
    try:
        return _fetch(url)
    except requests.RequestException:
        if url.startswith("https://"):
            return _fetch("http://" + url[8:])
        raise


def count_sitemap(base):
    """Count URLs and product-like URLs in sitemap(s). Capped to stay quick."""
    total = products = 0
    queue, seen = [urljoin(base, "/sitemap.xml"), urljoin(base, "/sitemap_index.xml")], set()
    try:
        r = get(urljoin(base, "/robots.txt"))
        queue = re.findall(r"(?im)^sitemap:\s*(\S+)", r.text) + queue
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
            if r.status_code != 200 or "<" not in r.text[:200]:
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


# ---------- search ----------
# ddgs scrapes several engines. When an engine blocks us it raises "No results found",
# exactly as it does for a real empty result. So an all-empty answer is only trusted
# after a test query for a company that is certainly online also comes back.
# Plain query (no quotes): the quoted exact-match form returns nothing on every engine.
BACKENDS = ["bing", "duckduckgo", "brave", "mojeek", "yahoo", "google", "startpage"]
# Known companies that always have results, phrased exactly like a real query. Bing throttles
# specific queries while still answering very popular ones (e.g. a national telecom operator), so a
# popular test query would miss the block. Same-shape queries are blocked together with ours.
CANARIES = ["Bangladesh Bank Dhaka Bangladesh", "University of Dhaka Bangladesh", "Bangladesh Railway Bangladesh"]
CANARY_PASSES = 1          # during a real throttle all of them fail; one pass is enough
_search_lock = threading.Lock()
_search_state = {"pause_until": 0.0, "strikes": 0, "cooldowns": 0, "gave_up": False}
SKIP_HOSTS = ("bing.com", "go.microsoft.com")
# Blocked twice in a row: pause 1 min. Blocked 3+ times in a row: pause 5 min each time
# (Bing's throttling was seen to clear within a few minutes). After MAX_COOLDOWNS long pauses
# with no success (about 30 minutes), stop searching for this run;
# the companies left are marked failed and retried on the next --search run.
COOLDOWN_AFTER, COOLDOWN, MAX_COOLDOWNS = 3, 5 * 60, 6
PACE = (2.0, 4.0)          # seconds between companies; slower pacing gets blocked less


def _query(ddgs, query, backend):
    """List of results, [] if the engine says none (or is silently blocking), raises on other errors."""
    try:
        return list(ddgs.text(query, max_results=6, backend=backend))
    except Exception as e:
        if "no results" in str(e).lower():
            return []
        raise


def _clean(results):
    keep = []
    for res in results:
        href = res.get("href", "")
        if not (res.get("title") or res.get("body")) or any(h in urlparse(href).netloc for h in SKIP_HOSTS):
            continue
        keep.append(res)
    return keep


def _engines_alive(ddgs):
    """True if at least CANARY_PASSES known-good queries return results right now (not cached)."""
    passes = 0
    for i, q in enumerate(CANARIES):
        if passes + (len(CANARIES) - i) < CANARY_PASSES:
            break
        time.sleep(random.uniform(*PACE))
        try:
            if _clean(_query(ddgs, q, "bing")):
                passes += 1
                if passes >= CANARY_PASSES:
                    return True
        except Exception:
            pass
    return False


def search(name, notify):
    """Returns (snippets, linkedin_url, status)."""
    try:
        from ddgs import DDGS
    except ImportError:
        return "search failed: ddgs not installed", "", "failed"
    if not hasattr(_local, "ddgs"):
        _local.ddgs = DDGS()
    query, err = f"{name} Bangladesh", "blocked"
    with _search_lock:
        st = _search_state
        for _ in range(2):                                       # try, back off, try once more
            if st["gave_up"]:
                return "search failed: engines blocking, retry later", "", "failed"
            wait = st["pause_until"] - time.time()
            if wait > 0:
                notify(f"search paused {int(wait) // 60}m{int(wait) % 60:02d}s: engines refusing")
                time.sleep(wait)
            results = []
            for i, backend in enumerate(BACKENDS):
                time.sleep(random.uniform(*PACE) if i == 0 else 0.3)
                try:
                    results = _clean(_query(_local.ddgs, query, backend))
                except Exception as e:
                    err = type(e).__name__
                    continue
                if results:
                    break
            if results or _engines_alive(_local.ddgs):
                st["strikes"] = st["cooldowns"] = 0
                if not results:                                  # engines work, so this really is empty
                    return "no results", "", "none"
                break
            st["strikes"] += 1
            if st["strikes"] >= COOLDOWN_AFTER:
                st["cooldowns"] += 1
                if st["cooldowns"] > MAX_COOLDOWNS:
                    st["gave_up"] = True
                    notify("search engines still blocking after ~30 min: skipping the rest of the searches "
                           "this run (they are retried next run)")
                    continue
            st["pause_until"] = time.time() + (COOLDOWN if st["strikes"] >= COOLDOWN_AFTER else 60)
        else:
            return f"search failed: {err}", "", "failed"
    snippets, li = [], ""
    for res in results:
        href, title, body = res.get("href", ""), res.get("title", ""), res.get("body", "")
        if "linkedin.com/company" in href and not li:
            li = href
        snippets.append(f"{title} :: {body[:160]} [{urlparse(href).netloc}]")
    return " || ".join(snippets)[:1500], li, "ok"


def enrich_site(row):
    out = {f: "" for f in SITE_FIELDS + ["error"]}
    url = norm_url(row.get("Website")) or norm_url(row.get("Other Website"))
    out["url_tried"] = url
    if url:
        try:
            r = get(url)
            out["site_status"] = "alive" if r.status_code < 400 else f"http {r.status_code}"
            out["final_url"] = r.url
            html = r.text
            low = html.lower()
            soup = BeautifulSoup(html, "html.parser")
            out["page_title"] = (soup.title.get_text(strip=True) if soup.title else "")[:150]
            md = soup.find("meta", attrs={"name": "description"})
            out["meta_description"] = (md.get("content", "") if md else "")[:250]
            out["chat_widgets"] = "; ".join(k for k, pats in CHAT_SIGNS.items() if any(p in low for p in pats))
            links = [a.get("href", "") for a in soup.find_all("a")]
            lj = " ".join(links).lower()
            out["whatsapp"] = "yes" if ("wa.me/" in lj or "api.whatsapp.com" in lj) else ""
            out["messenger_link"] = "yes" if re.search(r"(^|[/.])m\.me/", lj) else ""
            out["tel_links"] = str(sum(1 for l in links if l.lower().startswith("tel:")))
            text = soup.get_text(" ", strip=True)
            out["hotline_numbers"] = "; ".join(sorted(set(HOTLINE.findall(text))))[:100]
            out["android_app"] = "yes" if "play.google.com" in lj else ""
            out["ios_app"] = "yes" if "apps.apple.com" in lj else ""
            out["outlet_mentions"] = str(len(OUTLET.findall(text)))
            for net in ["facebook", "instagram", "youtube", "linkedin", "tiktok"]:
                hit = next((l for l in links if f"{net}.com/" in l.lower()), "")
                out[f"{net}_on_site"] = hit[:150]
            if r.status_code < 400:
                t, p = count_sitemap(r.url)
                out["sitemap_urls"], out["product_urls"] = str(t), str(p)
        except Exception as e:
            out["site_status"] = "unreachable"
            out["error"] = type(e).__name__
    else:
        out["site_status"] = "no website on record"
    return out


# ---------- saved progress ----------
def site_failed(r):
    return r.get("site_status") in ("unreachable", "script error")


def legacy_status(r):
    s = r.get("search_snippets", "")
    if s.startswith("search failed"):
        return "failed"
    if s == "no results":
        return "unverified"
    return "ok" if s else ""


def load_saved():
    """Read saved rows (keyed by Company ID, last one wins), migrate old columns, rewrite cleanly."""
    if not os.path.exists(OUTPUT):
        return {}, 0
    good, dropped = {}, 0
    with open(OUTPUT, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        unknown = set(rd.fieldnames or []) - set(FIELDS)
        if unknown:
            sys.exit(f"ENRICH_OUTPUT.csv has columns this script does not know: {unknown}. Not touching it.")
        for r in rd:
            if None in r or None in r.values() or not r.get("Company ID") or not r.get("site_status"):
                dropped += 1                                     # half-written line from a crash
                continue
            row = {k: r.get(k, "") for k in FIELDS}
            if "search_status" not in rd.fieldnames:
                row["search_status"] = legacy_status(row)
            good[row["Company ID"]] = row
    write_all(good)
    return good, dropped


def write_all(rows):
    tmp = OUTPUT + ".tmp"
    with open(tmp, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows.values())
    os.replace(tmp, OUTPUT)


# ---------- terminal display: append-only short lines, nothing redrawn ----------
class Display:
    EVERY = 20                                    # seconds between progress lines

    def __init__(self, total):
        self.total, self.t0, self.saved = total, time.time(), 0
        self.c = {"down": 0, "chat": 0, "s_ok": 0, "s_none": 0, "s_fail": 0}
        self.lock, self.stop = threading.Lock(), threading.Event()
        threading.Thread(target=self._beat, daemon=True).start()

    def _say(self, msg):
        with self.lock:
            print(f"{time.strftime('%H:%M:%S')}  {msg}"[:100], flush=True)

    def _progress(self):
        el = max(time.time() - self.t0, 1)
        left = (self.total - self.saved) / (self.saved / el) if self.saved else 0
        h, m = divmod(int(left) // 60, 60)
        eta = f"{h}h{m:02d}m" if self.saved else "..."
        c = self.c
        line = f"{self.saved}/{self.total} ({self.saved * 100 // max(self.total, 1)}%)  ETA {eta}  chat {c['chat']}"
        if c["down"]:
            line += f"  down {c['down']}"
        if c["s_ok"] + c["s_none"] + c["s_fail"]:
            line += f"  search ok {c['s_ok']} none {c['s_none']} fail {c['s_fail']}"
        self._say(line)

    def _beat(self):
        while not self.stop.wait(self.EVERY):
            self._progress()

    def event(self, msg):
        self._say(msg)

    def site_done(self, name, res):
        if res["site_status"] != "alive":
            self.c["down"] += 1
        if res["chat_widgets"]:
            self.c["chat"] += 1
            self._say(f"+ {name[:30]}: {res['chat_widgets'][:40]}")
        if res["site_status"] == "script error":
            self._say(f"! {name[:30]}: script error {res['error']}")

    def search_done(self, status):
        self.c[{"ok": "s_ok", "none": "s_none"}.get(status, "s_fail")] += 1

    def finish(self):
        self.stop.set()
        self._progress()


_lock_handle = None


def take_run_lock():
    """Only one run at a time may write ENRICH_OUTPUT.csv. The OS frees the lock if a run dies."""
    global _lock_handle
    path = os.path.join(HERE, "enrich.lock")
    _lock_handle = open(path, "a+")
    try:
        if os.name == "nt":
            import msvcrt
            _lock_handle.seek(4096)           # lock a byte past the start time, so others can still read it
            msvcrt.locking(_lock_handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_lock_handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock_handle.seek(0)
        since = _lock_handle.read().strip() or "earlier"
        print(f"Another enrich run is already going (started {since}). Nothing was changed.\n"
              f"Wait for it to finish, or stop it, then run again.")
        return False
    _lock_handle.seek(0)
    _lock_handle.truncate()
    _lock_handle.write(time.strftime("%Y-%m-%d %H:%M"))
    _lock_handle.flush()
    return True


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    if not take_run_lock():
        return 3
    ap = argparse.ArgumentParser()
    ap.add_argument("--search", action="store_true", help="web-search each company")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=20, help="parallel website checks")
    ap.add_argument("--retry-failed", action="store_true", help="re-check unreachable websites")
    a = ap.parse_args()

    with open(INPUT, encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    saved, dropped = load_saved()

    todo = []                                       # (input row, saved row or None, need_site, need_search)
    for r in rows:
        s = saved.get(r["Company ID"])
        need_site = s is None or (a.retry_failed and site_failed(s))
        need_search = a.search and (s is None or s["search_status"] not in ("ok", "none"))
        if need_site or need_search:
            todo.append((r, s, need_site, need_search))
    if a.limit:
        todo = todo[:a.limit]
    n_site = sum(1 for t in todo if t[2])
    n_search = sum(1 for t in todo if t[3])
    print(f"{len(saved)} already saved. To do: {n_site} website checks, {n_search} searches"
          + (f" ({dropped} half-written rows redone)" if dropped else ""))
    if not todo:
        print("Nothing to do.")
        return 0
    print("Ctrl+C stops safely. Rerun the same command to continue.")

    disp = Display(len(todo))
    site_ex = ThreadPoolExecutor(max_workers=a.workers)
    search_ex = ThreadPoolExecutor(max_workers=1) if n_search else None
    f = open(OUTPUT, "a", newline="", encoding="utf-8-sig")
    log = open(LOG, "a", encoding="utf-8")
    w = csv.DictWriter(f, fieldnames=FIELDS)
    if os.path.getsize(OUTPUT) == 0:
        w.writeheader()

    parts = {}
    for r, s, need_site, need_search in todo:
        parts[r["Company ID"]] = {
            "row": r, "prev": s,
            # Work not needed this run is filled from the saved row, so it is kept as it was.
            "site": None if need_site else {k: s[k] for k in SITE_FIELDS + ["error"]},
            "search": None if need_search else (tuple(s[k] for k in SEARCH_FIELDS) if s else ("", "", "")),
        }

    def run_site(r):
        try:
            return enrich_site(r)
        except Exception as e:
            res = {k: "" for k in SITE_FIELDS + ["error"]}
            res.update({"site_status": "script error", "error": type(e).__name__})
            return res

    def run_search(r):
        try:
            return search(r["Company Name"], disp.event)
        except Exception as e:
            return f"search failed: {type(e).__name__}", "", "failed"

    def save(p):
        r = p["row"]
        res = {"Company ID": r["Company ID"], "Company Name": r["Company Name"], "Pile": r.get("Pile", "")}
        res.update(p["site"])
        res.update(zip(SEARCH_FIELDS, p["search"]))
        res["checked_at"] = time.strftime("%Y-%m-%d %H:%M")
        w.writerow(res)
        f.flush()
        os.fsync(f.fileno())
        saved[res["Company ID"]] = res
        log.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {res['Company ID']} {res['Company Name']} | "
                  f"{res['site_status']} | chat={res['chat_widgets'] or '-'} | search={res['search_status'] or '-'}"
                  f" | {res['search_snippets'][:60]}\n")
        log.flush()
        disp.saved += 1

    futs = {}
    try:
        for r, s, need_site, need_search in todo:
            if need_site:
                futs[site_ex.submit(run_site, r)] = (r["Company ID"], "site")
            if need_search:
                futs[search_ex.submit(run_search, r)] = (r["Company ID"], "search")
        disp.event(f"started: {len(todo)} companies, progress every {Display.EVERY}s")
        for fut in as_completed(futs):
            cid, kind = futs[fut]
            p = parts[cid]
            p[kind] = fut.result()
            if kind == "site":
                disp.site_done(p["row"]["Company Name"], p["site"])
            else:
                disp.search_done(p["search"][2])
            if p["site"] is not None and p["search"] is not None:
                save(p)
    except KeyboardInterrupt:
        disp.stop.set()
        print(f"\nStopped. {disp.saved} saved this run. Rerun the same command to continue.", flush=True)
        for ex in (site_ex, search_ex):
            if ex:
                ex.shutdown(wait=False, cancel_futures=True)
        f.close(); log.close()
        write_all(saved)                         # drop superseded duplicate rows
        os._exit(0)
    for ex in (site_ex, search_ex):
        if ex:
            ex.shutdown(wait=True)
    f.close(); log.close()
    write_all(saved)
    disp.finish()
    st = {}
    for r in saved.values():
        st[r["search_status"] or "not searched"] = st.get(r["search_status"] or "not searched", 0) + 1
    print(f"Done. {disp.saved} companies this run. {len(saved)} in {os.path.basename(OUTPUT)}. "
          f"Search: {', '.join(f'{k} {v}' for k, v in sorted(st.items()))}")
    return 2 if st.get("failed") else 0


if __name__ == "__main__":
    sys.exit(main())
