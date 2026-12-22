"""
Optional: Claude judges CX platform / social listening fit for the top companies, using the collected evidence.
Runs only when an Anthropic API key is set (target.toml [ranking] or ANTHROPIC_API_KEY).
Each company is judged once; edit the products text in target.toml and clear judged_at to re-judge.
"""
from typing import Literal

from pydantic import BaseModel

from . import db

MODEL = "claude-opus-5-5"


class Verdict(BaseModel):
    cx_fit: Literal["high", "medium", "low", "unknown"]
    listening_fit: Literal["high", "medium", "low", "unknown"]
    reason: str


SYSTEM = """You assess B2B sales fit for two products, using only the evidence given about one company.

{products}

Rate each product's fit as high, medium, low, or unknown (when the evidence is too thin to say).
In "reason", give one or two short sentences that cite the specific evidence behind the ratings."""


def run(ctx, limit=0):
    s, con = ctx.s, ctx.con
    if not s.ranking.anthropic_api_key:
        ctx.log("judge: no Anthropic API key set, skipped (rule-based score is used)")
        return
    import anthropic
    client = anthropic.Anthropic(api_key=s.ranking.anthropic_api_key)
    rows = con.execute(
        "SELECT c.*, sc.reasons, sc.cx, sc.listening, e.page_title, e.meta_description, e.chat_widgets, "
        "e.product_urls, e.site_status FROM companies c JOIN scores sc ON sc.company_id=c.id "
        "LEFT JOIN evidence e ON e.company_id=c.id WHERE c.excluded=0 AND sc.judged_at='' "
        "AND c.id IN (SELECT company_id FROM scores JOIN companies ON companies.id=scores.company_id "
        "             WHERE companies.excluded=0 ORDER BY total DESC LIMIT ?)", (s.ranking.judge_top_n,)).fetchall()
    if limit:
        rows = rows[:limit]
    ctx.log(f"judge: Claude is judging {len(rows)} companies")
    system = SYSTEM.format(products=s.ranking.products.strip())
    done = 0
    for r in rows:
        people = con.execute("SELECT title FROM contacts WHERE company_id=? AND kind='marketing' "
                             "ORDER BY rank_score DESC LIMIT 3", (r["id"],)).fetchall()
        facts = "\n".join(f"{k}: {v}" for k, v in [
            ("Company", r["name"]), ("Industry", r["industry"]), ("City", r["city"]),
            ("Description", r["description"][:500]), ("Website", r["website"]), ("Website status", r["site_status"]),
            ("Website title", r["page_title"]), ("Website description", r["meta_description"]),
            ("Evidence", r["reasons"]), ("Marketing job titles found", "; ".join(p["title"] for p in people)),
        ] if v)
        try:
            resp = client.beta.messages.parse(
                model=MODEL, max_tokens=2000, system=system,
                messages=[{"role": "user", "content": facts}],
                output_format=Verdict, output_config={"effort": "low"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default",
            )
        except anthropic.AuthenticationError:
            ctx.log("judge: the Anthropic API key was rejected; stopping this step")
            return
        except (anthropic.RateLimitError, anthropic.APIConnectionError, anthropic.InternalServerError) as e:
            ctx.log(f"judge: {type(e).__name__}, will continue next run")
            return
        except anthropic.APIStatusError as e:
            ctx.log(f"judge: {r['name']}: API error {e.status_code}, skipped")
            continue
        if resp.stop_reason == "refusal" or not resp.parsed_output:
            continue
        v = resp.parsed_output
        con.execute("UPDATE scores SET judge_cx=?, judge_listening=?, judge_reason=?, judged_at=? WHERE company_id=?",
                    (v.cx_fit, v.listening_fit, v.reason, db.now(), r["id"]))
        con.commit()
        done += 1
    ctx.log(f"judge: {done} companies judged")
