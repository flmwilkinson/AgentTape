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
