from __future__ import annotations

import json
import math
import os
import re
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from flask import Flask, jsonify, render_template, request

try:
    from deep_translator import GoogleTranslator
except ImportError:
    GoogleTranslator = None


REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5007
MAX_JOBS = 20
MAX_OUTPUT_CHARS = 200_000
DEFAULT_HISTORY_PAGE_SIZE = 12
RECENT_JOB_LIMIT = 8
SUMMARY_HIGHLIGHT_LIMIT = 6
FINDING_LIMIT = 8
EVIDENCE_LIMIT = 4
WEBUI_DATA_DIR = REPO_ROOT / ".last30days-webui"
WEBUI_JOBS_DIR = WEBUI_DATA_DIR / "jobs"
WEBUI_HISTORY_INDEX = WEBUI_DATA_DIR / "history.json"
WEBUI_TRANSLATION_CACHE = WEBUI_DATA_DIR / "translation-cache.vi.json"
ANSI_ESCAPE_RE = re.compile(r"\x1B(?:\][^\x07]*(?:\x07|\x1B\\)|[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")
TRANSLATION_TEXT_LIMIT = 320
TRANSLATION_CACHE_LIMIT = 2000
TOPIC_SUGGESTION_LIMIT = 10
TOPIC_SUGGESTION_ENTRY_LIMIT = 24

SOURCE_SPECS = [
    ("reddit", "Reddit", "Reddit"),
    ("x", "X", "X"),
    ("youtube", "YouTube", "YouTube"),
    ("hackernews", "Hacker News", "Hacker News"),
    ("polymarket", "Polymarket", "Polymarket"),
    ("github", "GitHub", "GitHub"),
    ("xiaohongshu", "Xiaohongshu", "Xiaohongshu"),
    ("web", "Web", "Web"),
    ("tiktok", "TikTok", "TikTok"),
    ("instagram", "Instagram", "Instagram"),
    ("bluesky", "Bluesky", "Bluesky"),
    ("truthsocial", "Truth Social", "Truth Social"),
]

SEARCH_SOURCE_ALIASES = {
    "hackernews": "hn",
    "xiaohongshu": "xhs",
}

DEFAULT_TOPIC_SUGGESTIONS = [
    {
        "topic": "Claude Code",
        "search": "x,hn,youtube",
        "kind": "starter",
        "labelVi": "Khởi động nhanh",
        "labelEn": "Starter",
        "reasonEn": "Good baseline topic to track coding-agent workflows, release chatter, and developer sentiment.",
        "reasonVi": "Chủ đề khởi động tốt để theo dõi coding agents, phản ứng của dev và các đợt cập nhật công cụ.",
    },
    {
        "topic": "GPT-5.4 coding agent",
        "search": "x,hn,youtube,web",
        "kind": "starter",
        "labelVi": "Khởi động nhanh",
        "labelEn": "Starter",
        "reasonEn": "Useful when you want current discussion about agent reliability, benchmarks, and real-world usage.",
        "reasonVi": "Phù hợp khi cần xem thảo luận mới về độ ổn định, benchmark và trải nghiệm dùng agent thực tế.",
    },
    {
        "topic": "AI coding agents",
        "search": "x,hn,youtube,reddit",
        "kind": "starter",
        "labelVi": "Khởi động nhanh",
        "labelEn": "Starter",
        "reasonEn": "Broad topic that quickly surfaces tool comparisons, best practices, and market momentum.",
        "reasonVi": "Chủ đề rộng giúp lộ ra nhanh các bài so sánh công cụ, best practices và đà tăng trưởng của thị trường.",
    },
]


@dataclass
class CommandSpec:
    title: str
    command: list[str]
    description: str


def _looks_like_vietnamese(text: str) -> bool:
    normalized = str(text or "").lower()
    if not normalized:
        return False
    vietnamese_chars = "ăâêôơưđáàảãạấầẩẫậắằẳẵặéèẻẽẹếềểễệíìỉĩịóòỏõọốồổỗộớờởỡợúùủũụứừửữựýỳỷỹỵ"
    if any(ch in normalized for ch in vietnamese_chars):
        return True
    padded = f" {normalized} "
    common_tokens = (" không ", " của ", " và ", " với ", " trong ", " được ", " theo ")
    return any(token in padded for token in common_tokens)


class TranslationService:
    def __init__(self, cache_path: Path):
        self.cache_path = cache_path
        self._lock = threading.Lock()
        self._cache: Optional[dict[str, str]] = None

    def translate_to_vi(self, text: str) -> str:
        source_text = _compact_whitespace(text, limit=TRANSLATION_TEXT_LIMIT)
        if not source_text:
            return ""
        if _looks_like_vietnamese(source_text):
            return source_text

        with self._lock:
            cache = self._load_cache_locked()
            cached = cache.get(source_text)
            if cached:
                return cached

        translated = ""
        if GoogleTranslator is not None:
            try:
                translated = str(GoogleTranslator(source="auto", target="vi").translate(source_text) or "")
            except Exception:
                translated = ""

        translated = _compact_whitespace(translated, limit=TRANSLATION_TEXT_LIMIT)
        if not translated:
            return ""

        with self._lock:
            cache = self._load_cache_locked()
            cache[source_text] = translated
            while len(cache) > TRANSLATION_CACHE_LIMIT:
                oldest_key = next(iter(cache))
                cache.pop(oldest_key, None)
            self._write_cache_locked(cache)
        return translated

    def _load_cache_locked(self) -> dict[str, str]:
        if self._cache is not None:
            return self._cache
        if not self.cache_path.is_file():
            self._cache = {}
            return self._cache
        try:
            payload = json.loads(self.cache_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            payload = {}
        self._cache = payload if isinstance(payload, dict) else {}
        return self._cache

    def _write_cache_locked(self, cache: dict[str, str]) -> None:
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = self.cache_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False), encoding="utf-8")
        temp_path.replace(self.cache_path)


TRANSLATION_SERVICE = TranslationService(WEBUI_TRANSLATION_CACHE)


def _clean_output(text: str) -> str:
    if not text:
        return ""
    text = ANSI_ESCAPE_RE.sub("", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in {"\n", "\t"} or ord(ch) >= 32)


def _compact_whitespace(value: Any, limit: int = 220) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _headline_for_item(source_key: str, item: dict[str, Any]) -> str:
    if source_key in {"reddit", "youtube", "web", "github", "xiaohongshu", "polymarket"}:
        return _compact_whitespace(item.get("title"))
    if source_key == "hackernews":
        return _compact_whitespace(item.get("title") or item.get("text"))
    return _compact_whitespace(item.get("text") or item.get("title"))


def _score_for_item(item: dict[str, Any]) -> int:
    score_value = item.get("score")
    try:
        return int(score_value)
    except (TypeError, ValueError):
        return 0


def _range_bounds(report_data: dict[str, Any]) -> tuple[str, str]:
    range_data = report_data.get("range") or {}
    range_from = range_data.get("from") or report_data.get("range_from") or "recent"
    range_to = range_data.get("to") or report_data.get("range_to") or "now"
    return str(range_from), str(range_to)


def _format_metric_value(value: Any) -> str:
    if isinstance(value, float):
        if value.is_integer():
            return str(int(value))
        return f"{value:.2f}".rstrip("0").rstrip(".")
    return str(value)


def _safe_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _search_alias_for_key(source_key: str) -> str:
    normalized = str(source_key or "").strip().lower()
    return SEARCH_SOURCE_ALIASES.get(normalized, normalized)


def _dedupe_strings(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        compact = str(value or "").strip()
        if not compact:
            continue
        lookup = compact.lower()
        if lookup in seen:
            continue
        seen.add(lookup)
        result.append(compact)
    return result


def _topic_from_entry(entry: dict[str, Any]) -> str:
    summary = entry.get("summary") or {}
    topic = str(summary.get("topic") or "").strip()
    if topic:
        return topic
    title = str(entry.get("title") or "").strip()
    if title.lower().startswith("research:"):
        return title.split(":", 1)[1].strip()
    return title


def _summary_search_sources(summary: dict[str, Any], fallback_key: str = "") -> list[str]:
    keys = [_search_alias_for_key(item.get("key") or "") for item in summary.get("counts") or []]
    if fallback_key:
        keys.append(_search_alias_for_key(fallback_key))
    return _dedupe_strings(keys)


def _is_xiaohongshu_item(item: dict[str, Any]) -> bool:
    source_domain = str(item.get("source_domain") or "").strip().lower()
    url = str(item.get("url") or "").strip().lower()
    return source_domain.endswith("xiaohongshu.com") or "xiaohongshu.com" in url


def _is_github_item(item: dict[str, Any]) -> bool:
    source_domain = str(item.get("source_domain") or "").strip().lower()
    url = str(item.get("url") or "").strip().lower()
    return source_domain.endswith("github.com") or "github.com/" in url


def _report_items_for_source(report_data: dict[str, Any], source_key: str) -> list[dict[str, Any]]:
    if source_key == "github":
        return [
            item for item in (report_data.get("web") or [])
            if isinstance(item, dict) and _is_github_item(item)
        ]
    if source_key == "xiaohongshu":
        return [
            item for item in (report_data.get("web") or [])
            if isinstance(item, dict) and _is_xiaohongshu_item(item)
        ]
    if source_key == "web":
        return [
            item for item in (report_data.get("web") or [])
            if isinstance(item, dict) and not _is_xiaohongshu_item(item) and not _is_github_item(item)
        ]
    items = report_data.get(source_key) or []
    return items if isinstance(items, list) else []


def _default_topic_suggestions(limit: int = TOPIC_SUGGESTION_LIMIT) -> list[dict[str, Any]]:
    suggestions: list[dict[str, Any]] = []
    for index, item in enumerate(DEFAULT_TOPIC_SUGGESTIONS[:limit]):
        topic = str(item.get("topic") or "").strip()
        topic_vi = TRANSLATION_SERVICE.translate_to_vi(topic) or topic
        suggestion = dict(item)
        suggestion.update(
            {
                "id": f"starter-{index}",
                "topicVi": topic_vi,
                "score": max(1, limit - index),
                "sourceKeys": _dedupe_strings(str(item.get("search") or "").split(",")),
                "sourceLabelsVi": [],
                "sourceLabelsEn": [],
                "reportCount": 0,
            }
        )
        suggestions.append(suggestion)
    return suggestions


def _build_topic_suggestions(entries: list[dict[str, Any]], limit: int = TOPIC_SUGGESTION_LIMIT) -> list[dict[str, Any]]:
    if not entries:
        return _default_topic_suggestions(limit=limit)

    topic_aggregate: dict[str, dict[str, Any]] = {}
    signal_candidates: list[dict[str, Any]] = []

    for index, entry in enumerate(entries[:TOPIC_SUGGESTION_ENTRY_LIMIT]):
        summary = entry.get("summary") or {}
        topic = _topic_from_entry(entry)
        findings = summary.get("findings") or []
        counts = summary.get("counts") or []
        recency_weight = max(1, TOPIC_SUGGESTION_ENTRY_LIMIT - index)
        signal_volume = sum(_safe_int(item.get("count")) for item in counts)
        source_labels_vi = _dedupe_strings([str(item.get("sourceVi") or "") for item in counts])[:3]
        source_labels_en = _dedupe_strings([str(item.get("sourceEn") or "") for item in counts])[:3]
        search_sources = _summary_search_sources(summary)

        if topic:
            key = topic.lower()
            topic_entry = topic_aggregate.setdefault(
                key,
                {
                    "id": f"topic::{len(topic_aggregate)}",
                    "topic": topic,
                    "topicVi": TRANSLATION_SERVICE.translate_to_vi(topic) or topic,
                    "kind": "history-topic",
                    "labelVi": "AI gợi ý từ lịch sử",
                    "labelEn": "History trend",
                    "reasonEn": "",
                    "reasonVi": "",
                    "search": ",".join(search_sources[:3]) or "x,hn,youtube",
                    "sourceKeys": [],
                    "sourceLabelsVi": [],
                    "sourceLabelsEn": [],
                    "reportCount": 0,
                    "score": 0,
                    "sampleEn": "",
                    "sampleVi": "",
                },
            )
            topic_entry["reportCount"] += 1
            topic_entry["score"] += recency_weight + signal_volume + len(findings)
            topic_entry["sourceKeys"] = _dedupe_strings([*topic_entry["sourceKeys"], *search_sources])[:4]
            topic_entry["sourceLabelsVi"] = _dedupe_strings([*topic_entry["sourceLabelsVi"], *source_labels_vi])[:3]
            topic_entry["sourceLabelsEn"] = _dedupe_strings([*topic_entry["sourceLabelsEn"], *source_labels_en])[:3]
            if findings and not topic_entry["sampleEn"]:
                first_finding = findings[0]
                topic_entry["sampleEn"] = str(first_finding.get("summaryEn") or first_finding.get("headline") or "")
                topic_entry["sampleVi"] = str(first_finding.get("summaryVi") or first_finding.get("headlineVi") or first_finding.get("headline") or "")

        for finding_index, finding in enumerate(findings[:2]):
            headline = str(finding.get("headline") or "").strip()
            if not headline:
                continue
            signal_source_key = str(finding.get("sourceKey") or "")
            signal_search_sources = _summary_search_sources(summary, fallback_key=signal_source_key)
            signal_candidates.append(
                {
                    "id": f"signal::{entry.get('jobId')}::{finding_index}",
                    "topic": headline,
                    "topicVi": str(finding.get("headlineVi") or TRANSLATION_SERVICE.translate_to_vi(headline) or headline),
                    "kind": "hot-signal",
                    "labelVi": f"Tín hiệu nóng từ {finding.get('sourceVi') or 'nguồn gần đây'}",
                    "labelEn": f"Hot signal from {finding.get('sourceEn') or 'recent sources'}",
                    "reasonEn": str(finding.get("summaryEn") or finding.get("detailEn") or ""),
                    "reasonVi": str(finding.get("summaryVi") or finding.get("detailVi") or ""),
                    "search": ",".join(signal_search_sources[:3]) or "x,hn,youtube",
                    "sourceKeys": signal_search_sources[:4],
                    "sourceLabelsVi": [str(finding.get("sourceVi") or "")],
                    "sourceLabelsEn": [str(finding.get("sourceEn") or "")],
                    "reportCount": 1,
                    "score": _safe_int(finding.get("score")) + recency_weight,
                }
            )

    topic_suggestions: list[dict[str, Any]] = []
    for suggestion in topic_aggregate.values():
        sources_vi = ", ".join(suggestion.get("sourceLabelsVi") or [])
        suggestion["reasonEn"] = _compact_whitespace(
            suggestion.get("sampleEn") or f"Repeated topic across {suggestion['reportCount']} recent reports.",
            limit=220,
        )
        suggestion["reasonVi"] = _compact_whitespace(
            (
                f"Xuất hiện trong {suggestion['reportCount']} báo cáo gần đây"
                + (f", nổi bật ở {sources_vi}" if sources_vi else "")
                + ". "
                + (suggestion.get("sampleVi") or "")
            ),
            limit=220,
        )
        suggestion.pop("sampleEn", None)
        suggestion.pop("sampleVi", None)
        topic_suggestions.append(suggestion)

    topic_suggestions.sort(key=lambda item: (-_safe_int(item.get("score")), item.get("topic", "")))
    signal_candidates.sort(key=lambda item: (-_safe_int(item.get("score")), item.get("topic", "")))

    combined: list[dict[str, Any]] = []
    seen_topics: set[str] = set()
    primary_topic_limit = min(max(4, limit // 2), len(topic_suggestions))

    for suggestion in topic_suggestions[:primary_topic_limit]:
        key = str(suggestion.get("topic") or "").strip().lower()
        if not key or key in seen_topics:
            continue
        combined.append(suggestion)
        seen_topics.add(key)

    for suggestion in signal_candidates:
        if len(combined) >= limit:
            break
        key = str(suggestion.get("topic") or "").strip().lower()
        if not key or key in seen_topics:
            continue
        combined.append(suggestion)
        seen_topics.add(key)

    for suggestion in topic_suggestions[primary_topic_limit:]:
        if len(combined) >= limit:
            break
        key = str(suggestion.get("topic") or "").strip().lower()
        if not key or key in seen_topics:
            continue
        combined.append(suggestion)
        seen_topics.add(key)

    if len(combined) < limit:
        for suggestion in _default_topic_suggestions(limit=limit):
            if len(combined) >= limit:
                break
            key = str(suggestion.get("topic") or "").strip().lower()
            if not key or key in seen_topics:
                continue
            combined.append(suggestion)
            seen_topics.add(key)

    return combined[:limit]


def _engagement_text(item: dict[str, Any]) -> tuple[str, str]:
    engagement = item.get("engagement") or {}
    metric_specs = [
        ("score", "points", "điểm"),
        ("num_comments", "comments", "bình luận"),
        ("likes", "likes", "lượt thích"),
        ("reposts", "reposts", "repost"),
        ("replies", "replies", "phản hồi"),
        ("quotes", "quotes", "trích dẫn"),
        ("views", "views", "lượt xem"),
        ("shares", "shares", "lượt chia sẻ"),
        ("volume", "volume", "khối lượng"),
        ("liquidity", "liquidity", "thanh khoản"),
    ]

    parts_en: list[str] = []
    parts_vi: list[str] = []
    for key, label_en, label_vi in metric_specs:
        value = engagement.get(key)
        if value in (None, "", 0):
            continue
        formatted = _format_metric_value(value)
        parts_en.append(f"{formatted} {label_en}")
        parts_vi.append(f"{formatted} {label_vi}")

    if not parts_en and item.get("score"):
        score = _score_for_item(item)
        if score:
            parts_en.append(f"rank score {score}")
            parts_vi.append(f"điểm xếp hạng {score}")

    return ", ".join(parts_en), ", ".join(parts_vi)


def _source_excerpt(source_key: str, item: dict[str, Any]) -> str:
    candidates: list[Any] = []
    if source_key in {"web", "github", "xiaohongshu"}:
        candidates.extend([item.get("snippet"), item.get("why_relevant")])
    elif source_key == "youtube":
        candidates.extend([item.get("transcript_snippet"), *(item.get("transcript_highlights") or []), item.get("why_relevant")])
    elif source_key in {"tiktok", "instagram"}:
        candidates.extend([item.get("caption_snippet"), item.get("text"), item.get("why_relevant")])
    elif source_key in {"reddit", "hackernews"}:
        top_comments = item.get("top_comments") or []
        if top_comments:
            candidates.append((top_comments[0] or {}).get("excerpt"))
        candidates.extend(item.get("comment_insights") or [])
        candidates.append(item.get("why_relevant"))
    elif source_key == "polymarket":
        candidates.extend([item.get("question"), item.get("price_movement"), item.get("why_relevant")])
    else:
        candidates.extend([item.get("why_relevant"), item.get("text"), item.get("title")])

    headline = _headline_for_item(source_key, item).lower()
    seen: set[str] = set()
    for candidate in candidates:
        excerpt = _compact_whitespace(candidate, limit=320)
        if not excerpt:
            continue
        lowered = excerpt.lower()
        if lowered == headline or lowered in seen:
            continue
        seen.add(lowered)
        return excerpt
    return ""


def _source_evidence(source_key: str, item: dict[str, Any], excerpt: str) -> list[str]:
    evidence: list[str] = []
    why = _compact_whitespace(item.get("why_relevant"), limit=240)
    if why:
        evidence.append(why)
    if excerpt and excerpt not in evidence:
        evidence.append(excerpt)

    for insight in item.get("comment_insights") or []:
        compact = _compact_whitespace(insight, limit=200)
        if compact and compact not in evidence:
            evidence.append(compact)

    top_comments = item.get("top_comments") or []
    if top_comments:
        top_comment = _compact_whitespace((top_comments[0] or {}).get("excerpt"), limit=200)
        if top_comment and top_comment not in evidence:
            evidence.append(top_comment)

    if source_key == "polymarket":
        outcome_prices = item.get("outcome_prices") or []
        if outcome_prices:
            outcomes = ", ".join(f"{name}: {_format_metric_value(price)}" for name, price in outcome_prices[:3])
            if outcomes:
                evidence.append(f"Market prices: {outcomes}")

    cross_refs = item.get("cross_refs") or []
    if cross_refs:
        evidence.append(f"Cross-source references: {', '.join(cross_refs[:4])}")

    return evidence[:EVIDENCE_LIMIT]


def _build_finding(
    source_key: str,
    source_en: str,
    source_vi: str,
    item: dict[str, Any],
    translate_text: Callable[[str], str],
) -> dict[str, Any]:
    headline = _headline_for_item(source_key, item)
    excerpt = _source_excerpt(source_key, item)
    why = _compact_whitespace(item.get("why_relevant"), limit=260)
    engagement_en, engagement_vi = _engagement_text(item)
    score = _score_for_item(item)
    date = item.get("date") or "recent"
    evidence = _source_evidence(source_key, item, excerpt)
    original_text = excerpt or headline
    cross_refs = item.get("cross_refs") or []
    headline_vi = translate_text(headline) or headline
    excerpt_vi = translate_text(excerpt) if excerpt else ""
    why_vi = translate_text(why) if why else ""
    summary_en = _compact_whitespace(excerpt or why or f"{source_en} signal focused on {headline}", limit=220)
    summary_vi = translate_text(summary_en)
    if not summary_vi:
        summary_vi = excerpt_vi or why_vi or _compact_whitespace(
            f"Bản đọc nhanh: {headline_vi}. Tín hiệu {source_vi} được xếp hạng {score} vào {date}.",
            limit=220,
        )

    detail_en_parts = []
    if why:
        detail_en_parts.append(why)
    if excerpt and excerpt != why:
        detail_en_parts.append(f"Key detail: {excerpt}")
    if engagement_en:
        detail_en_parts.append(f"Metrics: {engagement_en}.")
    if cross_refs:
        detail_en_parts.append(f"Also echoed in {', '.join(cross_refs[:4])}.")
    detail_en = " ".join(detail_en_parts) or f"High-interest {source_en} signal captured on {date} with score {score}."

    detail_vi_parts = [f"Bản dịch nhanh tiêu đề: \"{headline_vi}\"."]
    detail_vi_parts.append(f"Đọc lướt: {summary_vi}")
    detail_vi_parts.append(f"Ghi nhận vào {date} với điểm xếp hạng {score}.")
    if engagement_vi:
        detail_vi_parts.append(f"Sức nặng tín hiệu: {engagement_vi}.")
    if excerpt_vi and excerpt_vi != summary_vi:
        detail_vi_parts.append(f"Chi tiết nên đọc thêm: {excerpt_vi}")
    elif excerpt:
        detail_vi_parts.append(f"Chi tiết nên đọc thêm: {excerpt}")
    if why_vi and why_vi != summary_vi:
        detail_vi_parts.append(f"Lý do hệ thống ưu tiên mục này: {why_vi}")
    elif why:
        detail_vi_parts.append(f"Lý do hệ thống ưu tiên mục này: {why}")
    if cross_refs:
        detail_vi_parts.append(f"Câu chuyện này còn được nhắc lại ở các nguồn khác: {', '.join(cross_refs[:4])}.")
    detail_vi = " ".join(detail_vi_parts)

    return {
        "sourceKey": source_key,
        "sourceEn": source_en,
        "sourceVi": source_vi,
        "headline": headline,
        "headlineVi": headline_vi,
        "originalText": original_text,
        "summaryEn": summary_en,
        "summaryVi": summary_vi,
        "excerpt": excerpt,
        "excerptVi": excerpt_vi,
        "whyRelevant": why,
        "whyRelevantVi": why_vi,
        "detailEn": detail_en,
        "detailVi": detail_vi,
        "date": date,
        "score": score,
        "engagementEn": engagement_en,
        "engagementVi": engagement_vi,
        "evidence": evidence,
        "url": item.get("url") or item.get("hn_url") or "",
        "crossRefs": cross_refs[:4],
    }


def _summary_needs_refresh(summary: Any) -> bool:
    if not isinstance(summary, dict):
        return True
    findings = summary.get("findings")
    if not isinstance(findings, list) or not findings:
        return True
    first_finding = findings[0] if isinstance(findings[0], dict) else {}
    if not first_finding.get("headlineVi") or not first_finding.get("summaryVi"):
        return True
    highlights = summary.get("highlights")
    if not isinstance(highlights, list) or not highlights:
        return True
    first_highlight = highlights[0] if isinstance(highlights[0], dict) else {}
    return not first_highlight.get("headlineVi")


def _job_output_dir(job_id: str) -> Path:
    output_dir = WEBUI_JOBS_DIR / job_id
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir


class HistoryStore:
    def __init__(self, root_dir: Path):
        self.root_dir = root_dir
        self.jobs_dir = root_dir / "jobs"
        self.index_path = root_dir / "history.json"
        self._lock = threading.Lock()
        self.root_dir.mkdir(parents=True, exist_ok=True)
        self.jobs_dir.mkdir(parents=True, exist_ok=True)

    def job_output_dir(self, job_id: str) -> Path:
        output_dir = self.jobs_dir / job_id
        output_dir.mkdir(parents=True, exist_ok=True)
        return output_dir

    def upsert_job(self, job: "Job") -> dict[str, Any]:
        entry = self._entry_from_job(job)
        with self._lock:
            entries = self._read_index_locked()
            entries = [item for item in entries if item.get("jobId") != job.job_id]
            entries.insert(0, entry)
            entries.sort(key=lambda item: item.get("createdAt", 0), reverse=True)
            self._write_index_locked(entries)
        self._write_output_log(job)
        return entry

    def list_entries(
        self,
        page: int = 1,
        page_size: int = DEFAULT_HISTORY_PAGE_SIZE,
        status: str = "",
        action: str = "",
        query: str = "",
    ) -> dict[str, Any]:
        entries = self._load_entries()

        filtered = self._filter_entries(entries, status=status, action=action, query=query)
        total_items = len(filtered)
        total_pages = max(1, math.ceil(total_items / page_size)) if page_size else 1
        page = max(1, min(page, total_pages))
        start = (page - 1) * page_size
        end = start + page_size
        items = filtered[start:end]
        return {
            "items": items,
            "pagination": {
                "page": page,
                "pageSize": page_size,
                "totalItems": total_items,
                "totalPages": total_pages,
                "hasPrev": page > 1,
                "hasNext": page < total_pages,
            },
            "stats": self._build_stats(entries),
        }

    def recent_entries(self, limit: int = RECENT_JOB_LIMIT, exclude_ids: Optional[set[str]] = None) -> list[dict[str, Any]]:
        exclude_ids = exclude_ids or set()
        entries = self._load_entries()
        recent = [entry for entry in entries if entry.get("jobId") not in exclude_ids]
        return recent[:limit]

    def get_entry(self, job_id: str) -> Optional[dict[str, Any]]:
        entries = self._load_entries()
        for entry in entries:
            if entry.get("jobId") == job_id:
                return dict(entry)
        return None

    def read_job_output(self, job_id: str) -> str:
        entry = self.get_entry(job_id)
        if not entry:
            return ""
        output_path = Path(entry.get("outputLogPath") or "")
        if not output_path.is_file():
            return ""
        try:
            return output_path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def read_report(self, job_id: str) -> Optional[dict[str, Any]]:
        entry = self.get_entry(job_id)
        if not entry:
            return None
        return _load_job_report(entry.get("outputDir"))

    def topic_suggestions(self, limit: int = TOPIC_SUGGESTION_LIMIT) -> list[dict[str, Any]]:
        entries = self._load_entries()
        return _build_topic_suggestions(entries, limit=limit)

    def _read_index_locked(self) -> list[dict[str, Any]]:
        if not self.index_path.is_file():
            return []
        try:
            payload = json.loads(self.index_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        return payload if isinstance(payload, list) else []

    def _write_index_locked(self, entries: list[dict[str, Any]]) -> None:
        temp_path = self.index_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(entries, indent=2, ensure_ascii=False), encoding="utf-8")
        temp_path.replace(self.index_path)

    def _write_output_log(self, job: "Job") -> None:
        if not job.output_dir:
            return
        output_path = Path(job.output_dir) / "output.log"
        try:
            output_path.write_text(job.output, encoding="utf-8")
        except OSError:
            return

    def _entry_from_job(self, job: "Job") -> dict[str, Any]:
        output_dir = str(job.output_dir or "")
        report_path = Path(output_dir) / "report.md" if output_dir else None
        context_path = Path(output_dir) / "last30days.context.md" if output_dir else None
        output_log_path = Path(output_dir) / "output.log" if output_dir else None
        summary = job.summary or _load_job_summary(output_dir)
        entry = job.to_dict(include_output=False)
        entry.update(
            {
                "outputDir": output_dir,
                "reportPath": str(report_path) if report_path else "",
                "contextPath": str(context_path) if context_path else "",
                "outputLogPath": str(output_log_path) if output_log_path else "",
                "reportAvailable": bool(report_path and report_path.is_file()),
                "contextAvailable": bool(context_path and context_path.is_file()),
                "outputAvailable": bool(output_log_path and output_log_path.is_file()),
                "summary": summary,
                "outputPreview": _compact_whitespace(job.output, limit=360),
            }
        )
        return entry

    def _load_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            raw_entries = [dict(item) for item in self._read_index_locked()]
        hydrated_entries, changed = self._hydrate_entries(raw_entries)
        if changed:
            with self._lock:
                self._write_index_locked(hydrated_entries)
        return hydrated_entries

    def _hydrate_entries(self, entries: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
        changed = False
        hydrated: list[dict[str, Any]] = []
        for entry in entries:
            refreshed_entry, entry_changed = self._hydrate_entry(dict(entry))
            hydrated.append(refreshed_entry)
            changed = changed or entry_changed
        return hydrated, changed

    def _hydrate_entry(self, entry: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        changed = False
        output_dir = str(entry.get("outputDir") or "")
        if output_dir and _summary_needs_refresh(entry.get("summary")):
            refreshed_summary = _load_job_summary(output_dir)
            if refreshed_summary:
                entry["summary"] = refreshed_summary
                changed = True

        if output_dir:
            report_path = Path(output_dir) / "report.md"
            context_path = Path(output_dir) / "last30days.context.md"
            output_log_path = Path(output_dir) / "output.log"
            report_available = report_path.is_file()
            context_available = context_path.is_file()
            output_available = output_log_path.is_file()

            if entry.get("reportAvailable") != report_available:
                entry["reportAvailable"] = report_available
                changed = True
            if entry.get("contextAvailable") != context_available:
                entry["contextAvailable"] = context_available
                changed = True
            if entry.get("outputAvailable") != output_available:
                entry["outputAvailable"] = output_available
                changed = True

            if (not entry.get("outputPreview")) and output_available:
                try:
                    entry["outputPreview"] = _compact_whitespace(output_log_path.read_text(encoding="utf-8"), limit=360)
                    changed = True
                except OSError:
                    pass
        return entry, changed

    def _filter_entries(
        self,
        entries: list[dict[str, Any]],
        status: str = "",
        action: str = "",
        query: str = "",
    ) -> list[dict[str, Any]]:
        status = status.strip().lower()
        action = action.strip().lower()
        query = query.strip().lower()
        filtered = entries
        if status:
            filtered = [entry for entry in filtered if str(entry.get("status") or "").lower() == status]
        if action:
            filtered = [entry for entry in filtered if str(entry.get("action") or "").lower() == action]
        if query:
            filtered = [
                entry
                for entry in filtered
                if query in str(entry.get("title") or "").lower()
                or query in json.dumps(entry.get("summary") or {}, ensure_ascii=False).lower()
            ]
        return filtered

    def _build_stats(self, entries: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "total": len(entries),
            "completed": sum(1 for entry in entries if entry.get("status") == "succeeded"),
            "failed": sum(1 for entry in entries if entry.get("status") == "failed"),
            "running": sum(1 for entry in entries if entry.get("status") in {"queued", "running", "cancelling"}),
            "research": sum(1 for entry in entries if entry.get("action") == "research"),
        }


def _build_bilingual_summary(
    report_data: dict[str, Any],
    translate_text: Optional[Callable[[str], str]] = None,
) -> Optional[dict[str, Any]]:
    topic = str(report_data.get("topic") or "").strip()
    if not topic:
        return None
    translate_text = translate_text or TRANSLATION_SERVICE.translate_to_vi

    counts: list[dict[str, Any]] = []
    candidates: list[dict[str, Any]] = []
    for source_key, source_en, source_vi in SOURCE_SPECS:
        items = _report_items_for_source(report_data, source_key)
        if not items:
            continue

        counts.append(
            {
                "key": source_key,
                "sourceEn": source_en,
                "sourceVi": source_vi,
                "count": len(items),
            }
        )

        for index, item in enumerate(items[:3]):
            if not isinstance(item, dict):
                continue
            headline = _headline_for_item(source_key, item)
            if not headline:
                continue
            candidates.append(
                {
                    "sourceKey": source_key,
                    "sourceEn": source_en,
                    "sourceVi": source_vi,
                    "headline": headline,
                    "whyRelevant": _compact_whitespace(item.get("why_relevant"), limit=260),
                    "url": item.get("url") or "",
                    "date": item.get("date") or "recent",
                    "score": _score_for_item(item),
                    "order": index,
                    "item": item,
                }
            )

    total_items = sum(entry["count"] for entry in counts)
    if total_items == 0:
        return {
            "topic": topic,
            "mode": str(report_data.get("mode") or "research"),
            "generatedAt": str(report_data.get("generated_at") or ""),
            "rangeFrom": "recent",
            "rangeTo": "now",
            "overviewEn": f"No ranked signals were captured yet for {topic}.",
            "overviewVi": f"Chưa ghi nhận tín hiệu xếp hạng nào cho chủ đề {topic}.",
            "counts": [],
            "highlights": [],
            "findings": [],
        }

    counts.sort(key=lambda item: item["count"], reverse=True)
    top_sources_en = ", ".join(f"{item['sourceEn']} ({item['count']})" for item in counts[:3])
    top_sources_vi = ", ".join(f"{item['sourceVi']} ({item['count']})" for item in counts[:3])
    range_from, range_to = _range_bounds(report_data)
    mode = str(report_data.get("mode") or "research")
    generated_at = str(report_data.get("generated_at") or "")

    overview_en = (
        f"Coverage for {topic} captured {total_items} ranked signals from {range_from} to {range_to}. "
        f"The strongest activity came from {top_sources_en}."
    )
    overview_vi = (
        f"Trong giai đoạn {range_from} đến {range_to}, hệ thống ghi nhận {total_items} tín hiệu xếp hạng cho chủ đề {topic}. "
        f"Nguồn nổi bật nhất là {top_sources_vi}."
    )

    candidates.sort(key=lambda item: (-item["score"], item["order"], item["sourceEn"]))
    findings = [
        _build_finding(
            candidate["sourceKey"],
            candidate["sourceEn"],
            candidate["sourceVi"],
            candidate["item"],
            translate_text=translate_text,
        )
        for candidate in candidates[:FINDING_LIMIT]
    ]

    if candidates:
        leading_en = "; ".join(item["headline"] for item in candidates[:2])
        leading_vi = "; ".join(f'"{item["headlineVi"]}"' for item in findings[:2])
        overview_en += f" Leading stories include {leading_en}."
        overview_vi += f" Nhóm tín hiệu mạnh nhất gồm {leading_vi}."

    highlights: list[dict[str, Any]] = []
    for item in findings[:SUMMARY_HIGHLIGHT_LIMIT]:
        highlights.append(
            {
                "sourceEn": item["sourceEn"],
                "sourceVi": item["sourceVi"],
                "headline": item["headline"],
                "headlineVi": item["headlineVi"],
                "noteEn": item["summaryEn"],
                "noteVi": item["summaryVi"],
                "summaryEn": item["summaryEn"],
                "summaryVi": item["summaryVi"],
                "date": item["date"],
                "score": item["score"],
                "url": item["url"],
            }
        )

    return {
        "topic": topic,
        "mode": mode,
        "generatedAt": generated_at,
        "rangeFrom": range_from,
        "rangeTo": range_to,
        "overviewEn": overview_en,
        "overviewVi": overview_vi,
        "counts": counts,
        "highlights": highlights,
        "findings": findings,
    }


def _load_job_summary(output_dir: Optional[str]) -> Optional[dict[str, Any]]:
    if not output_dir:
        return None
    report_path = Path(output_dir) / "report.json"
    if not report_path.is_file():
        return None
    try:
        report_data = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None

    summary = _build_bilingual_summary(report_data)
    if not summary:
        return None
    summary["reportPath"] = str(report_path)
    return summary


def _load_job_report(output_dir: Optional[str]) -> Optional[dict[str, Any]]:
    if not output_dir:
        return None

    output_path = Path(output_dir)
    report_path = output_path / "report.md"
    context_path = output_path / "last30days.context.md"

    payload: dict[str, Any] = {
        "reportPath": str(report_path),
        "contextPath": str(context_path),
        "reportMarkdown": "",
        "contextMarkdown": "",
    }

    try:
        if report_path.is_file():
            payload["reportMarkdown"] = report_path.read_text(encoding="utf-8")
        if context_path.is_file():
            payload["contextMarkdown"] = context_path.read_text(encoding="utf-8")
    except OSError:
        return None

    if not payload["reportMarkdown"] and not payload["contextMarkdown"]:
        return None
    return payload


@dataclass
class Job:
    job_id: str
    title: str
    description: str
    command: list[str]
    action: str = ""
    output_dir: Optional[str] = None
    summary: Optional[dict[str, Any]] = None
    created_at: float = field(default_factory=time.time)
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    status: str = "queued"
    returncode: Optional[int] = None
    output: str = ""
    process: Optional[subprocess.Popen[str]] = field(default=None, repr=False)

    def append_output(self, chunk: str) -> None:
        cleaned = _clean_output(chunk)
        if not cleaned:
            return
        self.output += cleaned
        if len(self.output) > MAX_OUTPUT_CHARS:
            self.output = self.output[-MAX_OUTPUT_CHARS:]

    def elapsed_seconds(self) -> float:
        if self.started_at is None:
            return 0.0
        end_time = self.finished_at or time.time()
        return max(0.0, end_time - self.started_at)

    def to_dict(self, include_output: bool = False) -> dict[str, Any]:
        payload = {
            "jobId": self.job_id,
            "title": self.title,
            "description": self.description,
            "command": self.command,
            "action": self.action,
            "createdAt": self.created_at,
            "startedAt": self.started_at,
            "finishedAt": self.finished_at,
            "status": self.status,
            "returnCode": self.returncode,
            "elapsedSeconds": round(self.elapsed_seconds(), 2),
            "summary": self.summary,
        }
        if include_output:
            payload["output"] = self.output
        return payload


def _python_executable() -> str:
    candidates = [
        REPO_ROOT / "venv312" / "Scripts" / "python.exe",
        REPO_ROOT / "venv312" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return "python"


def _bash_executable() -> str:
    candidates = [
        Path(r"C:\Program Files\Git\bin\bash.exe"),
        Path(r"C:\Program Files\Git\usr\bin\bash.exe"),
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return "bash"


def _candidate_openssl_dirs() -> list[str]:
    candidates = [
        r"C:\Program Files\OpenSSL-Win64\bin",
        r"C:\Program Files\Git\usr\bin",
    ]
    return [candidate for candidate in candidates if Path(candidate).is_dir()]


class CommandFactory:
    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.python_exe = _python_executable()
        self.bash_exe = _bash_executable()

    def build(self, action: str, payload: dict[str, Any]) -> CommandSpec:
        action = action.strip().lower()
        if action == "diagnose":
            return CommandSpec(
                title="Diagnose Sources",
                description="Check configured sources and local dependencies.",
                command=[self.python_exe, str(SCRIPTS_DIR / "last30days.py"), "--diagnose"],
            )

        if action == "smoke":
            return CommandSpec(
                title="Smoke Test",
                description="Run a quick multi-source smoke test for Claude Code.",
                command=[
                    self.python_exe,
                    str(SCRIPTS_DIR / "last30days.py"),
                    "Claude Code",
                    "--quick",
                    "--search=x,hn,youtube",
                    "--emit=compact",
                ],
            )

        if action == "test":
            args = payload.get("args") or ["-q"]
            return CommandSpec(
                title="Stable Tests",
                description="Run pytest through the stable Windows-friendly wrapper.",
                command=[self.python_exe, str(SCRIPTS_DIR / "run_pytest_stable.py"), *args],
            )

        if action == "sync":
            return CommandSpec(
                title="Sync Skill",
                description="Deploy the skill files to local Claude, Agents, and Codex folders.",
                command=[self.bash_exe, str(SCRIPTS_DIR / "sync.sh")],
            )

        if action == "research":
            topic = (payload.get("topic") or "").strip()
            if not topic:
                raise ValueError("Topic is required")

            quick = bool(payload.get("quick", True))
            emit = (payload.get("emit") or "compact").strip() or "compact"
            search = (payload.get("search") or "").strip()
            days = str(payload.get("days") or "").strip()

            command = [self.python_exe, str(SCRIPTS_DIR / "last30days.py"), topic]
            if quick:
                command.append("--quick")
            if search:
                command.extend(["--search", search])
            if emit:
                command.extend(["--emit", emit])
            if days:
                command.extend(["--days", days])

            return CommandSpec(
                title=f"Research: {topic}",
                description="Run /last30days with the selected options.",
                command=command,
            )

        raise ValueError(f"Unsupported action: {action}")


class JobManager:
    def __init__(self, repo_root: Path, command_factory: CommandFactory, history_store: HistoryStore):
        self.repo_root = repo_root
        self.command_factory = command_factory
        self.history_store = history_store
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()

    def _build_env(self, job: Job) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if job.output_dir:
            env["LAST30DAYS_OUTPUT_DIR"] = job.output_dir
        extra_dirs = _candidate_openssl_dirs()
        if extra_dirs:
            env["PATH"] = os.pathsep.join([*extra_dirs, env.get("PATH", "")])
        return env

    def create_job(self, action: str, payload: dict[str, Any]) -> Job:
        command_spec = self.command_factory.build(action, payload)
        job_id = str(uuid.uuid4())
        job = Job(
            job_id=job_id,
            title=command_spec.title,
            description=command_spec.description,
            command=command_spec.command,
            action=action,
            output_dir=str(self.history_store.job_output_dir(job_id)),
        )

        with self._lock:
            self._jobs[job.job_id] = job
            self._prune_jobs_locked()

        self.history_store.upsert_job(job)

        worker = threading.Thread(target=self._run_job, args=(job.job_id,), daemon=True)
        worker.start()
        return job

    def list_jobs(self) -> list[dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda item: item.created_at, reverse=True)
            return [job.to_dict(include_output=False) for job in jobs]

    def get_job(self, job_id: str) -> Optional[Job]:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel_job(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or not job.process or job.status != "running":
                return False
            job.status = "cancelling"
            process = job.process

        try:
            process.terminate()
            return True
        except OSError:
            return False

    def _prune_jobs_locked(self) -> None:
        completed = [job for job in self._jobs.values() if job.status in {"succeeded", "failed", "cancelled"}]
        if len(self._jobs) <= MAX_JOBS or not completed:
            return
        completed.sort(key=lambda item: item.created_at)
        while len(self._jobs) > MAX_JOBS and completed:
            oldest = completed.pop(0)
            self._jobs.pop(oldest.job_id, None)

    def _run_job(self, job_id: str) -> None:
        with self._lock:
            job = self._jobs[job_id]
            job.status = "running"
            job.started_at = time.time()
        self.history_store.upsert_job(job)

        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

        process = subprocess.Popen(
            job.command,
            cwd=str(self.repo_root),
            env=self._build_env(job),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )

        with self._lock:
            job.process = process

        try:
            if process.stdout is not None:
                for chunk in process.stdout:
                    with self._lock:
                        job.append_output(chunk)
            returncode = process.wait()
        except Exception as exc:
            with self._lock:
                job.append_output(f"\n[webui] Job runner failed: {exc}\n")
                job.status = "failed"
                job.returncode = 1
                job.finished_at = time.time()
                job.process = None
            self.history_store.upsert_job(job)
            return

        summary = _load_job_summary(job.output_dir)
        with self._lock:
            job.returncode = returncode
            job.finished_at = time.time()
            job.summary = summary
            if job.status == "cancelling":
                job.status = "cancelled"
            else:
                job.status = "succeeded" if returncode == 0 else "failed"
            job.process = None
        self.history_store.upsert_job(job)


def _job_payload(job: Job, include_output: bool = False) -> dict[str, Any]:
    return job.to_dict(include_output=include_output)


def _history_payload(entry: dict[str, Any], history_store: HistoryStore, include_output: bool = False) -> dict[str, Any]:
    payload = dict(entry)
    if include_output:
        payload["output"] = history_store.read_job_output(str(entry.get("jobId") or ""))
    return payload


def _merge_recent_jobs(manager: JobManager, history_store: HistoryStore, limit: int = RECENT_JOB_LIMIT) -> list[dict[str, Any]]:
    live_jobs = manager.list_jobs()
    live_ids = {str(job.get("jobId")) for job in live_jobs}
    history_jobs = history_store.recent_entries(limit=limit * 2, exclude_ids=live_ids)
    merged = [*live_jobs, *history_jobs]
    merged.sort(key=lambda item: item.get("createdAt", 0), reverse=True)
    return merged[:limit]


def create_app(job_manager: Optional[JobManager] = None, history_store: Optional[HistoryStore] = None) -> Flask:
    app = Flask(
        __name__,
        template_folder=str(REPO_ROOT / "webui" / "templates"),
        static_folder=str(REPO_ROOT / "webui" / "static"),
    )
    history_store = history_store or HistoryStore(WEBUI_DATA_DIR)
    manager = job_manager or JobManager(REPO_ROOT, CommandFactory(REPO_ROOT), history_store)
    app.extensions["job_manager"] = manager
    app.extensions["history_store"] = history_store

    @app.get("/")
    def index() -> str:
        return render_template(
            "index.html",
            port=app.config.get("LAST30DAYS_PORT", DEFAULT_PORT),
        )

    @app.get("/history")
    def history_page() -> str:
        return render_template(
            "history.html",
            port=app.config.get("LAST30DAYS_PORT", DEFAULT_PORT),
            page_size=DEFAULT_HISTORY_PAGE_SIZE,
        )

    @app.get("/api/jobs")
    def api_jobs() -> Any:
        return jsonify({"jobs": _merge_recent_jobs(manager, history_store)})

    @app.get("/api/topic-suggestions")
    def api_topic_suggestions() -> Any:
        limit = min(20, max(4, request.args.get("limit", default=TOPIC_SUGGESTION_LIMIT, type=int) or TOPIC_SUGGESTION_LIMIT))
        return jsonify({"suggestions": history_store.topic_suggestions(limit=limit)})

    @app.get("/api/history")
    def api_history() -> Any:
        page = max(1, request.args.get("page", default=1, type=int) or 1)
        page_size = min(50, max(1, request.args.get("pageSize", default=DEFAULT_HISTORY_PAGE_SIZE, type=int) or DEFAULT_HISTORY_PAGE_SIZE))
        status = str(request.args.get("status") or "")
        action = str(request.args.get("action") or "")
        query = str(request.args.get("query") or "")
        return jsonify(history_store.list_entries(page=page, page_size=page_size, status=status, action=action, query=query))

    @app.get("/api/jobs/<job_id>")
    def api_job_detail(job_id: str) -> Any:
        job = manager.get_job(job_id)
        if job:
            return jsonify(_job_payload(job, include_output=True))

        entry = history_store.get_entry(job_id)
        if not entry:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(_history_payload(entry, history_store, include_output=True))

    @app.get("/api/jobs/<job_id>/report")
    def api_job_report(job_id: str) -> Any:
        job = manager.get_job(job_id)
        if job:
            report_payload = _load_job_report(job.output_dir)
        else:
            report_payload = history_store.read_report(job_id)
        if not report_payload:
            return jsonify({"error": "Report is not available yet"}), 404
        return jsonify(report_payload)

    @app.post("/api/jobs")
    def api_create_job() -> Any:
        payload = request.get_json(silent=True) or {}
        action = str(payload.get("action") or "").strip()
        if not action:
            return jsonify({"error": "Action is required"}), 400
        try:
            job = manager.create_job(action, payload)
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        return jsonify(job.to_dict(include_output=True)), 201

    @app.post("/api/jobs/<job_id>/cancel")
    def api_cancel_job(job_id: str) -> Any:
        if manager.cancel_job(job_id):
            job = manager.get_job(job_id)
            if job:
                history_store.upsert_job(job)
            return jsonify({"ok": True})
        return jsonify({"error": "Job is not running"}), 400

    return app