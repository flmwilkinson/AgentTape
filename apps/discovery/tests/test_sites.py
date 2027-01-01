"""Finding closed-source agents from popular websites."""
from __future__ import annotations

import io
import json
import zipfile

import httpx
import pytest
from discovery import sites
from discovery.config import Settings
from discovery.enrichment import EMBED_CHARS, embed_listings
from discovery.promoter import run_promoter
from discovery.scouts.base import QUEUE
from discovery.sites import Home, judge_site, product_name, read_home
from discovery.window import store_candidates
from sqlalchemy import text

SETTINGS = Settings(github_token=None)


def _home(title: str, description: str = "", domain: str = "acme.ai", n: int = 50, repos=()) -> Home:
    return Home(domain, title, "", description, list(repos), n)


# Titles and descriptions as they were on 1 January 2027.
@pytest.mark.parametrize(
    ("title", "description"),
    [
        ("Lovart – World's First AI Design Agent | Create Pro Designs in Minutes", ""),
        ("Command Code - The best coding agent for open models", ""),
        ("ego · the personal agent that works 24/7 across every device", ""),
        ("AI Customer Service Agent for Every Channel | Chatling", ""),
        ("Minimal - AI Customer Support Agents", ""),
        ("AI Agents for CX and EX Automation - Yellow.ai", ""),
        ("Devin: the autonomous software engineer",
         "Devin is an AI coding agent and software engineer that helps developers build better software faster."),
    ],
)
def test_sites_that_say_they_are_an_agent_are_listed(title, description):
    assert judge_site(_home(title, description), True)[0] == "list"


@pytest.mark.parametrize(
    "title",
    [
        "Crypto Tracker Enhanced by AI Agent to Maximize Your Profits",
        "Framer: Free website builder and AI design agent",
        "AI agent testing and red teaming | Promptfoo",
        "E2B | The Enterprise AI Agent Cloud",
        "React Components, UI Screens & Taste for AI Agents | 21st",
        "Exa | Search API for AI Agents — Real-Time Web Data",
        "Agent Security and Operations Platform | Geordie",
        "Put AI agents to work for marketing | Jasper",
        "AI Agents for developers to test | Foo",
        "Real Estate Agent Finder",
        "AI Teammate for Meetings, Email & Slack",
        "AI Video Agent for Short Films & Marketing Videos | Topview",
        "Molecule AI — The OS for AI agent organizations",
    ],
)
def test_sites_that_only_use_the_word_are_not(title):
    assert judge_site(_home(title), True)[0] != "list"


def test_doubts_go_to_a_person():
    agent = "Acme - AI coding agent"
    assert judge_site(_home(agent), False)[0] == "review"  # not popular
    assert judge_site(_home(agent, n=2), True)[0] == "review"  # never mentions it again
    assert judge_site(_home(agent, "Open source, for your terminal"), True)[0] == "review"
    assert judge_site(_home(agent, repos=["acme/acme"]), True)[0] == "code"
    assert judge_site(_home("Acme - Buy this domain: AI coding agent"), True)[0] == "no"
    assert judge_site(_home("AI design agent", domain="framer.com"), True) == ("no", "website builder")
    assert judge_site(_home("Better customer experiences", domain="sierra.ai"), True)[0] == "list"


def test_names_are_written_the_way_the_site_writes_them():
    assert product_name(_home("HARPA AI Browser Agent | ChatGPT", domain="harpa.ai")) == "Harpa"
    assert product_name(Home("harpa.ai", "HARPA AI Browser Agent", "HARPA AI")) == "HARPA AI"
    assert product_name(_home("Jack & Jill: where people meet", domain="jackandjill.ai")) == "Jack & Jill"
    assert product_name(_home("Any title", domain="sierra.ai")) == "Sierra"
    assert product_name(Home("gominimal.ai", "Minimal - AI Customer Support Agents", "Minimal AI")) == "Minimal AI"
    assert product_name(_home("Golf coach", domain="golfcoach.ai")) == "Golf coach"


def test_a_homepage_is_read_whatever_order_its_tags_are_in():
    page = """<head><meta content='An &quot;AI&quot; agent' name="description">
        <meta property="og:site_name" content="Acme"><title>\n Acme &amp; co </title></head>
        <a href="https://github.com/Acme/Agent.git">code</a> <a href="https://github.com/features/x">"""
    home = read_home("acme.ai", page)
    assert (home.title, home.site_name, home.description) == ("Acme & co", "Acme", 'An "AI" agent')
    assert home.repos == ["acme/agent"]


# ------------------------------------------------------------------- the job


def _page(title: str) -> httpx.Response:
    return httpx.Response(200, html=f"<title>{title}</title>" + "agent " * 30)


class Web:
    """The few sites that matter, and a count of what was asked for."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host = request.url.host
        self.asked.append(host)
        if host == "tranco-list.eu":
            out = io.BytesIO()
            with zipfile.ZipFile(out, "w") as z:
                z.writestr("top-1m.csv", "1,google.com\n500,acme.ai\n600,old.ai\n700,down.ai\n800,cafe.ai\n"
                           "900,bigco.com\n200001,tiny.ai\n")
            return httpx.Response(200, content=out.getvalue())
        if host == "marketplace.visualstudio.com":
            return httpx.Response(503)
        if host == "hn.algolia.com":
            return httpx.Response(200, json={"hits": [
                {"url": "https://www.newcomer.com/launch"}, {"url": "https://github.com/a/b"}, {"url": None},
            ]})
        if host == "old.ai":
            return httpx.Response(301, headers={"location": "https://acme.ai/"})
        return {
            "acme.ai": _page("Acme - AI coding agent"),
            "cafe.ai": _page("Cafe - flat whites"),
            "newcomer.com": _page("Newcomer | AI research agent"),
        }.get(host) or httpx.Response(500)


@pytest.mark.asyncio
async def test_popular_agents_are_queued_once_and_unsure_ones_wait(real_redis):
    web = Web()
    async with httpx.AsyncClient(transport=httpx.MockTransport(web), follow_redirects=True) as http:
        counts = await sites.find_sites(real_redis, http, SETTINGS)
        queued = {k: json.loads(v) for k, v in (await real_redis.hgetall(QUEUE)).items()}
        assert list(queued) == ["manual|site:acme.ai"]
        acme = queued["manual|site:acme.ai"]
        assert (acme["name"], acme["search_phrase"], acme["homepage"]) == ("Acme", "acme.ai", "https://acme.ai")
        assert acme["listing"]["closed_source"] is True
        # Popular on Hacker News, but not a popular website yet.
        assert list(await real_redis.hgetall(sites.REVIEW)) == ["newcomer.com"]
        assert (counts["list"], counts["review"], counts["no"]) == (2, 1, 1)
        assert "tiny.ai" not in web.asked and "bigco.com" not in web.asked

        # The next day nothing is fetched again but the lists.
        web.asked.clear()
        assert (await sites.find_sites(real_redis, http, SETTINGS))["looked_at"] == 0
        assert "acme.ai" not in web.asked


async def _queue_and_promote(session, settings, redis_client, home: Home) -> dict:
    await sites.queue_candidates(redis_client, [sites.candidate(home, "AI coding agent", 500)])
    await store_candidates(session, redis_client)
    return await run_promoter(session, settings)


@pytest.mark.asyncio
@pytest.mark.usefixtures("_reset_data")
async def test_a_closed_product_is_listed_unless_we_have_it(session, settings_with_db, real_redis):
    await session.execute(
        text(
            "INSERT INTO agents (id, slug, name, homepage_url, discovered_via, eligibility_status) VALUES "
            "(gen_random_uuid(), 'known', 'Known', 'https://www.app.known.ai/x', 'github_search', 'admitted'), "
            "(gen_random_uuid(), 'nova', 'Nova', NULL, 'github_search', 'admitted')"
        )
    )
    await session.commit()
    acme = _home("Acme - AI coding agent", "Acme is an AI coding agent that fixes bugs.")
    assert (await _queue_and_promote(session, settings_with_db, real_redis, acme))["admitted"] == 1
    row = (
        await session.execute(
            text(
                "SELECT a.homepage_url, a.description, a.github_repo, "
                "a.eligibility_reasons->>'closed_source' AS closed, c.raw_payload->>'search_phrase' AS phrase "
                "FROM agents a JOIN discovery_candidates c ON c.promoted_to_agent_id = a.id WHERE slug = 'acme'"
            )
        )
    ).one()
    assert tuple(row) == (
        "https://acme.ai", "Acme: Acme is an AI coding agent that fixes bugs.", None, "true", "acme.ai"
    )
    # Same website under another name, and same name under another website.
    for taken in (_home("Other | AI coding agent", domain="known.ai"), _home("Nova", domain="nova.dev")):
        out = await _queue_and_promote(session, settings_with_db, real_redis, taken)
        assert (out["admitted"], out["rejected"]) == (0, 1)
    assert (await session.execute(text("SELECT count(*) FROM agents"))).scalar_one() == 3


# ---------------------------------------------------------------- embeddings


@pytest.mark.asyncio
@pytest.mark.usefixtures("_reset_data")
async def test_missing_and_old_embeddings_are_filled_in_one_request(session, monkeypatch):
    def vec(first: float, rest: float) -> str:
        return str([first] * 384 + [rest] * 640 + [0.0] * 512)

    for slug, v, words in (
        ("none", None, "x"), ("local", vec(0.1, 0.0), "x"), ("voyage", vec(0.1, 0.2), "x"),
        ("long", None, "y" * 5000),
    ):
        await session.execute(
            text(
                "INSERT INTO agents (id, slug, name, description, discovered_via, eligibility_status, embedding) "
                "VALUES (gen_random_uuid(), :s, :s, :d, 'github_search', 'admitted', CAST(:v AS vector))"
            ),
            {"s": slug, "v": v, "d": words},
        )
    await session.commit()
    sent: list[list[str]] = []

    def voyage(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content)["input"])
        if len(sent) == 1:
            return httpx.Response(429)
        return httpx.Response(200, json={"data": [{"index": i, "embedding": [0.5] * 1024} for i in range(len(sent[-1]))]})

    real = httpx.AsyncClient
    monkeypatch.setattr("discovery.enrichment.httpx.AsyncClient", lambda **_: real(transport=httpx.MockTransport(voyage)))
    with_key = Settings(voyage_api_key="k")
    assert await embed_listings(session, Settings(voyage_api_key=None)) == 0
    assert await embed_listings(session, with_key) == 0  # busy: nothing is stored
    assert await embed_listings(session, with_key) == 3
    assert await embed_listings(session, with_key) == 0
    assert len(sent) == 2
    assert sum(map(len, sent[-1])) <= EMBED_CHARS
    assert {s.split("\n")[0] for s in sent[-1]} == {"none", "local", "long"}
