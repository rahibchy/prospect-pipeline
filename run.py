"""
TechGarlic Prospector: from a target description to ranked companies with marketing contacts.

  python run.py                      # every step, in order
  python run.py discover             # only some steps (any of: discover websites evidence score contacts judge export)
  python run.py --limit 20           # quick test: about 20 companies per source and per step
  python run.py --sources search     # only these sources this run (search, ecab, basis, files)

Settings: target.toml. Every step is safe to rerun: finished work is kept, only new or stale
work is done. Output: output/PROSPECTS_<date>.xlsx and output/CONTACTS_<date>.csv.
"""
import argparse
import datetime as dt
import os
import sys
import time
from types import SimpleNamespace

from prospector import db, export, judge, settings, sources, steps
from prospector.search import Search, SearchKeyError

STEPS = ["discover", "websites", "evidence", "score", "contacts", "judge", "export"]


def take_lock(folder):
    """One run at a time. The OS frees the lock if a run dies."""
    f = open(os.path.join(folder, "run.lock"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            f.seek(4096)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.seek(0)
        return None, f.read().strip() or "earlier"
    f.seek(0); f.truncate(); f.write(time.strftime("%Y-%m-%d %H:%M")); f.flush()
    return f, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("steps", nargs="*", help=f"steps to run (default: all): {' '.join(STEPS)}")
    ap.add_argument("--limit", type=int, default=0, help="quick test: about N companies per source and per step")
    ap.add_argument("--sources", default="", help="comma list: search,ecab,basis,files")
    ap.add_argument("--pause", action="store_true", help="wait for Enter at the end (used by run.bat)")
    ap.add_argument("--config", default="", help="settings file (default: target.toml)")
    a = ap.parse_args()
    bad = [x for x in a.steps if x not in STEPS]
    if bad:
        ap.error(f"unknown step(s) {bad}; choose from {STEPS}")
    a.sources = [x.strip() for x in a.sources.split(",") if x.strip()]
    bad = [x for x in a.sources if x not in sources.ALL]
    if bad:
        ap.error(f"unknown source(s) {bad}; choose from {list(sources.ALL)}")
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    try:
        return pipeline(a)
    finally:
        if a.pause:
            try:
                input("\nPress Enter to close this window...")
            except EOFError:
                pass


def pipeline(a):
    s = settings.load(a.config or None)
    os.makedirs(os.path.join(settings.ROOT, "logs"), exist_ok=True)
    lock, busy = take_lock(os.path.dirname(s.storage.database))
    if busy:
        print(f"A run is already going (started {busy}). Nothing was changed. Wait for it to finish, then run again.")
        return 3
    log_file = open(os.path.join(settings.ROOT, "logs", f"run_{dt.datetime.now():%Y-%m-%d_%H%M}.log"), "a", encoding="utf-8")

    def log(msg):
        line = f"{dt.datetime.now():%H:%M:%S} {msg}"
        print(line, flush=True)
        log_file.write(line + "\n"); log_file.flush()

    con = db.connect(s.storage.database)
    try:
        search = Search(s, con, log)
    except SearchKeyError as e:
        log(f"Settings problem: {e}")
        return 1
    ctx = SimpleNamespace(s=s, con=con, search=search, log=log, root=settings.ROOT)
    todo = a.steps or STEPS
    log(f"=== TechGarlic Prospector: {s.target.name} | steps: {', '.join(todo)} | database: {s.storage.database}")
    t0 = time.time()
    try:
        if "discover" in todo:
            enabled = [k for k in ["search", "ecab", "basis"] if getattr(s.sources, k)]
            if s.sources.import_files:
                enabled.append("files")
            if a.sources:
                enabled = a.sources
            for name in enabled:
                log(f"=== Discover: {name}")
                sources.ALL[name](ctx, a.limit)
        if "websites" in todo:
            log("=== Find missing websites")
            steps.find_websites(ctx, a.limit)
        if "evidence" in todo:
            log("=== Website evidence")
            steps.enrich(ctx, a.limit)
        if "score" in todo:
            log("=== Score")
            steps.score(ctx)
        if "contacts" in todo:
            log("=== Marketing contacts")
            steps.find_contacts(ctx, a.limit)
        if "judge" in todo:
            log("=== Claude fit judgement (optional)")
            judge.run(ctx, a.limit)
        if "export" in todo:
            log("=== Export")
            export.run(ctx)
    except KeyboardInterrupt:
        con.commit()
        log("Stopped. Everything finished so far is saved; run again to continue.")
        return 130
    except SearchKeyError as e:
        log(f"Search provider problem: {e}")
        return 1
    log(f"=== Done in {int(time.time() - t0) // 60} min. Searches: {search.stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
