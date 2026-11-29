"""Shared paths and settings for the TechGarlic prospect pipeline."""
import glob
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RAW_DIR = os.path.join(ROOT, "00_RAW")
CLEAN_DIR = os.path.join(ROOT, "01_CLEAN")
REVIEW_DIR = os.path.join(ROOT, "02_REVIEW")
ENRICH_DIR = os.path.join(ROOT, "Enricher")

# Bump this when the scope rules change. Older outputs are never overwritten.
SCOPE_VERSION = "1.1"
SCOPE_RULE_ID = "SCOPE-BGMEA-01"

# Hand-picked pile for each company (Known brand / Could be big). Edit this file to
# add, move or drop companies; step 2 reads it.
PILES_FILE = os.path.join(CLEAN_DIR, "PILES_MANUAL.csv")

ENRICH_INPUT = os.path.join(ENRICH_DIR, "ENRICH_INPUT.csv")
ENRICH_OUTPUT = os.path.join(ENRICH_DIR, "ENRICH_OUTPUT.csv")

IN_SCOPE_SOURCES = {"BASIS", "e-CAB"}
OUT_OF_SCOPE_SOURCES = {"BGMEA"}


def _ver(path):
    m = re.search(r"_v(\d+(?:\.\d+)*)\.\w+$", path)
    return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)


def latest(pattern):
    """Newest versioned file matching pattern, e.g. 'COMPANY_SCOPE_v*.csv'."""
    hits = glob.glob(pattern)
    if not hits:
        raise FileNotFoundError(f"No file matches {pattern}")
    return max(hits, key=_ver)


def raw_workbook():
    return latest(os.path.join(RAW_DIR, "Bangladesh_Business_Intelligence_v*.xlsx"))


def scope_csv():
    return latest(os.path.join(CLEAN_DIR, "COMPANY_SCOPE_v*.csv"))
