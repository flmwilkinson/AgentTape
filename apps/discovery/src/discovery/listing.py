"""Is this project an agent?

``judge`` reads what a project says about itself and answers with one of:

  list     it is an agent, a framework for building agents, or an MCP
           server, and somebody uses it
  early    it is one of those but has almost no users yet, or its stars
           look bought; look again soon
  no       it is something else: a reading list, a course, a prompt or
           skill pack, a benchmark, a model file, a tool *for* agents
  unclear  the text doesn't say. Popular ones go to a person (see
           ``discovery.review``); nothing here is dropped silently.

Nearly every AI project mentions agents, so the word alone proves
nothing. What counts is whether the project says it *is* one ("a coding
agent for the terminal") or helps one ("memory for coding agents").

``known_projects.json`` holds hand-checked answers and always wins.
Bump ``RULES`` after changing anything here, so that projects judged
under the old rules are looked at again.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

RULES = 3
MIN_STARS = 10
# From here up, a topic label alone doesn't turn a project away; it goes to
# a person instead.
POPULAR = 10_000
KNOWN_PATH = Path(__file__).parent / "known_projects.json"

Verdict = Literal["list", "early", "no", "unclear"]


@dataclass(frozen=True)
class Judgement:
    verdict: Verdict
    kind: str  # agent, framework, mcp-server, or what it is instead
    why: str


# ------------------------------------------------------- what it is instead

_I = re.IGNORECASE

# Matched against the project's own name.
_NOT_BY_NAME: list[tuple[str, re.Pattern[str]]] = [
    ("reading list", re.compile(r"\bawesome\b", _I)),
    ("prompts", re.compile(r"\b(prompts?|system prompts?)\b", _I)),
    ("skill or plugin", re.compile(r"\b(skills?|plugins?|dotfiles|cursor ?rules)\b", _I)),
    ("course or guide", re.compile(
        r"\b(course|tutorials?|book|cheat ?sheets?|handbook|roadmap|lessons|interviews?|"
        r"for beginners|from scratch|guide|best practices?|tips|examples?|cookbook|learn|checklist)\b", _I)),
    ("benchmark or dataset", re.compile(r"\bbench|(bench|benchmarks?|dataset|leaderboard|evals?)\b", _I)),
    ("model file", re.compile(r"\b(gguf|mlx|lora)\b", _I)),
    ("sample", re.compile(r"\b(samples?|showcase|demos?)\b", _I)),
    # In December 2026 hundreds of repositories were adverts for payment
    # cards, padded with the names of AI products.
    ("advert", re.compile(r"\b(usdt|vcc|coregold|(prepaid|virtual|credit) cards?)\b", _I)),
]

# Matched against the opening of the description.
_NOT_BY_OPENING: list[tuple[str, re.Pattern[str]]] = [
    ("reading list", re.compile(
        r"\b(curated|awesome) (\S+ ){0,3}(list|collection|directory)\b|"
        r"\b(list|collection|directory|marketplace|compilation) of\b|\bpaper list\b", _I)),
    ("course or guide", re.compile(
        r"\b(\d+\+? )?(lessons|tutorials?|courses?|cheat ?sheets?|handbook|e-?book|roadmap|"
        r"workshop|curriculum|best practices|tips|standards)\b|\b(practical |comprehensive |complete )?guide\b|"
        r"\b(samples?|examples?|demos?) (of|for|built|using)\b|教程|课程|笔记|面试|橙皮书|[《].*[》]|本书|从零", _I)),
    ("prompts", re.compile(r"\b(system )?prompts? (templates?|library|collection|for)\b", _I)),
    ("skill or plugin", re.compile(
        r"\bagent\W{0,2}技能|\bskills? ?[·|@]|"
        r"\b(agent |claude |claude code |codex |coding-agent )skills?\b|\bskills? (for|that|to|pack|collection)\b|"
        r"\bplugins? (for|that|to)\b|\bskills\b.{0,20}\bfor\b|"
        r"\b(rules|instructions|configs?|configurations?|hooks) for\b", _I)),
    ("course or guide", re.compile(r"^\W*learn\b|\bhow to build\b|^\W*building\b.*\bfrom scratch\b", _I)),
    ("reading list", re.compile(r"\b(daily|weekly)[- ]updated?\b.{0,20}\bpapers\b", _I)),
    ("tool or app", re.compile(r"\binference (engine|server)\b|\bsimulator for\b|破甲|去拒答", _I)),
    ("benchmark or dataset", re.compile(
        r"\b\d+ tasks\b|\b(benchmarks?|datasets?|leaderboard) (for|of|that|to)\b|\bbenchmarking\b", _I)),
    ("reading list", re.compile(r"\b\d+\+? (github )?(repos|repositories|projects|resources)\b", _I)),
    ("sample", re.compile(r"^\W*(a|the)? ?(showcase|sample|demo) of\b", _I)),
    ("training code", re.compile(
        r"\breinforcement learning\b|\b(for )?(training|fine-?tuning) (of |your )?(\S+ )?(agents?|llms?|models?|vlms?)\b", _I)),
    ("research code", re.compile(
        r"\bofficial (code|repo\w*|implementation|pytorch)\b|\bcode for (the |our )?(paper|\")|"
        r"\b(ICML|ICLR|NeurIPS|ACL|EMNLP|CVPR|AAAI|SIGMOD)\b.{0,12}\d\d\b", _I)),
    ("tool for agents", re.compile(
        r"\b(memory|observability|tracing|traces|evaluation|evals|gateway|sandbox\w*|proxy|router|"
        r"communication|audit\w*|governance|monitor\w*|directives|dashboard|usage|context)\b"
        r".{0,40}\b(for|of|over|across)\b.{0,40}\bagents?\b", _I)),
]
_NOT_TOPICS: dict[str, str] = {
    **dict.fromkeys(["awesome", "awesome-list", "awesome-lists"], "reading list"),
    **dict.fromkeys(["course", "tutorial", "tutorials", "book", "ebook", "roadmap"], "course or guide"),
    **dict.fromkeys(["system-prompts", "prompts", "chatgpt-prompts"], "prompts"),
    **dict.fromkeys(["benchmark", "dataset"], "benchmark or dataset"),
}

# Real agents carry these topics too, so they only settle a project that
# doesn't call itself one.
_ADDON_TOPICS = {
    "claude-code-plugin", "claude-code-plugins", "claude-plugin", "claude-skills",
    "claude-code-skills", "claude-code-skill", "agent-skill", "agent-skills", "cursor-rules",
    "dsh-plugin", "codex-skills",
}

# ------------------------------------------------------------- what it is

_AI = re.compile(
    r"\b(ai|a\.i\.|llms?|gpts?|genai|chatgpt|openai|anthropic|claude|gemini|deepseek|qwen|ollama|"
    r"mcp|agentic|language models?|machine[- ]learning)\b|大模型|智能体|\bAI", _I)

# Agents of the AI sort, whether or not a model is mentioned.
_AI_AGENT = re.compile(r"\b(coding|autonomous|multi|browser)[- ]agents?\b|\bagent harness\b|\bcoding harness\b|"
    r"\b(research|computer([- ]use)?)[- ]agents?\b", _I)

# "agent" that means something else entirely.
_OTHER_AGENTS = re.compile(
    r"\b(user|monitoring|metrics?|logging|backup|ssh|gpg|telemetry|real[- ]estate|travel|node|"
    r"infrastructure|build|zabbix|datadog|puppet)[- ]agents?\b", _I)

_MAKE = r"(build(ing)?|creat(e|ing)|develop(ing)?|orchestrat(e|ing)|deploy(ing)?|compos(e|ing)|assembl(e|ing))"
_FRAMEWORK = re.compile(
    r"\b(agents?|agentic|multi[- ]agents?)( \w+){0,2} (frameworks?|sdks?|toolkits?|runtime)\b|"
    # "framework for voice agents", but not "for developers and AI agents"
    r"\b(framework|sdk|harness|runtime) for "
    r"((?!(and|or|developers|teams|humans|memory|data(?!-)|evaluating|testing)\b)\S+ ){0,6}(agents?|multi-agent|agentic)\b|"
    # "build voice agents", but not "build system for coding agents"
    + r"\b" + _MAKE + r",?( (?!(for|with|by|of|to|from|system|tool|around|on|graphs?)\b)\S+){0,6} (agents|agentic)\b|"
    r"\bagents? (development|building|builder) platform\b|智能体(开发)?(框架|平台)", _I)

_MCP = re.compile(
    r"\bmcp[- ]servers?\b|\bmodel context pro(tocol|vider)( \(mcp\))? servers?\b|\bmcp for\b", _I)

# Things that act for you without using the word "agent".
_ACTS = re.compile(
    r"\bagentic( \w+){0,3} (tool|cli|ide|editor|assistant|platform|environment|browser|system|coding|"
    r"operating system)\b|"
    r"\b(ai|llm)[- ]?(powered |based |driven )?(\S+ ){0,2}(pair programm\w+|app builder|software engineer|"
    r"employees?|co-?workers?|pentest\w*|penetration test\w*|hackers?|web browser)\b|"
    r"\b(ai|personal|coding|voice|desktop|research|virtual)( \w+){0,2} (assistants?|copilot)\b|"
    r"\b(copilot|assistant) (for|that)\b.*\bai\b|\bvibe[- ]coding (tool|platform|app)\b|"
    r"\bcoding harness\b|\bagent harness\b|\bagent os\b|\bcomputer[- ]use\b|"
    r"\balternatives? to (\S+ ){0,4}(devin|manus|cursor|lovable|v0|claude code|codex|openclaw|grok bot|"
    r"skydive|operator|jules|replit agent)\b|"
    r"\b(devin|manus|cursor|lovable|v0|claude code|codex|openclaw|grok bot|skydive)( \S+){0,3} alternatives?\b|"
    r"(个人|桌面|编程|AI|智能)助(手|理)|(?<![与和为给让])智能体", _I)

_AGENT = re.compile(r"(?<!基于 )\bagents?\b|\bagentes? de ia\b", _I)
# Words before "agent" that make it the thing being served, not the project.
_SERVES = re.compile(
    r"\b(for|with|by|to|from|between|across|like|using|via|your|any|every|each|all|let|lets|give|gives|"
    r"giving|in|features?|featuring|help|helps|helping|connects?|manages?|managing|monitor\w*|runs?|running|works?|into|of|on|"
    r"teach\w*|makes?|turns?|supports?|including|plus|and|or|where|when|which|whose|what|that|have|has|"
    r"grants?|owns?|pays?|hacks?|review\w*|changes?|unite\w*|clean\w*|bridge\w*|orchestrat(es|ing)|"
    r"observ(e|es|ing)|govern(s|ing)?|secur(es|ing)|test(s|ing)?|evaluat(e|es|ing)|train(s|ing)?|"
    r"sandbox(es|ing)?|as|how|our|the coding|"
    r"parallel|multiple|many|other|sub)\b", _I)
# Words after "agent" that make it a part of something else.
_PART = re.compile(
    r"^[- ]?(skills?|技能|proxy|proxies|rules|monitoring|managed|screens|control plane|diffs?|"
    r"quotas?|traces?|browser for|memory|context|tools?\b|workflows?|harnesses|evaluat\w*|observab\w*|sandbox\w*|"
    r"governance|security|infra\w*|marketplace|cli agent|client|communication|protocol|gateway|"
    r"session\w*|trac\w*|usage|config\w*|instructions|prompt\w*|traffic|economy|reliab\w*|cost\w*|"
    r"trees?|packages?|trajectory|path ?finding|path planning|simulator|samples?|quota\w*|teams? and|native|driven|based|agnostic|ready|friendly|first|readable)\b", _I)

# "Your personal trading agent" is the project; "your agent" is the reader's.
_YOUR_OWN = re.compile(
    r"^\W*your( \S+)? (own|personal|private|always-on|lightweight|open-source|new|first|local)\b( \S+){0,3}\s*$", _I)

# "An agent changes many files in one go" is about agents in general, the
# way a readme sets the scene. It doesn't say the project is one.
_IN_GENERAL = re.compile(
    r"^\W*(an?|the|one|most|some|many|today'?s|modern)?\s*((ai|llm|coding|autonomous)\s+){0,2}agents?\s+"
    r"(?!(that|for|which|in|with|on|using|used|who|at|of|capable|able|speciali[sz]\w+|optimi[sz]ed|trained|dedicated|"
    r"focused|aimed|tailored|tuned|developed|created|implemented|inspired|combining|supporting|leveraging|integrat\w+|"
    r"featuring|equipped|specific\w*|service|bot|tool|library|engine|project|team|built|powered|written|designed|and|to|from|by|as|like|inside|"
    r"platform|system|app|application|assistant|framework|toolkit|sdk|workspace|os|harness|cli|"
    r"running|living|working in|made|based|zero|orchestrat\w+|swarms?|teams?|runtime|builder|studio)\b)[a-z]+", _I)
# "为 AI Agent 打造", "给 Agent 用的": made for agents.
# But "专为数学建模设计的 Agent" is an agent made for something.
_FOR_AGENTS_ZH = re.compile(r"(?<![最成作称])[为给让向]([^的]|[你您]的){0,20}?(agents?|智能体)", _I)

# Something you use to look after agents you already have.
_LOOKS_AFTER = re.compile(
    r"^\W*(manage|control|coordinate|visuali[sz]e|keep|monitor|track|watch|supervise|run|see)\b.{0,60}\bagents?\b|"
    r"\bagents? multiplexer\b|\b(3d|pixel|virtual) office\b|"
    r"\b(front-?end|web ?ui|gui|console|control plane|workspace|desktop app|multiplexer|ide)\b"
    r".{0,40}\b(for|of|running|managing)\b.{0,80}\b(agents|agent monitoring|coding agent)\b", _I)
# "speech-to-speech agent": the small word isn't doing its usual job.
_COMPOUND = re.compile(r"(?<=\w)-(and|to|on|in|of|for|by|with)-(?=\w)", _I)
# A readme talks about agents in passing, so there it must be put plainly.
_PLAINLY = re.compile(
    r"\b(is|are)\s+(an?|the|your)\b|^\W*(an?|the|your|open[- ]source)\b|是一?[个款]|"
    # or as a title: "Autonomous Red Team Agent"
    r"^(?!.*\b(your|my)\b)\W*(\S+ ){0,7}agent( (platform|framework|system))?( \([^)]*\))?\W*$", _I)

_SPLIT = re.compile(r"[.;!?|。；！？｜\n]+|\s[—–-]+\s|:\s|，|：|\s\+\s")
# What a sentence is about starts after "X is a" or ", an".
_STARTS_AGAIN = re.compile(r"(?:\b(?:is|are)\s+(?:an?|the|your)?|,\s+(?:an?|the))\s+", _I)


def _clauses(s: str) -> list[str]:
    return [c.strip() for c in _SPLIT.split(s) if c and c.strip()]


def _is_subject(clause: str, start: int) -> bool:
    """Is the phrase starting here the project itself, or what it serves?"""
    if _YOUR_OWN.match(clause[:start]):
        return True
    before = _COMPOUND.sub(" ", clause[:start]).replace("one and only", "only")
    near = _STARTS_AGAIN.split(" ".join(before.split()[-7:]) + " ")[-1]
    return not _SERVES.search(near)


def _says_agent(clause: str) -> bool:
    """Does this clause call the project an agent?"""
    if re.search(r"\bwhat\b", clause, _I) or _IN_GENERAL.match(clause) or _FOR_AGENTS_ZH.search(clause):
        return False
    return any(
        not _PART.match(clause[m.end() :]) and _is_subject(clause, m.start())
        for m in _AGENT.finditer(clause)
    )


def _read(text: str) -> tuple[str, str] | None:
    """(kind, the words that settled it) for one piece of text."""
    clauses = _clauses(text)
    if clauses and (m := _MCP.search(clauses[0])) and _is_subject(clauses[0], m.start()):
        return "mcp-server", m.group(0)
    for c in clauses[:2]:
        if _says_agent(c):
            return ("framework" if _FRAMEWORK.search(c) else "agent"), c
        if m := _FRAMEWORK.search(c):
            return "framework", m.group(0)
        if (m := _ACTS.search(c)) and _is_subject(c, m.start()):
            return "agent", m.group(0)
    return None


# ----------------------------------------------------------------- judge


@lru_cache(maxsize=1)
def known_projects() -> dict[str, dict[str, str]]:
    """Lower-cased repo -> hand-checked answer."""
    data = json.loads(KNOWN_PATH.read_text(encoding="utf-8"))
    return {
        **{r.lower(): {"verdict": "list", "kind": k} for r, k in data["list"].items()},
        **{r.lower(): {"verdict": "no", "kind": k} for r, k in data["no"].items()},
    }


def judge(p: dict[str, Any]) -> Judgement:
    """Judge a candidate's payload. Pure: no network, no database."""
    repo = str(p.get("full_name") or p.get("github_repo") or "")
    if p.get("archived") or p.get("disabled"):
        return Judgement("no", "archived", "the repository is archived")
    if known := known_projects().get(repo.lower()):
        return Judgement(known["verdict"], known["kind"], "checked by hand")  # type: ignore[arg-type]
    if p.get("fork"):
        return Judgement("no", "fork", "a copy of another repository")

    name = re.sub(r"[-_./@]+", " ", repo.split("/")[-1] or str(p.get("name") or ""))
    description = str(p.get("description") or p.get("summary") or "").strip()
    readme = str(p.get("readme") or "").strip()
    topics = {str(t).lower() for k in ("topics", "tags", "keywords") for t in p.get(k) or []}
    opening = " ".join(_clauses(description)[:2]) or " ".join(_clauses(readme)[:1])

    for kind, rx in _NOT_BY_NAME:
        if m := rx.search(name):
            return Judgement("no", kind, f"name: {m.group(0)}")
    first = (_clauses(description) or [""])[0]
    is_mcp = bool((m := _MCP.search(first)) and _is_subject(first, m.start()))
    for kind, rx in _NOT_BY_OPENING:
        # Every MCP server is "for agents"; that's no reason to turn it away.
        if is_mcp and kind == "tool for agents":
            continue
        if m := rx.search(opening):
            return Judgement("no", kind, m.group(0))
    for t in sorted(topics & _NOT_TOPICS.keys()):
        return Judgement("no", _NOT_TOPICS[t], f"topic: {t}")

    if not is_mcp and (m := _LOOKS_AFTER.search(opening)):
        return Judgement("unclear", "unknown", f"looks after other agents: {m.group(0)}"[:160])

    everything = " ".join([name, description, readme, " ".join(topics)])
    found: tuple[str, str] | None = None
    if re.search(r"\bmcp\b(?!.*\b(client|gateway|proxy|registry|inspector)\b)", name, _I) and _AI.search(everything):
        found = ("mcp-server", name)
    found = found or _read(_OTHER_AGENTS.sub(" ", description))
    if found is None and (addon := sorted(topics & _ADDON_TOPICS)):
        if (p.get("stargazers_count") or 0) >= POPULAR:
            return Judgement("unclear", "unknown", f"popular, and only a topic says no: {addon[0]}")
        return Judgement("no", "skill or plugin", f"topic: {addon[0]}")
    if found is None:
        found = _read(_OTHER_AGENTS.sub(" ", readme))
        if found and description and found[0] == "agent" and "agent" in found[1].lower() and not _PLAINLY.search(found[1]):
            found = None
    if found and not (_AI.search(everything) or _AI_AGENT.search(everything)):
        found = None
    if found is None:
        if readme and not _AI.search(everything) and not _AGENT.search(
            _OTHER_AGENTS.sub(" ", everything)
        ):
            return Judgement("no", "not AI", "nothing about AI models")
        return Judgement("unclear", "unknown", "it doesn't say what it is")
    kind, why = found
    if not _has_users(p):
        return Judgement("early", kind, why[:160])
    if doubt := _doubt(p, repo):
        return Judgement("early", kind, doubt)
    return Judgement("list", kind, why[:160])


def _doubt(p: dict[str, Any], repo: str) -> str | None:
    """A reason to wait before listing something that says it's an agent.

    On 27 December 2026 GitHub had dozens of days-old copies of OpenHands,
    SWE-agent, Devika and others under unknown accounts, each with about
    440 stars and no forks. Of 473 new projects with 100 stars, 101 had no
    forks; of 3,361 mostly older ones, 8. We don't want to send anyone to
    those, and a real project only waits until people start using it.
    """
    stars, forks = p.get("stargazers_count") or 0, p.get("forks_count")
    if forks is not None and ((forks == 0 and stars >= 50) or (stars >= 100 and forks * 200 < stars)):
        return f"{stars} stars but {forks} forks"
    owner, _, name = repo.lower().partition("/")
    created = str(p.get("created_at") or "")[:10]
    if name and created > (datetime.now(UTC) - timedelta(days=90)).date().isoformat():
        plain = re.sub(r"[^a-z0-9]", "", name)
        for known, answer in known_projects().items():
            known_owner, _, known_name = known.partition("/")
            if (
                answer["verdict"] == "list"
                and owner != known_owner
                and plain == re.sub(r"[^a-z0-9]", "", known_name)
            ):
                return f"new, with the same name as {known}"
    return None


def _has_users(p: dict[str, Any]) -> bool:
    return (
        (p.get("stargazers_count") or 0) >= MIN_STARS
        or (p.get("downloads") or 0) >= 1000
        or (p.get("points") or 0) >= 50
    )
