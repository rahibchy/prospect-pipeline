"""Offline tests for search, sources, export and the judge. The network is replaced; all data is fictional."""
from types import SimpleNamespace as NS

import pandas as pd
import pytest

import run
from prospector import db, export, judge, search, settings, sources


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
