"""Offline tests for search, sources, export and the judge. The network is replaced; all data is fictional."""
import time
from types import SimpleNamespace as NS

import openpyxl
import pandas as pd
import pytest

import build_prospect_list as bpl
import run
from prospector import db, export, judge, search, settings, sources, steps, web


@pytest.fixture
def ctx(tmp_path):
    con = db.connect(str(tmp_path / "test.db"))
    s = NS(target=NS(name="Test", country="Bangladesh", country_code="bd", cities=["Dhaka"], keywords=["shoes", "toys"]),
           search=NS(provider="free"), sources=NS(refresh_days=30, import_files=[]),
           contacts=NS(refresh_days=60), storage=NS(output_folder=str(tmp_path)),
           ranking=NS(anthropic_api_key="test", judge_top_n=100, products="A product"))
    yield NS(s=s, con=con, log=lambda m: None, root=str(tmp_path))
    con.close()


@pytest.fixture
def free_search(ctx, monkeypatch):
    monkeypatch.setattr(search.time, "sleep", lambda s: None)
    return search.Search(ctx.s, ctx.con, ctx.log)


def add_company(ctx, name, total=10, **fields):
    cid = db.upsert_company(ctx.con, {"name": name, **fields}, "test")
    ctx.con.execute("INSERT INTO scores (company_id, cx, listening, total, reasons) VALUES (?,?,?,?,?)",
                    (cid, total, 0, total, "hotline"))
    return cid


# --- search ---
def fake_ddgs(answers):
    """answers: backend -> list of urls"""
    return NS(text=lambda q, backend, **kw: [{"href": u, "title": "t", "body": "b"} for u in answers.get(backend, [])])


def test_redirect_paths_are_dropped_and_the_next_engine_is_tried(free_search):
    free_search._ddgs = fake_ddgs({"bing": ["/go/v1/abc"], "yahoo": ["https://acme.com.bd/"]})
    status, results = free_search.query("acme")
    assert status == "ok" and [r["url"] for r in results] == ["https://acme.com.bd/"]


def test_empty_answer_is_believed_when_any_engine_still_works(free_search, monkeypatch):
    monkeypatch.setattr(free_search, "_ddgs_query",
                        lambda q, backend: [{"url": "x"}] if q.startswith("Microsoft") and backend == "yahoo" else [])
    assert free_search.query("no such company")[0] == "none"


def test_cached_answers_expire(free_search, monkeypatch):
    calls = []
    monkeypatch.setattr(free_search, "_live", lambda q, kind: (calls.append(q), ("ok", [{"url": "u"}]))[1])
    free_search.query("acme", max_age_days=60)
    free_search.query("acme", max_age_days=60)
    assert len(calls) == 1
    free_search.con.execute("UPDATE search_cache SET fetched_at='2020-01-01 00:00:00'")
    free_search.query("acme")                       # no maximum age: the old answer is fine
    assert len(calls) == 1
    free_search.query("acme", max_age_days=60)
    assert len(calls) == 2


# --- sources ---
def test_limit_stops_discovery_early(ctx):
    asked = []

    def query(q, kind, max_age_days):
        asked.append(q)
        return "ok", [{"title": f"Acme {len(asked)}{i}", "url": f"https://acme{len(asked)}{i}.com.bd/", "snippet": ""}
                      for i in range(3)]
    ctx.search = NS(query=query)
    sources.search(ctx, limit=3)
    assert len(asked) == 1


def ecab_member(**changes):
    return {"id": 1, "membership_no": "1", "company_name": "Acme Foods", "website": "https://acme.com.bd",
            "emails": ["owner@acme.com.bd"], "work_phone": "01700000001", "current_office_address": "1 Road, Dhaka",
            "establishment_year": "2015", "short_profile": "Snacks", "owner_name": "Jane Doe",
            "show_information_website": "yes", **changes}


def test_hidden_ecab_members_keep_only_name_website_and_social_pages(ctx, monkeypatch):
    member = ecab_member()
    monkeypatch.setattr(sources, "_get_json", lambda url: {"meta": {"last_page": 1}, "data": [member]})
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    sources.ecab(ctx)
    assert ctx.con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 1

    member["show_information_website"] = "no"       # the member hides their details later
    ctx.con.execute("DELETE FROM runs")
    sources.ecab(ctx)
    company = ctx.con.execute("SELECT * FROM companies").fetchone()
    assert company["website"] == "https://acme.com.bd"
    assert not any(company[f] for f in ["email", "phone", "address", "city", "founded", "description"])
    assert ctx.con.execute("SELECT COUNT(*) FROM contacts").fetchone()[0] == 0
    assert "Jane" not in ctx.con.execute("SELECT raw_json FROM source_items").fetchone()[0]


# --- judge ---
def test_judge_respects_limit_and_sends_no_names(ctx, monkeypatch):
    import anthropic
    sent = []

    def parse(**kw):
        sent.append(kw["messages"][0]["content"])
        return NS(stop_reason="end_turn", parsed_output=judge.Verdict(cx_fit="high", listening_fit="low", reason="Hotline."))
    monkeypatch.setattr(anthropic, "Anthropic", lambda api_key: NS(beta=NS(messages=NS(parse=parse))))
    for n in range(4):
        cid = add_company(ctx, f"Acme {n}", website=f"https://acme{n}.com.bd")
        ctx.con.execute("INSERT INTO contacts (company_id, name, name_key, title, kind) VALUES (?,?,?,?,?)",
                        (cid, "Jane Doe", "jane", "Head of Marketing", "marketing"))
    judge.run(ctx, limit=2)
    assert len(sent) == 2 and "Head of Marketing" in sent[0] and "Jane" not in sent[0]
    assert ctx.con.execute("SELECT COUNT(*) FROM scores WHERE judge_cx='high'").fetchone()[0] == 2


# --- export ---
def test_companies_with_the_same_name_keep_their_own_contacts(ctx):
    first = add_company(ctx, "Acme", website="https://acme.com.bd")
    second = add_company(ctx, "Acme", website="https://acme.net")
    ctx.con.execute("INSERT INTO contacts (company_id, name, name_key, title, kind, linkedin_url) VALUES (?,?,?,?,?,?)",
                    (second, "Jane Doe", "jane", "Head of Marketing at Acme", "marketing", "https://bd.linkedin.com/in/jane"))
    sheet = pd.read_excel(export.run(ctx), sheet_name="Companies", dtype=object).fillna("").set_index("Website")
    assert first != second
    assert sheet.loc["https://acme.net", "Best marketing contact"].startswith("Jane Doe")
    assert sheet.loc["https://acme.com.bd", "Best marketing contact"] == ""


def test_export_works_with_no_data(ctx):
    assert export.run(ctx)


# --- settings and command line ---
def test_relative_database_path_is_inside_the_project(tmp_path):
    config = tmp_path / "t.toml"
    text = open(f"{settings.ROOT}/target.toml", encoding="utf-8").read()
    config.write_text(text.replace('database = ""', 'database = "test.db"')
                      .replace('output_folder = "output"', f"output_folder = '{tmp_path}'"), encoding="utf-8")
    assert settings.load(str(config)).storage.database.startswith(settings.ROOT)


def test_unknown_source_is_a_clear_error(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["run.py", "--sources", "nowhere"])
    with pytest.raises(SystemExit):
        run.main()
    assert "unknown source" in capsys.readouterr().err


def test_details_hidden_later_are_removed_even_if_the_directory_stops_sending_them(ctx, monkeypatch):
    member = ecab_member()
    monkeypatch.setattr(sources, "_get_json", lambda url: {"meta": {"last_page": 1}, "data": [member]})
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    sources.ecab(ctx)
    member.update(show_information_website="no", emails=[], work_phone="", current_office_address="",
                  establishment_year="", short_profile="")
    ctx.con.execute("DELETE FROM runs")
    sources.ecab(ctx)
    company = ctx.con.execute("SELECT * FROM companies").fetchone()
    assert not any(company[f] for f in sources.HIDDEN_FIELDS)


def test_a_basis_mobile_hidden_later_is_removed(ctx, monkeypatch):
    rep = {"name": "Jane Roe", "mobile": "01700000002", "hide_mobile": 0}
    member = {"company_name": "Beta Soft", "membership_no": 7, "representatives_primary": rep}
    monkeypatch.setattr(sources, "_get_json", lambda url: {"meta": {"last_page": 1}, "data": [{"membership_no": 7}]}
                        if "list" in url else {"member": member})
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    sources.basis(ctx)
    rep["hide_mobile"] = 1
    ctx.con.execute("UPDATE source_items SET fetched_at='2020-01-01 00:00:00'")
    sources.basis(ctx)
    assert ctx.con.execute("SELECT phone FROM contacts").fetchone()[0] == ""


def test_text_from_the_web_never_becomes_a_formula(ctx):
    bad = '=HYPERLINK("http://bad.test","Head of Marketing")'
    cid = add_company(ctx, "@SUM(A1)", website="https://acme.com.bd")
    ctx.con.execute("INSERT INTO contacts (company_id, name, name_key, title, kind, phone) VALUES (?,?,?,?,?,?)",
                    (cid, "Jane Doe", "jane", bad, "marketing", "+8801711000000"))
    path = export.run(ctx)
    book = openpyxl.load_workbook(path)
    assert not [c.coordinate for ws in book for row in ws.iter_rows() for c in row if c.data_type == "f"]
    csv_path = path.replace("PROSPECTS_", "CONTACTS_").replace(".xlsx", ".csv")
    row = pd.read_csv(csv_path, dtype=str, encoding="utf-8-sig").iloc[0]
    assert (row["Title"], row["Company"], row["Phone"]) == ("'" + bad, "'@SUM(A1)", "+8801711000000")


def test_the_outreach_list_never_holds_a_formula(tmp_path):
    path = str(tmp_path / "list.xlsx")
    bpl.write([{"company": {"Company": "=1+1"}, "people": [{"Contact": "Jane", "Title": "=2+2", "LinkedIn": "=3+3"}]}], path)
    assert not [c.coordinate for row in openpyxl.load_workbook(path).active.iter_rows() for c in row if c.data_type == "f"]


# --- interrupted work ---
def test_partly_searched_companies_are_searched_again(ctx):
    add_company(ctx, "Acme Foods")
    ctx.s.contacts.max_companies, ctx.s.contacts.per_company = 10, 5
    ctx.s.contacts.role_words = ["marketing"]
    status = ["failed"]
    ctx.search = NS(state={"gave_up": False},
                    query=lambda q, *a: ("none", []) if "head of" in q else (status[0], []))
    steps.find_contacts(ctx)
    status[0] = "none"
    steps.find_contacts(ctx)
    assert ctx.con.execute("SELECT status FROM contact_runs").fetchone()[0] == "ok"


def test_unreachable_sites_are_tried_again(ctx, monkeypatch):
    add_company(ctx, "Acme", website="https://acme.com.bd")
    answers = [{"site_status": "unreachable"}, {"site_status": "alive"}]
    monkeypatch.setattr(web, "site_evidence", lambda url: answers.pop(0))
    steps.enrich(ctx)
    steps.enrich(ctx)
    assert ctx.con.execute("SELECT site_status FROM evidence").fetchone()[0] == "alive"


def test_stopping_the_website_step_drops_the_queued_sites(ctx, monkeypatch):
    for n in range(30):
        add_company(ctx, f"Acme {n}", website=f"https://acme{n}.com.bd")
    visited = []
    monkeypatch.setattr(web, "site_evidence",
                        lambda url: (visited.append(url), time.sleep(0.05), {"site_status": "alive"})[2])
    real = steps.as_completed

    def stopped(futures):
        yield next(real(futures))
        raise KeyboardInterrupt
    monkeypatch.setattr(steps, "as_completed", stopped)
    with pytest.raises(KeyboardInterrupt):
        steps.enrich(ctx, workers=2)
    time.sleep(0.3)
    assert len(visited) < 10


# --- different companies, and people who moved ---
def test_shared_link_pages_do_not_merge_companies(ctx):
    for host in ["linktr.ee", "bit.ly", "wa.me", "business.site"]:
        a = db.upsert_company(ctx.con, {"name": f"Acme {host}", "website": f"https://{host}/a"}, "test")
        b = db.upsert_company(ctx.con, {"name": f"Beta {host}", "website": f"https://{host}/b"}, "test")
        assert a != b


@pytest.mark.parametrize("name, url, taken", [
    ("Dhaka Foods Ltd", "https://www.dhakabank.com.bd/", False),
    ("Acme FinTech", "https://acme.com.bd/", True),
    ("Acme Foods", "https://acmefoodsbd.com/", True),
])
def test_a_partial_website_match_must_start_the_same_way(ctx, name, url, taken):
    db.upsert_company(ctx.con, {"name": name}, "test")
    ctx.search = NS(query=lambda *a: ("ok", [{"url": url, "title": "t", "snippet": "Bangladesh"}]))
    steps.find_websites(ctx)
    assert bool(ctx.con.execute("SELECT website FROM companies").fetchone()[0]) is taken


@pytest.mark.parametrize("later, current", [
    ("Head of Marketing at Globex", 0),
    ("Head of Marketing", 1),                  # says nothing about where: keep
    ("Ex-Head of Marketing at Acme Foods", 0),
    ("Head of Marketing at Acme Fo...", 1),    # cut off by the search engine
    ("Head of Marketing at Acme", 1),          # the same company, written short
])
def test_a_contact_who_moved_is_marked(ctx, later, current):
    add_company(ctx, "Acme Foods")
    ctx.s.contacts.max_companies, ctx.s.contacts.per_company = 10, 1
    ctx.s.contacts.role_words = ["marketing"]
    heads = {"jane": "Head of Marketing at Acme Foods"}
    ctx.search = NS(state={"gave_up": False}, query=lambda *a: ("ok", [
        {"url": f"https://bd.linkedin.com/in/{k}", "title": f"{k.title()} Doe - {v} | LinkedIn", "snippet": "Dhaka"}
        for k, v in heads.items()]))
    steps.find_contacts(ctx)
    heads.update(jane=later, rina="Chief Marketing Officer at Acme Foods")       # ranks above Jane
    ctx.con.execute("UPDATE contact_runs SET checked_at='2020-01-01 00:00:00'")
    steps.find_contacts(ctx)
    assert ctx.con.execute("SELECT is_current FROM contacts WHERE name='Jane Doe'").fetchone()[0] == current
