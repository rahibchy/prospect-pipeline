"""Offline tests for the rules on reading company websites. The site is fictional."""
from types import SimpleNamespace as NS

import pytest
import requests

from prospector import web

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
        return NS(url=url, status_code=status, text=text, encoding="utf-8", history=[], close=lambda: None,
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
