"""
Run the whole TechGarlic prospect pipeline, start to finish.

  python run_pipeline.py                  # scope -> input -> enrich (with search) -> report
  python run_pipeline.py --no-search      # websites only, no web search
  python run_pipeline.py --all-retained   # enrich every retained company, not only the piled ones
  python run_pipeline.py --limit 20       # enrich at most 20 companies this run (testing)
  python run_pipeline.py --report-only    # just rebuild 02_REVIEW/PROSPECT_EVIDENCE.xlsx

Every step is safe to rerun: finished work is kept and only missing or failed work is redone.
Each run is logged to logs/run_YYYY-MM-DD_HHMM.log.
"""
import argparse
import datetime as dt
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
PIPE = os.path.join(ROOT, "pipeline")
ENR = os.path.join(ROOT, "Enricher")
_lock = None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-search", action="store_true")
    ap.add_argument("--all-retained", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--report-only", action="store_true")
    ap.add_argument("--retry-failed", action="store_true", help="re-check unreachable websites too")
    ap.add_argument("--pause", action="store_true", help="wait for Enter before closing (used by the .bat)")
    a = ap.parse_args()
    try:
        return pipeline(a)
    finally:
        if a.pause:
            try:
                input("\nPress Enter to close this window...")
            except EOFError:
                pass


def take_lock():
    """One pipeline run at a time. The OS frees the lock if a run dies, so it never goes stale."""
    global _lock
    _lock = open(os.path.join(ROOT, "logs", "pipeline.lock"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            _lock.seek(4096)                  # lock a byte past the start time, so others can still read it
            msvcrt.locking(_lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        _lock.seek(0)
        return _lock.read().strip() or "earlier"
    _lock.seek(0)
    _lock.truncate()
    _lock.write(f"{dt.datetime.now():%Y-%m-%d %H:%M}")
    _lock.flush()
    return None


def pipeline(a):
    os.makedirs(os.path.join(ROOT, "logs"), exist_ok=True)
    log_path = os.path.join(ROOT, "logs", f"run_{dt.datetime.now():%Y-%m-%d_%H%M}.log")
    busy_since = take_lock()
    if busy_since:
        print(f"The pipeline is already running (started {busy_since}). Nothing was changed.\n"
              f"Wait for it to finish (see the newest file in logs/), or stop it, then run again.")
        return 3
    log = open(log_path, "a", encoding="utf-8")
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}

    def say(msg):
        line = f"{dt.datetime.now():%H:%M:%S} {msg}"
        print(line, flush=True)
        log.write(line + "\n"); log.flush()

    def run(name, cwd, args, ok_codes=(0,)):
        say(f"=== {name}")
        p = subprocess.Popen([sys.executable, *args], cwd=cwd, env=env, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
        for line in p.stdout:
            print(line, end="", flush=True)
            log.write(line); log.flush()
        code = p.wait()
        if code not in ok_codes:
            say(f"!!! {name} failed (exit {code}). Stopping. Log: {log_path}")
            raise SystemExit(code)
        return code

    if not a.report_only:
        run("Step 1: scope", PIPE, ["step1_scope.py"])
        run("Step 2: build enrich input", PIPE, ["step2_build_input.py"] + (["--all-retained"] if a.all_retained else []))
        enrich_args = ["enrich.py"] + ([] if a.no_search else ["--search"])
        enrich_args += (["--limit", str(a.limit)] if a.limit else []) + (["--retry-failed"] if a.retry_failed else [])
        code = run("Step 3: enrich", ENR, enrich_args, ok_codes=(0, 2))
        if code == 2:
            say("Note: some searches were blocked by the search engines; the next run retries them.")
    run("Step 4: review report", PIPE, ["step4_report.py"])
    say(f"=== Done. Review file: 02_REVIEW/PROSPECT_EVIDENCE.xlsx   Log: {log_path}")


if __name__ == "__main__":
    sys.exit(main())
