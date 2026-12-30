"""Offline tests for the rules on reading company websites. The site is fictional."""
from types import SimpleNamespace as NS

import pytest
import requests

from prospector import sources, steps, web

PAGE = "<html><title>Acme</title><a href='/contact'>Contact</a></html>"


class Site:
    """Stands in for requests: answers from a dictionary and remembers what was asked for."""

    def __init__(self, pages):
        self.pages, self.asked = pages, []

    def get(self, url, **kw):
        assert kw.get("verify", True) is True
        self.asked.append(url)
        got = self.pages.get(url, (404, ""))
        if isinstance(got, Exception):
            raise got
        status, text = got
        # Like requests when no charset is sent: text/* is read as ISO-8859-1.
        return NS(url=url, status_code=status, text=text.encode().decode("iso-8859-1"), content=text.encode(),
                  headers={"content-type": "text/html"}, encoding="ISO-8859-1", history=[], close=lambda: None,
                  iter_content=lambda n: [text.encode()])


@pytest.fixture
def site(monkeypatch):
    def make(pages):
        s = Site(pages)
        monkeypatch.setattr(web, "session", lambda: s)
        monkeypatch.setattr(web, "_robots", {})
        return s
    return make


def test_a_disallowed_site_is_not_read(site):
    s = site({"https://acme.test/robots.txt": (200, "User-agent: *\nDisallow: /"), "https://acme.test": (200, PAGE)})
    assert web.site_evidence("https://acme.test")["site_status"] == web.SKIPPED
    assert s.asked == ["https://acme.test/robots.txt"]


def test_a_disallowed_contact_page_is_left_out(site):
    s = site({"https://acme.test/robots.txt": (200, "User-agent: *\nDisallow: /contact"), "https://acme.test": (200, PAGE)})
    out = web.site_evidence("https://acme.test")
    assert out["site_status"] == "alive" and out["contact_page"] == ""
    assert "https://acme.test/contact" not in s.asked


def test_no_robots_file_means_no_rules(site):
    site({"https://acme.test": (200, PAGE)})
    assert web.site_evidence("https://acme.test")["site_status"] == "alive"


def test_a_broken_certificate_is_not_accepted(site):
    bad = requests.exceptions.SSLError("bad certificate")
    site({"https://acme.test/robots.txt": bad, "https://acme.test": bad, "http://acme.test": bad})
    assert web.site_evidence("https://acme.test")["site_status"] == "unreachable"


def test_a_broken_certificate_is_not_worked_around_over_http(site):
    bad = requests.exceptions.SSLError("bad certificate")
    s = site({"https://acme.test/robots.txt": bad, "https://acme.test": bad, "http://acme.test": (200, PAGE)})
    assert web.site_evidence("https://acme.test")["site_status"] == "unreachable"
    assert "http://acme.test" not in s.asked


@pytest.mark.parametrize("robots", [(200, "\ufeffUser-agent: *\nDisallow: /"), (200, "User-agent: *\nDisallow: /*"), (503, "")])
def test_other_ways_of_saying_no(site, robots):
    site({"https://acme.test/robots.txt": robots, "https://acme.test": (200, PAGE)})
    assert web.site_evidence("https://acme.test")["site_status"] == web.SKIPPED


def test_a_wildcard_rule_for_some_files_does_not_close_the_site(site):
    site({"https://acme.test/robots.txt": (200, "User-agent: *\nDisallow: /*.pdf"), "https://acme.test": (200, PAGE)})
    assert web.site_evidence("https://acme.test")["site_status"] == "alive"


def test_a_bangla_page_that_states_no_encoding_is_read(site):
    site({"https://acme.test": (200, "<html><title>বাংলা</title></html>")})
    assert web.site_evidence("https://acme.test")["page_title"] == "বাংলা"


def test_prices_are_not_hotlines(site):
    site({"https://acme.test": (200, "<p>Tk 16500, BDT 16200, ৳16300, Tk16400, BDT16600. Hotline 16247</p>")})
    assert web.site_evidence("https://acme.test")["hotline_numbers"] == "16247"


@pytest.mark.parametrize("word", ["Display Systems", "Pride Fashions", "Detour", "Ispahani", "Riverbank"])
def test_short_words_only_count_at_the_start_of_a_word(word):
    assert not steps.QUERY_HEAVY.search(word) and "bank" not in str(steps.CONSUMER.search(word))


@pytest.mark.parametrize("word", ["ISP", "ride sharing", "tour operator", "bank"])
def test_the_short_words_still_count(word):
    assert steps.QUERY_HEAVY.search(word)


def test_directories_are_told_who_is_asking():
    assert web.BOT in sources.API_HEADERS["User-Agent"] and "Chrome" not in sources.API_HEADERS["User-Agent"]
