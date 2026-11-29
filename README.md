# Prospect Pipeline (TechGarlic Prospector)

A B2B prospecting pipeline built at TechGarlic for two products: an omnichannel customer experience (CX) platform and a social listening and market intelligence tool. You describe the companies you want in `target.toml`. The pipeline finds them, checks their websites for buying signals, ranks them for each product, and finds their marketing decision-makers from public search results. It starts from that one settings file and needs no existing data.

This repository contains code only. Scraped company data, contact lists and results are not included.

## How it works

```text
target.toml (country, cities, industries, products)
  -> discover   companies from web search + public member directories (e-CAB, BASIS); duplicates merged
  -> websites   find the official site for companies found without one
  -> evidence   visit each site: chat widgets, WhatsApp/Messenger, hotlines, apps, product pages,
                social profiles, published company phones and emails
  -> score      CX platform signals (customer-query volume) + social listening signals (consumer brand, social presence)
  -> contacts   2-3 web searches per top company for marketing decision-makers on public LinkedIn results
  -> judge      optional: Claude rates fit for each product from the collected evidence (structured output)
  -> export     ranked Excel workbook + CRM-ready CSV
```

Every step is safe to rerun: finished work is kept, searches are cached, and only new or stale work is done.

## Design choices

- **Evidence, not guesses.** Each score comes with the reasons behind it (for example "chat widget", "hotline", "consumer brand signals"), so a salesperson can see why a company ranks where it does.
- **Strict contact rules.** A person is kept only if the company appears in their job title or snippet (not just in their own name), they are in the target country (country LinkedIn subdomain or a listed city), and their title has a marketing word or they are a top executive. Former staff are marked and ranked last.
- **Public information only.** It reads what search engines show; it never logs into LinkedIn or scrapes it. Directory members who chose to hide their details are respected.
- **Resilient free search.** The free search mode detects when an engine blocks it (an empty answer is only trusted after a test query succeeds), starts a fresh session, pauses and retries. Serper or Brave API keys are supported for speed.
- **LLM as an optional second opinion.** The rule-based score always works; the Claude judge only adds a fit rating and a one-line reason for the top companies.

## Measured accuracy

- **Against a hand-built list of 79 organisations** with known marketing contacts (`python tools/eval_contacts.py`): 84% got at least one marketing person, checked for company and country; 12 got nobody, mostly brands sold through a distributor or parent with a different name.
- **Hand check of a real run:** of 30 randomly chosen people found for top-ranked companies, 24 (80%) were the right company and a marketing or top-executive role, 3 were wrong (similarly named companies, or a mixed-up snippet) and 3 could not be told from the snippet alone.

## Output

- `output/PROSPECTS_<date>.xlsx`: Summary, Companies (ranked, with best marketing contact, evidence, company phones and emails) and Contacts (one row per person).
- `output/CONTACTS_<date>.csv`: the same people, ready to import into a CRM.
- `tools/build_prospect_list.py`: a plain outreach sheet for the sales team (one block per company, Status / Owner / Notes carried over between runs).

## Run it

```bash
pip install -r requirements.txt
python run.py                      # every step
python run.py --limit 20           # quick test: at most 20 companies per step
python run.py contacts export      # only some steps
python run.py --sources search     # web search only, no directories
```

On Windows you can double-click `run.bat`. Settings are in `target.toml`:

| Section | What it changes |
|---|---|
| `[target]` | Country, cities, industry keywords, exclusions |
| `[sources]` | Web search, e-CAB, BASIS, extra CSV/XLSX files |
| `[search]` | `free` (default) or a Serper / Brave API key |
| `[contacts]` | Job-title words, how many companies and people per company |
| `[ranking]` | Optional Anthropic API key, how many companies to judge, and the product descriptions Claude judges against |
| `[storage]` | Database location (outside OneDrive by default) and output folder |

## Tech stack

Python, SQLite, requests, BeautifulSoup, ddgs (multi-engine web search), pandas, openpyxl, Anthropic API with Pydantic structured output.

## Project structure

```text
run.py, run.bat           runner for the current pipeline
target.toml               settings
prospector/               sources, search, web evidence, contacts, scoring steps, judge, export, database
tools/                    outreach list builder, contact accuracy test
run_pipeline.py, pipeline/, Enricher/
                          first version, built on scraped association member lists (kept for reference;
                          needs the original data folders, which are not in this repository)
```

## Limitations

- Contacts come from search snippets, which can be months old; open the profile before reaching out.
- Small companies found only through web search often have no findable marketing person; their published company phone and email are the way in.
- The Serper and Brave adapters and the Claude judge step have not yet been run against live keys; start with `--limit 5`.

Built by Rahib Mabsur Chowdhury.
