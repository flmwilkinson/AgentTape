from __future__ import annotations

from discovery.scouts.arxiv_scout import ArxivScout
from discovery.scouts.base import Candidate, Scout
from discovery.scouts.github_search import (
    GithubNewScout,
    GithubSweepScout,
    KnownProjectsScout,
)
from discovery.scouts.hn_firehose import HNFirehoseScout
from discovery.scouts.mcp_registries import MCPRegistriesScout
from discovery.scouts.openrouter_models import OpenRouterModelsScout
from discovery.scouts.package_search import PackageSearchScout

ALL_SCOUTS: list[type[Scout]] = [
    KnownProjectsScout,
    GithubNewScout,
    GithubSweepScout,
    MCPRegistriesScout,
    HNFirehoseScout,
    ArxivScout,
    PackageSearchScout,
    OpenRouterModelsScout,
]

SCOUT_BY_NAME: dict[str, type[Scout]] = {cls.name: cls for cls in ALL_SCOUTS}

__all__ = [
    "ALL_SCOUTS",
    "SCOUT_BY_NAME",
    "ArxivScout",
    "Candidate",
    "GithubNewScout",
    "GithubSweepScout",
    "HNFirehoseScout",
    "KnownProjectsScout",
    "MCPRegistriesScout",
    "PackageSearchScout",
    "Scout",
]
