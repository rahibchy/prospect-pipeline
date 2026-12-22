"""Offline tests for the matching and filtering rules. All companies and people are fictional."""
from types import SimpleNamespace as NS

import pytest

from prospector import contacts, names, web

SETTINGS = NS(target=NS(country_code="bd", cities=["Dhaka", "Chattogram"], country="Bangladesh"),
              contacts=NS(role_words=["marketing", "brand", "growth"]))


# --- company names and domains (used to merge the same company from several sources) ---
def test_legal_suffixes_and_brackets_are_ignored():
    assert names.norm_name("Acme Foods Limited (BD)") == "acme foods"
    assert names.short_name("Acme Foods Ltd.") == "Acme Foods"


def test_domain_is_taken_from_a_url():
    assert names.domain_of("https://www.acme.com.bd/about") == "acme.com.bd"


def test_social_sites_are_not_company_domains():
    assert not names.is_company_domain("facebook.com")
    assert not names.is_company_domain("shop.amazon.co.uk")
    assert not names.is_company_domain("google.com.bd")
    assert names.is_company_domain("acme.com.bd")
    assert names.is_company_domain("acmex.com")          # ends in "x.com", but is not x.com


# --- phone numbers ---
@pytest.mark.parametrize("raw", ["+880 1711-000000", "01711000000", "8801711000000"])
def test_mobile_numbers_are_normalised(raw):
    assert web.norm_phone(raw) == "+8801711000000"


def test_too_short_numbers_are_dropped():
    assert web.norm_phone("123") == ""


# --- seniority ---
def test_seniority_ranks_heads_above_managers_above_interns():
    assert contacts.seniority("Head of Marketing at Acme Foods") > contacts.seniority("Brand Manager")
    assert contacts.seniority("Brand Manager") > contacts.seniority("Intern")


def test_deputy_general_manager_ranks_below_general_manager():
    general = contacts.seniority("General Manager, Marketing")
    assert contacts.seniority("Deputy General Manager, Marketing") < general
    assert contacts.seniority("Assistant General Manager, Marketing") < general


# --- who is kept as a contact ---
def judge(headline, snippet="Dhaka", profile="https://bd.linkedin.com/in/example", name="Jane Doe"):
    return contacts.judge_person("Acme Foods", name, headline, snippet, profile, SETTINGS)


def test_marketing_lead_at_the_company_is_kept():
    person = judge("Head of Marketing at Acme Foods")
    assert person["kind"] == "marketing" and person["is_current"] == 1


def test_person_at_a_different_company_is_dropped():
    assert judge("Brand Manager at Globex") is None


def test_former_staff_are_kept_but_marked_and_ranked_lower():
    current = judge("Head of Marketing at Acme Foods")
    former = judge("Ex-Head of Marketing at Acme Foods")
    assert former["is_current"] == 0
    assert former["rank_score"] < current["rank_score"]


def test_people_outside_the_target_country_are_dropped():
    assert judge("Head of Marketing at Acme Foods", snippet="London",
                 profile="https://uk.linkedin.com/in/example") is None


def test_company_word_in_a_persons_own_name_does_not_count():
    assert judge("Software Engineer", name="Karim Acme") is None
