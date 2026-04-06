"""GitHub search client for last30days.

Returns GitHub repository and issue/PR results in the same raw shape used by
websearch normalization so the CLI can merge GitHub into the existing web
bucket without introducing a new report schema yet.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional
from urllib.parse import urlencode, urlparse

from . import http

GITHUB_API_BASE = "https://api.github.com"
SEARCH_HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}

DEPTH_LIMITS = {
    "quick": {"repositories": 3, "issues": 3},
    "default": {"repositories": 5, "issues": 5},
    "deep": {"repositories": 8, "issues": 8},
}


def _compact_text(value: Any, limit: int = 280) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _parse_iso_date(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if len(text) >= 10:
        return text[:10]
    return None


def _date_range_qualifier(field: str, from_date: str, to_date: str) -> str:
    if from_date and to_date:
        return f"{field}:{from_date}..{to_date}"
    if from_date:
        return f"{field}:>={from_date}"
    if to_date:
        return f"{field}:<={to_date}"
    return ""


def _repo_name_from_html_url(url: str) -> str:
    try:
        parsed = urlparse(url)
        parts = [part for part in parsed.path.split("/") if part]
        if len(parts) >= 2:
            return f"{parts[0]}/{parts[1]}"
    except Exception:
        pass
    return ""


def _repo_relevance(stars: int, forks: int) -> float:
    score = 0.35
    if stars > 0:
        score += min(0.45, math.log10(stars + 1) / 8)
    if forks > 0:
        score += min(0.15, math.log10(forks + 1) / 10)
    return round(min(0.95, max(0.2, score)), 3)


def _issue_relevance(comments: int, is_pull_request: bool) -> float:
    score = 0.4 + (0.08 if is_pull_request else 0.0)
    if comments > 0:
        score += min(0.35, math.log10(comments + 1) / 4)
    return round(min(0.92, max(0.25, score)), 3)


def _build_repo_query(topic: str, from_date: str, to_date: str) -> str:
    qualifiers = ["fork:false", "archived:false"]
    date_part = _date_range_qualifier("pushed", from_date, to_date)
    if date_part:
        qualifiers.append(date_part)
    return " ".join([topic.strip(), *qualifiers]).strip()


def _build_issue_query(topic: str, from_date: str, to_date: str) -> str:
    qualifiers = ["is:public"]
    date_part = _date_range_qualifier("updated", from_date, to_date)
    if date_part:
        qualifiers.append(date_part)
    return " ".join([topic.strip(), *qualifiers]).strip()


def _dedupe_by_url(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    seen: set[str] = set()
    result: List[Dict[str, Any]] = []
    for item in items:
        url = str(item.get("url") or "").strip().lower().rstrip("/")
        if not url or url in seen:
            continue
        seen.add(url)
        result.append(item)
    return result


def parse_repository_results(response: Dict[str, Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    items = response.get("items", []) if isinstance(response, dict) else []
    if not isinstance(items, list):
        return []

    results: List[Dict[str, Any]] = []
    for index, repo in enumerate(items[:limit] if limit else items):
        if not isinstance(repo, dict):
            continue
        url = str(repo.get("html_url") or "").strip()
        if not url:
            continue

        full_name = _compact_text(repo.get("full_name") or repo.get("name"), limit=140)
        description = _compact_text(repo.get("description"), limit=320)
        date = _parse_iso_date(repo.get("pushed_at") or repo.get("updated_at"))
        stars = _safe_int(repo.get("stargazers_count"))
        forks = _safe_int(repo.get("forks_count"))
        language = _compact_text(repo.get("language"), limit=40)
        topics = [str(topic).strip() for topic in repo.get("topics") or [] if str(topic).strip()]

        detail_parts = []
        if description:
            detail_parts.append(description)
        stats_bits = []
        if stars:
            stats_bits.append(f"{stars} stars")
        if forks:
            stats_bits.append(f"{forks} forks")
        if language:
            stats_bits.append(language)
        if stats_bits:
            detail_parts.append(" · ".join(stats_bits))
        if topics:
            detail_parts.append(f"topics: {', '.join(topics[:4])}")
        snippet = _compact_text(". ".join(part for part in detail_parts if part), limit=500)

        why_parts = []
        if date:
            why_parts.append(f"Updated on {date}")
        if stars:
            why_parts.append(f"{stars} stars")
        if forks:
            why_parts.append(f"{forks} forks")
        if topics:
            why_parts.append(f"topics: {', '.join(topics[:3])}")
        why_relevant = _compact_text(
            f"GitHub repository signal for {full_name}. " + "; ".join(why_parts),
            limit=240,
        )

        results.append(
            {
                "id": f"GHR{index + 1}",
                "title": full_name[:200],
                "url": url,
                "source_domain": "github.com",
                "snippet": snippet,
                "date": date,
                "date_confidence": "high" if date else "low",
                "relevance": _repo_relevance(stars, forks),
                "why_relevant": why_relevant,
            }
        )

    return results


def parse_issue_results(response: Dict[str, Any], limit: Optional[int] = None) -> List[Dict[str, Any]]:
    items = response.get("items", []) if isinstance(response, dict) else []
    if not isinstance(items, list):
        return []

    results: List[Dict[str, Any]] = []
    for index, issue in enumerate(items[:limit] if limit else items):
        if not isinstance(issue, dict):
            continue
        url = str(issue.get("html_url") or "").strip()
        if not url:
            continue

        repo_name = _repo_name_from_html_url(url)
        title = _compact_text(issue.get("title"), limit=180)
        body = _compact_text(issue.get("body"), limit=360)
        date = _parse_iso_date(issue.get("updated_at") or issue.get("created_at"))
        comments = _safe_int(issue.get("comments"))
        state = _compact_text(issue.get("state"), limit=20)
        is_pull_request = bool(issue.get("pull_request"))
        prefix = "PR" if is_pull_request else "Issue"
        headline = _compact_text(f"{prefix} · {repo_name}: {title}" if repo_name else f"{prefix} · {title}", limit=200)

        snippet_parts = []
        if body:
            snippet_parts.append(body)
        if comments:
            snippet_parts.append(f"{comments} comments")
        if state:
            snippet_parts.append(f"state: {state}")
        snippet = _compact_text(". ".join(part for part in snippet_parts if part), limit=500)

        why_bits = []
        if repo_name:
            why_bits.append(repo_name)
        if date:
            why_bits.append(f"updated {date}")
        if comments:
            why_bits.append(f"{comments} comments")
        if state:
            why_bits.append(f"state {state}")
        why_relevant = _compact_text(
            f"GitHub {prefix.lower()} discussion signal. " + "; ".join(bit for bit in why_bits if bit),
            limit=240,
        )

        results.append(
            {
                "id": f"GHI{index + 1}",
                "title": headline,
                "url": url,
                "source_domain": "github.com",
                "snippet": snippet,
                "date": date,
                "date_confidence": "high" if date else "low",
                "relevance": _issue_relevance(comments, is_pull_request),
                "why_relevant": why_relevant,
            }
        )

    return results


class GitHubSearchClient:
    """Simple GitHub search client using the public REST API."""

    def __init__(self, timeout: int = 15):
        self.timeout = timeout

    def _search_url(self, endpoint: str, query: str, per_page: int) -> str:
        params = urlencode(
            {
                "q": query,
                "sort": "updated",
                "order": "desc",
                "per_page": per_page,
            }
        )
        return f"{GITHUB_API_BASE}/search/{endpoint}?{params}"

    def search_repositories(
        self,
        topic: str,
        from_date: str,
        to_date: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        query = _build_repo_query(topic, from_date, to_date)
        response = http.get(
            self._search_url("repositories", query, limit),
            headers=SEARCH_HEADERS,
            timeout=self.timeout,
            retries=1,
        )
        return parse_repository_results(response, limit=limit)

    def search_issues(
        self,
        topic: str,
        from_date: str,
        to_date: str,
        limit: int,
    ) -> List[Dict[str, Any]]:
        query = _build_issue_query(topic, from_date, to_date)
        response = http.get(
            self._search_url("issues", query, limit),
            headers=SEARCH_HEADERS,
            timeout=self.timeout,
            retries=1,
        )
        return parse_issue_results(response, limit=limit)

    def search(
        self,
        topic: str,
        from_date: str,
        to_date: str,
        repository_limit: int,
        issue_limit: int,
    ) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        errors: List[str] = []

        try:
            results.extend(self.search_issues(topic, from_date, to_date, issue_limit))
        except Exception as exc:
            errors.append(f"issues: {type(exc).__name__}: {exc}")

        try:
            results.extend(self.search_repositories(topic, from_date, to_date, repository_limit))
        except Exception as exc:
            errors.append(f"repositories: {type(exc).__name__}: {exc}")

        deduped = _dedupe_by_url(results)
        if deduped:
            return deduped
        if errors:
            raise RuntimeError("; ".join(errors))
        return []


def search_github(
    topic: str,
    from_date: str,
    to_date: str,
    depth: str = "default",
) -> List[Dict[str, Any]]:
    """Search GitHub and return web-like result dicts."""
    limits = DEPTH_LIMITS.get(depth, DEPTH_LIMITS["default"])
    client = GitHubSearchClient()
    return client.search(
        topic,
        from_date,
        to_date,
        repository_limit=limits["repositories"],
        issue_limit=limits["issues"],
    )