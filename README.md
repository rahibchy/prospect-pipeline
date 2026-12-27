# Prospect Pipeline

[![Tests](https://github.com/rahibchy/prospect-pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/rahibchy/prospect-pipeline/actions/workflows/tests.yml)

A Python command-line tool that builds a B2B prospect list. It finds companies, checks their websites for buying signals, ranks them by rule, and looks for their marketing decision-makers in public search results. The output is an Excel workbook and a CSV for a CRM.

| | |
|---|---|
| **Problem** | TechGarlic needed companies to contact for two B2B products: an omnichannel customer experience (CX) platform and a social listening and market intelligence tool. |
| **Role** | Designed and built it: sources, scoring signals, contact rules and the outreach sheet. |
| **Outcome** | The run of 19 November 2026 ranked 5,468 company records. The outreach list built from it on 22 November holds the top 300. 225 of those have a named person: marketing staff, an executive, or an owner or representative listed in a directory. |

This repository holds code only. Collected data and results are not included.

![Outreach list with fictional sample data](docs/sample-outreach-list.png)

*The outreach list, with fictional sample data. The real sheet also has Email, Phone, Status, Owner and Notes columns.*

## How it works

```mermaid
flowchart LR
    A[target.toml] --> B[discover]
    B --> C[websites]
    C --> D[evidence]
    D --> E[score]
    E --> F[contacts]
    F --> G[judge<br/>optional]
    G --> H[export]
```

| Step | What it does |
|---|---|
| discover | Finds companies by web search, in the public e-CAB and BASIS member directories (Bangladesh), and in any CSV or XLSX files you list. Merges the same company across sources by website, then by name. |
| websites | Searches for the official site of companies found without one. |
| evidence | Reads the homepage, contact page and sitemap. Records chat tools, hotlines, app links, social profiles, product pages, and published phones and emails. |
| score | Adds up fixed points for each product and keeps the reasons. Drops companies that match your exclusion words. |
| contacts | Searches for marketing staff at the top companies. Keeps a person only if the search result ties them to the company and the country, and their title is a marketing or top executive role. |
| judge | With an Anthropic API key, asks Claude for a fit rating and a short reason. Skipped without a key. |
| export | Writes the Excel workbook and the CRM file. |

Finished work is saved in SQLite, so a stopped run continues where it left off.

## Run it

Requires Python 3.11 or newer. No API key is needed.

```bash
git clone https://github.com/rahibchy/prospect-pipeline.git
cd prospect-pipeline
pip install -r requirements.txt
python run.py --sources search --limit 3     # quick test, a few minutes
```

Results are written to `output/`. Other commands:

```bash
python run.py                                # full run, takes hours on free search
python run.py contacts export                # only some steps
python tools/build_prospect_list.py          # outreach list from the latest results
pytest                                       # offline tests
```

On Windows, `run.bat` does a full run. Everything you can change is in `target.toml`, with a comment on each setting: country, industries, sources, search provider, job titles, product descriptions and storage.

## What was measured

| Check | Result |
|---|---|
| Full run, 19 Nov 2026 | 5,468 company records: 5,375 from the two directories only, 93 found or also found by web search. Stopped after searching 223 of the top 300 companies for contacts. |
| People found by web search in that run | 198 people at 111 companies: 107 in marketing roles, 91 top executives. |
| Contact finder on a private, hand-built list of 79 organisations, 19 Nov 2026 | At least one marketing person returned for 67 (85%). It found 22 of the 95 people already on the list. The rules were adjusted using the same list, so expect lower results elsewhere. |

The 225 companies with a named contact include owners and representatives listed in the directories, not only marketing staff.

## Privacy

- It follows each company website's `robots.txt`, checks certificates and identifies itself by name.
- It reads search results, public member directories and company websites. It does not log in to any site or open LinkedIn pages.
- For people found by search it stores the name, job title, profile link and search snippet.
- For directory members it stores the owner or representative where the directory lists one, with the phone and email shown. The outreach list joins these to a search result when the names match.
- For e-CAB members who hide their details, it takes only the company name, website and social links from the directory. BASIS mobile numbers marked hidden are left out.
- If you turn on the judge step, company details and contact job titles are sent to Anthropic. Contact names are not.
- Raw search results are cached in the local database, including people the rules rejected.
- Results stay on your machine. You are responsible for local law and opt-out requests when you use them.

## Limitations

- Search snippets can be out of date. Open the profile before you contact anyone.
- Free search is slow and search engines sometimes block it. The tool pauses, retries and leaves the rest for the next run.
- The e-CAB directory returned no owner or representative names for the 60 members sampled on 22 December 2026, so a new run will find fewer named contacts than the November one.
- The Claude judge and the Serper and Brave search options have not been run with live keys.
- Phone formats, hotline patterns and both directories are specific to Bangladesh. Other countries work through web search only.
- The scoring rules are written in code for the two products above. They have not been checked against sales results.
- Sites with a broken certificate or a `robots.txt` that disallows the tool are not read, so they get no website points. The November run did not have these checks, so a new run will rank some companies differently.

## Structure

```text
run.py, run.bat    runner
target.toml        settings
prospector/        sources, search, website evidence, scoring, contacts, judge, export, database
tools/             outreach list builder, contact finder evaluation
tests/             offline tests with fictional data
```

Built by Rahib Mabsur Chowdhury for a need that came up at work. It contains no company data.
