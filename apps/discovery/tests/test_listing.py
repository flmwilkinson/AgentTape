"""What counts as an agent.

``labelled_projects.jsonl`` holds about 300 real GitHub projects as they
were on 27 December 2026, sorted by hand into agents (including agent
frameworks and MCP servers) and everything else. If a rule change breaks
this test, look at what it now gets wrong before moving a limit.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import pytest
from discovery import listing
from discovery.listing import judge, known_projects

CASES = [
    json.loads(line)
    for line in (Path(__file__).parent / "labelled_projects.jsonl").read_text(encoding="utf-8").splitlines()
]


def test_rules_alone_get_real_projects_right(monkeypatch):
    monkeypatch.setattr(listing, "known_projects", dict)
    got = Counter((c["agent"], judge(c).verdict) for c in CASES)
    agents = sum(n for (is_agent, _), n in got.items() if is_agent)
    others = sum(n for (is_agent, _), n in got.items() if not is_agent)
    # Descriptions only, no readme: about a fifth can't be told yet.
    assert got[True, "list"] / agents >= 0.75
    assert got[True, "no"] / agents <= 0.04
    assert got[False, "list"] / others <= 0.03


WELL_KNOWN = """
OpenHands/OpenHands openclaw/openclaw Kilo-Org/kilocode aaif-goose/goose Aider-AI/aider
usestrix/strix xai-org/grok-build browser-use/browser-use n8n-io/n8n Significant-Gravitas/AutoGPT
FoundationAgents/OpenManus agent0ai/agent-zero langchain-ai/langchain upstash/context7
modelcontextprotocol/servers
""".split()


@pytest.mark.parametrize("repo", WELL_KNOWN)
def test_well_known_agents_are_listed(repo):
    # With no description at all, as a Hacker News link would arrive.
    j = judge({"full_name": repo, "stargazers_count": 20_000})
    if repo in known_projects() or repo.lower() in known_projects():
        assert j.verdict == "list"
    else:
        assert j.verdict == "unclear"  # looked up before anything is decided


@pytest.mark.parametrize(
    ("payload", "verdict", "kind"),
    [
        ({"description": "A coding agent for your terminal"}, "list", "agent"),
        ({"description": "Your personal AI trading agent"}, "list", "agent"),
        ({"description": "Python framework for building AI agents"}, "list", "framework"),
        ({"description": "MCP server for Postgres"}, "list", "mcp-server"),
        ({"description": "Memory for AI coding agents"}, "no", "tool for agents"),
        ({"description": "A curated list of AI agents"}, "no", "reading list"),
        ({"description": "12 lessons to build AI agents"}, "no", "course or guide"),
        ({"description": "Agent skills for Claude Code"}, "no", "skill or plugin"),
        ({"description": "The headless browser for AI agents"}, "unclear", "unknown"),
        ({"description": "A coding agent", "archived": True}, "no", "archived"),
        ({"description": "A coding agent", "fork": True}, "no", "fork"),
        ({"description": "A coding agent", "stargazers_count": 3}, "early", "agent"),
        ({"description": "A coding agent", "stargazers_count": 440, "forks_count": 0}, "early", "agent"),
        ({"description": "A coding agent", "stargazers_count": 440, "forks_count": 9}, "list", "agent"),
        ({"description": "Stateful agents.", "readme": "Agents that remember."}, "unclear", "unknown"),
        ({"description": "Real estate agent directory", "readme": "Homes."}, "no", "not AI"),
        ({"description": "It does things.", "readme": "Nova is a coding agent."}, "list", "agent"),
    ],
)
def test_examples(payload, verdict, kind):
    j = judge({"full_name": "o/thing", "stargazers_count": 100, **payload})
    assert (j.verdict, j.kind) == (verdict, kind), j.why


def test_a_new_project_with_a_famous_name_waits():
    p = {"full_name": "adelcetin/open-hands", "description": "Open-source AI coding agent",
         "stargazers_count": 440, "forks_count": 40}
    new = datetime.now(UTC).isoformat()
    assert judge({**p, "created_at": new}).verdict == "early"
    assert judge({**p, "created_at": "2024-01-01T00:00:00Z"}).verdict == "list"
    assert judge({**p, "full_name": "OpenHands/OpenHands", "created_at": new}).verdict == "list"


def test_hand_checked_answers_dont_contradict_each_other():
    data = json.loads(listing.KNOWN_PATH.read_text(encoding="utf-8"))
    listed, not_listed = ({r.lower() for r in data[k]} for k in ("list", "no"))
    assert not listed & not_listed
    assert len(listed) == len(data["list"]) and len(not_listed) == len(data["no"])
    assert set(data["list"].values()) == {"agent", "framework", "mcp-server"}


# Real projects the first version of these rules listed by mistake, found by
# running the search on 30 December 2026.
NOT_AGENTS = [
    ("NebuSec/ArtexPot", "Honeypots that hack the hacking agent back", ""),
    ("StiensWout/fleet-public", "A showcase of running T3 Code and coding agents across several machines. Adapt, don't copy.", "Coding agents do most of the work, and I make the calls."),
    ("x/coregold-ai-agent-prepaid-card-circuit-breaker", "AI agent spend control", ""),
    ("4DCodeGym/4DCodeGym", "4DCodeGym: Benchmarking Coding Agents for Cinematic Video Creation", ""),
    ("LiixTT/BeyondDRC", "Benchmarking LLM agents against human experts in analog IC layout", ""),
    ("Vedmeena21/fastest-growing-ai-repos", "20 GitHub repos that gained thousands of stars: coding agents, skills and developer tools", ""),
    ("vbuterin/lunarproxy", "Agent proxy that does three layers of privacy", ""),
    ("corasan/platelet", "Pixel art tool for AI agents.", "An agent writes a small text file and gets sprites."),
    ("babarot/rexiew", "Review your coding agent's diff in Rex, and send your comments back to it.", "An agent changes many files in one go, and you read them."),
    ("proofofian/spendgate", "A layer 1 where AI agents can spend within limits", "An owner grants an agent a budget."),
    ("onehouseinc/SpurDB", "An open-source database on object storage for AI agents", "Agents send traces with any OpenTelemetry exporter."),
    ("liusheng22/wxkit", "为 AI Agent 打造的微信工具箱。", ""),
    ("e/switch-ai-models-sample", "One Strands Agents harness agent that switches model on every turn", ""),
    ("ultraworkers/claw-code", "An agent-managed museum exhibit, built in Rust", ""),
]
# And ones the stricter rules must still list.
STILL_AGENTS = [
    ("google-gemini/gemini-cli", "An open-source AI agent that brings the power of Gemini directly into your terminal."),
    ("langbot-app/LangBot", "AI agents that work in your chats"),
    ("anomalyco/opencode", "The open source coding agent."),
    ("lobehub/lobehub", "LobeHub - Super-Agents on Your Team."),
    ("vxcontrol/pentagi", "Fully autonomous AI Agents system capable of performing complex penetration testing tasks"),
    ("Budibase/budibase", "AI agents, automations and apps that run your operations. Model agnostic."),
    ("earendil-works/pi", "AI agent toolkit: unified LLM API, agent loop, TUI, coding agent CLI"),
    ("agno-agi/agno", "The proactive agent platform"),
    ("langchain-ai/langgraph", "Build resilient agents."),
    ("can1357/oh-my-pi", "⌥ Coding agent with the IDE wired in."),
    ("dreamshiftdev/dreamshift", "Background AI agents with your tools, logins and connectors."),
    ("NousResearch/hermes-agent", "The agent that grows with you"),
    ("HKUDS/nanobot", "Your lightweight open-source personal agent."),
]


@pytest.mark.parametrize(("repo", "description", "readme"), NOT_AGENTS)
def test_things_that_only_mention_agents_are_not_listed(repo, description, readme):
    j = judge({"full_name": repo, "description": description, "readme": readme,
               "stargazers_count": 200, "forks_count": 20})
    assert j.verdict in ("no", "unclear"), j.why


@pytest.mark.parametrize(("repo", "description"), STILL_AGENTS)
def test_real_agents_survive_the_stricter_rules(repo, description):
    j = judge({"full_name": repo, "description": description, "topics": ["ai-agents"],
               "stargazers_count": 200, "forks_count": 20})
    assert j.verdict == "list", j.why


def test_a_popular_project_is_not_dropped_for_a_topic_alone():
    p = {"full_name": "someone/popular", "topics": ["agent-skills"], "forks_count": 9_000,
         "description": "The open-source app everyone uses to manage work"}
    assert judge({**p, "stargazers_count": 125_640}).verdict == "unclear"  # a person decides
    assert judge({**p, "stargazers_count": 900}).verdict == "no"


@pytest.mark.parametrize(
    "description",
    [
        "Open-source voice-and-screen agent. Say it, your Mac does it.",
        "专为数学建模设计的 Agent，自动完成数学建模",
        "Atlas is a deep research agent optimized for prediction tasks",
        "Autonomous Hacking Agent for Red Team",
        "An AI agent development platform with visual tools",
        "An autonomous LLM agent using langchain for tool use.",
        "An AI agent capable of booking travel",
    ],
)
def test_agents_the_first_rules_missed(description: str) -> None:
    found = judge({"full_name": "a/b", "description": description, "topics": ["llm"], "stargazers_count": 300, "forks_count": 20})
    assert found.verdict == "list", found


@pytest.mark.parametrize(
    "description",
    [
        "An agent multiplexer and a full IDE in one window",
        "Coordinate AI agents across your computers from one workspace",
        "A council of AI models scores screenshots, your agent fixes what they find",
        "Free X toolkit for AI agents: read posts and search",
        "Learn harness engineering from a single LLM call to a coding agent",
        "为你的 AI Agent 打造的记忆层",
    ],
)
def test_things_that_only_serve_agents(description: str) -> None:
    found = judge({"full_name": "a/b", "description": description, "topics": ["llm"], "stargazers_count": 300, "forks_count": 20})
    assert found.verdict in ("no", "unclear"), found


def test_an_mcp_server_for_agents_is_still_an_mcp_server() -> None:
    found = judge({
        "full_name": "a/crawler", "stargazers_count": 300, "forks_count": 20,
        "description": "Official Crawler MCP server, the context API for AI agents: search and scrape",
    })
    assert (found.verdict, found.kind) == ("list", "mcp-server")


def test_a_passing_mention_in_the_readme_is_not_enough() -> None:
    p = {"full_name": "a/shield", "stargazers_count": 300, "forks_count": 20, "description": "Runtime defence with AI"}
    assert judge({**p, "readme": "It protects web services, AI agents, databases"}).verdict != "list"
    assert judge({**p, "readme": "Autonomous Red Team Agent. Finds holes."}).verdict == "list"
