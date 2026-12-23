"""Mock ``search_knowledge_base``: keyword ranking over a small set of articles."""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, Field

from agent_harness.tools.base import ToolContext, ToolInput, ToolOutput, ToolSpec

_WORD = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    """
    a an and are as at be by do does for from how i in is it of on or our please
    that the there this to we what when which who with you
    """.split()  # noqa: SIM905
)
_TITLE_WEIGHT = 3


def tokenize(text: str) -> list[str]:
    return [w for w in _WORD.findall(text.lower()) if w not in _STOPWORDS]


class Article(BaseModel):
    id: str
    title: str
    category: str
    tags: list[str]
    content: str


class SearchInput(ToolInput):
    query: str = Field(min_length=2, max_length=300, description="Keywords or a short question.")


class SearchHit(ToolOutput):
    id: str
    title: str
    category: str
    score: float = Field(ge=0)
    content: str


class SearchOutput(ToolOutput):
    query: str
    results: list[SearchHit]


class KnowledgeBase:
    def __init__(self, articles: list[Article]) -> None:
        self._articles = articles
        self._terms = [
            Counter(tokenize(a.title) * _TITLE_WEIGHT + tokenize(" ".join([*a.tags, a.content])))
            for a in articles
        ]
        frequency = Counter(term for terms in self._terms for term in terms)
        self._idf = {t: math.log(1 + len(articles) / n) for t, n in frequency.items()}

    @classmethod
    def load(cls, path: Path) -> KnowledgeBase:
        lines = path.read_text(encoding="utf-8").splitlines()
        return cls([Article.model_validate(json.loads(line)) for line in lines if line.strip()])

    def search(self, query: str, limit: int = 3) -> list[SearchHit]:
        words = set(tokenize(query))
        scored = []
        for article, terms in zip(self._articles, self._terms, strict=True):
            score = sum((1 + math.log(terms[w])) * self._idf[w] for w in words if w in terms)
            if score > 0:
                scored.append((score, article))
        scored.sort(key=lambda pair: (-pair[0], pair[1].id))
        return [
            SearchHit(
                id=a.id, title=a.title, category=a.category, score=round(s, 3), content=a.content
            )
            for s, a in scored[:limit]
        ]

    def spec(self) -> ToolSpec:
        async def handler(arguments: SearchInput, ctx: ToolContext) -> SearchOutput:
            await asyncio.sleep(0.01)
            return SearchOutput(query=arguments.query, results=self.search(arguments.query))

        return ToolSpec(
            name="search_knowledge_base",
            description=(
                "Search internal operations documentation: runbooks, policies, severity "
                "definitions and escalation contacts. Returns up to 3 articles, best match "
                "first. An empty list means nothing matched."
            ),
            input_model=SearchInput,
            output_model=SearchOutput,
            handler=handler,
        )
