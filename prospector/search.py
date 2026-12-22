"""
Web search with a cache, three providers and honest failure handling.

Every query and its results are cached in the database, so reruns do not repeat a search
that already worked. Callers can set a maximum age, after which the search is run again.
Results are lists of {"title", "url", "snippet"}.

Status of a query:
  ok      results found
  none    no results, and a recent query of the same kind still works right now (a real empty)
  failed  the engine refused or was unreachable; not cached as done, so it is retried later

Free search scrapes search engines through the ddgs library. When an engine blocks it,
ddgs reports "no results", exactly like a real empty result. So an empty answer is only
believed after re-running a recent successful query of the same kind (a "canary"): if that
comes back empty too, we are blocked. A canary must look like the real queries, because
Bing keeps answering popular queries while blocking specific ones.
"""
import json
import random
import time

import requests

from .db import now, older_than

FREE_BACKENDS = ["bing", "yahoo", "duckduckgo", "brave", "mojeek"]
PACE = (2.0, 4.0)                       # seconds between free searches
COOLDOWN_AFTER, COOLDOWN, MAX_COOLDOWNS = 3, 5 * 60, 6
FALLBACK_CANARY = {"company": "Microsoft Corporation official website",
                   "people": "Microsoft head of marketing linkedin"}


class SearchKeyError(Exception):
    pass


class Search:
    def __init__(self, settings, con, log):
        self.s, self.con, self.log = settings, con, log
        self.provider = settings.search.provider.lower()
        if self.provider == "serper" and not settings.search.serper_api_key:
            raise SearchKeyError("search provider is 'serper' but serper_api_key is empty in target.toml")
        if self.provider == "brave" and not settings.search.brave_api_key:
            raise SearchKeyError("search provider is 'brave' but brave_api_key is empty in target.toml")
        self.cc = settings.target.country_code
        self.state = {"pause_until": 0.0, "strikes": 0, "cooldowns": 0, "gave_up": False}
        self.stats = {"cached": 0, "ok": 0, "none": 0, "failed": 0}
        self._ddgs = None

    # ---------- public ----------
    def query(self, q, kind="company", max_age_days=None):
        """Returns (status, results). A cached answer older than max_age_days is searched again."""
        row = self.con.execute("SELECT status, results_json, fetched_at FROM search_cache WHERE provider=? AND query=?",
                               (self.provider, q)).fetchone()
        answered = row and row["status"] in ("ok", "none")
        if answered and (max_age_days is None or row["fetched_at"] >= older_than(max_age_days)):
            self.stats["cached"] += 1
            return row["status"], json.loads(row["results_json"])
        status, results = self._live(q, kind)
        if status != "failed" or not answered:          # a failed refresh keeps the older answer
            self.con.execute("INSERT OR REPLACE INTO search_cache VALUES (?,?,?,?,?,?)",
                             (self.provider, q, kind, status, json.dumps(results, ensure_ascii=False), now()))
            self.con.commit()
        self.stats[status] += 1
        return status, results

    # ---------- providers ----------
    def _live(self, q, kind):
        if self.provider == "serper":
            return self._serper(q)
        if self.provider == "brave":
            return self._brave(q)
        return self._free(q, kind)

    def _serper(self, q):
        try:
            r = requests.post("https://google.serper.dev/search", timeout=20,
                              headers={"X-API-KEY": self.s.search.serper_api_key, "Content-Type": "application/json"},
                              json={"q": q, "gl": self.cc, "num": 10})
        except requests.RequestException:
            return "failed", []
        if r.status_code in (401, 403):
            raise SearchKeyError(f"Serper rejected the API key (HTTP {r.status_code})")
        if r.status_code != 200:
            return "failed", []
        res = [{"title": x.get("title", ""), "url": x.get("link", ""), "snippet": x.get("snippet", "")}
               for x in r.json().get("organic", [])]
        return ("ok" if res else "none"), res

    def _brave(self, q):
        try:
            r = requests.get("https://api.search.brave.com/res/v1/web/search", timeout=20,
                             params={"q": q, "count": 10, "country": self.cc},
                             headers={"X-Subscription-Token": self.s.search.brave_api_key, "Accept": "application/json"})
        except requests.RequestException:
            return "failed", []
        if r.status_code in (401, 403):
            raise SearchKeyError(f"Brave rejected the API key (HTTP {r.status_code})")
        if r.status_code == 429:
            time.sleep(2)
            return "failed", []
        if r.status_code != 200:
            return "failed", []
        res = [{"title": x.get("title", ""), "url": x.get("url", ""), "snippet": x.get("description", "")}
               for x in r.json().get("web", {}).get("results", [])]
        return ("ok" if res else "none"), res

    # ---------- free search ----------
    def _ddgs_query(self, q, backend):
        if self._ddgs is None:
            from ddgs import DDGS
            self._ddgs = DDGS()
        try:
            raw = list(self._ddgs.text(q, max_results=10, backend=backend, region=f"{self.cc}-en"))
        except Exception as e:
            if "no results" in str(e).lower():
                return []
            raise
        out = []
        for x in raw:
            url = x.get("href", "")
            # Bing sometimes returns its own redirect paths ("/go/v1/...") instead of the real address.
            if not url.startswith(("http://", "https://")) or "bing.com/" in url or "go.microsoft.com" in url:
                continue
            out.append({"title": x.get("title", ""), "url": url, "snippet": x.get("body", "")})
        return out

    def _canary_ok(self, q, kind):
        rows = self.con.execute(
            "SELECT query FROM search_cache WHERE provider=? AND kind=? AND status='ok' AND query<>? "
            "ORDER BY fetched_at DESC LIMIT 20", (self.provider, kind, q)).fetchall()
        canaries = random.sample([r["query"] for r in rows], min(2, len(rows))) or [FALLBACK_CANARY.get(kind, q)]
        for c in canaries:
            time.sleep(random.uniform(*PACE))
            for backend in FREE_BACKENDS:
                try:
                    if self._ddgs_query(c, backend):
                        return True
                except Exception:
                    pass
        return False

    def _free(self, q, kind):
        st = self.state
        for _ in range(2):
            if st["gave_up"]:
                return "failed", []
            wait = st["pause_until"] - time.time()
            if wait > 0:
                self.log(f"search paused {int(wait) // 60}m{int(wait) % 60:02d}s: search engines refusing")
                time.sleep(wait)
            results = []
            for fresh in (False, True):
                if fresh:
                    # Blocks are tied to the search session (cookies), not the connection:
                    # a new session usually works straight away.
                    self._ddgs = None
                for i, backend in enumerate(FREE_BACKENDS):
                    time.sleep(random.uniform(*PACE) if i == 0 else 0.3)
                    try:
                        results = self._ddgs_query(q, backend)
                    except Exception:
                        continue
                    if results:
                        break
                if results:
                    break
            if results or self._canary_ok(q, kind):
                st["strikes"] = st["cooldowns"] = 0
                return ("ok" if results else "none"), results
            st["strikes"] += 1
            if st["strikes"] >= COOLDOWN_AFTER:
                st["cooldowns"] += 1
                if st["cooldowns"] > MAX_COOLDOWNS:
                    st["gave_up"] = True
                    self.log("search engines still refusing after ~30 min: skipping the remaining searches "
                             "this run (they are retried next run)")
                    continue
            st["pause_until"] = time.time() + (COOLDOWN if st["strikes"] >= COOLDOWN_AFTER else 60)
        return "failed", []
