from __future__ import annotations

import json
from pathlib import Path

import webui.app as webapp


def _sample_report_data(topic: str) -> dict[str, object]:
    return {
        "topic": topic,
        "range_from": "2026-03-01",
        "range_to": "2026-03-31",
        "x": [
            {
                "text": f"{topic} usage is accelerating in engineering teams",
                "url": "https://x.com/example",
                "score": 8,
                "why_relevant": "Multiple engineers are discussing adoption and daily workflow impact.",
                "date": "2026-03-28",
            }
        ],
        "youtube": [
            {
                "title": f"{topic} deep dive",
                "url": "https://youtube.com/example",
                "score": 6,
                "date": "2026-03-22",
            }
        ],
    }


def _make_job(job_id: str, title: str, action: str, output_dir: str = "fake-output-dir") -> webapp.Job:
    job = webapp.Job(
        job_id=job_id,
        title=title,
        description="Check configured sources and local dependencies.",
        command=["python", "scripts/last30days.py", "--diagnose"],
        action=action,
        summary={
            "overviewEn": "Coverage for Claude Code captured 3 ranked signals.",
            "overviewVi": "Hệ thống ghi nhận 3 tín hiệu cho Claude Code.",
            "counts": [{"sourceEn": "X", "sourceVi": "X", "count": 2}],
            "highlights": [],
        },
        output_dir=output_dir,
    )
    job.output = "diagnose ready"
    job.status = "succeeded"
    job.returncode = 0
    job.started_at = 1.0
    job.finished_at = 2.5
    return job


def _persist_history_job(
    history_store: webapp.HistoryStore,
    job_id: str,
    title: str,
    topic: str,
    action: str,
    status: str,
    created_at: float,
) -> webapp.Job:
    output_dir = history_store.job_output_dir(job_id)
    report_data = _sample_report_data(topic)
    (output_dir / "report.json").write_text(json.dumps(report_data), encoding="utf-8")
    (output_dir / "report.md").write_text(f"## Report\n\nSummary for {topic}", encoding="utf-8")
    (output_dir / "last30days.context.md").write_text(f"Context for {topic}", encoding="utf-8")

    job = webapp.Job(
        job_id=job_id,
        title=title,
        description=f"Research workflow for {topic}",
        command=["python", "scripts/last30days.py", topic],
        action=action,
        output_dir=str(output_dir),
        summary=webapp._build_bilingual_summary(report_data),
        created_at=created_at,
    )
    job.output = f"{topic} completed successfully"
    job.started_at = created_at + 1
    job.finished_at = created_at + 4
    job.status = status
    job.returncode = 0 if status == "succeeded" else 1
    history_store.upsert_job(job)
    return job


class FakeJobManager:
    def __init__(self, job: webapp.Job):
        self.job = job

    def list_jobs(self):
        return [self.job.to_dict(include_output=False)]

    def get_job(self, job_id):
        if job_id == self.job.job_id:
            return self.job
        return None

    def create_job(self, action, payload):
        self.job.title = f"Action: {action}"
        return self.job

    def cancel_job(self, job_id):
        return job_id == self.job.job_id


class EmptyJobManager:
    def list_jobs(self):
        return []

    def get_job(self, job_id):
        return None

    def create_job(self, action, payload):
        raise AssertionError("create_job should not be called in this test")

    def cancel_job(self, job_id):
        return False


class FakeTranslator:
    def translate_to_vi(self, text):
        return f"VI::{text}"


def test_research_command_requires_topic():
    factory = webapp.CommandFactory(webapp.REPO_ROOT)
    try:
        factory.build("research", {"topic": "   "})
    except ValueError as exc:
        assert str(exc) == "Topic is required"
    else:
        raise AssertionError("Expected ValueError for missing topic")


def test_job_output_strips_ansi_sequences():
    job = webapp.Job(
        job_id="job-ansi",
        title="ANSI",
        description="test",
        command=["python"],
    )

    job.append_output("\x1b[96mHello\x1b[0m\n")

    assert job.output == "Hello\n"


def test_build_bilingual_summary_returns_overview():
    summary = webapp._build_bilingual_summary(
        _sample_report_data("Claude Code"),
        translate_text=lambda text: f"VI::{text}",
    )

    assert summary is not None
    assert "Claude Code" in summary["overviewEn"]
    assert "Claude Code" in summary["overviewVi"]
    assert len(summary["highlights"]) == 2
    assert summary["findings"][0]["headlineVi"].startswith("VI::")
    assert summary["findings"][0]["summaryVi"].startswith("VI::")
    assert summary["highlights"][0]["headlineVi"].startswith("VI::")


def test_build_bilingual_summary_splits_xiaohongshu_from_web():
    summary = webapp._build_bilingual_summary(
        {
            "topic": "Travel gadgets",
            "range_from": "2026-03-01",
            "range_to": "2026-03-31",
            "web": [
                {
                    "title": "XHS trend note about travel gadgets",
                    "url": "https://www.xiaohongshu.com/explore/abc123",
                    "source_domain": "xiaohongshu.com",
                    "snippet": "Portable gadgets are spiking among travelers this month.",
                    "why_relevant": "High engagement note on Xiaohongshu.",
                    "score": 9,
                    "date": "2026-03-29",
                },
                {
                    "title": "Official blog roundup",
                    "url": "https://example.com/blog/travel-gadgets",
                    "source_domain": "example.com",
                    "snippet": "Editors highlighted the best carry-on tech for spring travel.",
                    "why_relevant": "Web coverage from an editorial roundup.",
                    "score": 5,
                    "date": "2026-03-27",
                },
            ],
        },
        translate_text=lambda text: f"VI::{text}",
    )

    assert summary is not None
    counts = {item["key"]: item["count"] for item in summary["counts"]}
    assert counts["xiaohongshu"] == 1
    assert counts["web"] == 1
    assert any(item["sourceKey"] == "xiaohongshu" for item in summary["findings"])


def test_build_bilingual_summary_splits_github_from_web():
    summary = webapp._build_bilingual_summary(
        {
            "topic": "Agent tooling",
            "range_from": "2026-03-01",
            "range_to": "2026-03-31",
            "web": [
                {
                    "title": "PR · example/agent-stack: add guarded rollout",
                    "url": "https://github.com/example/agent-stack/pull/42",
                    "source_domain": "github.com",
                    "snippet": "Recent GitHub PR discussion around staged rollout and test coverage.",
                    "why_relevant": "Active implementation signal from GitHub.",
                    "score": 8,
                    "date": "2026-03-30",
                },
                {
                    "title": "Engineering blog roundup",
                    "url": "https://example.com/blog/agent-tooling",
                    "source_domain": "example.com",
                    "snippet": "Broader web coverage about agent tooling tradeoffs.",
                    "why_relevant": "Generic web coverage.",
                    "score": 5,
                    "date": "2026-03-28",
                },
            ],
        },
        translate_text=lambda text: f"VI::{text}",
    )

    assert summary is not None
    counts = {item["key"]: item["count"] for item in summary["counts"]}
    assert counts["github"] == 1
    assert counts["web"] == 1
    assert any(item["sourceKey"] == "github" for item in summary["findings"])


def test_topic_suggestions_api_returns_history_topics_and_hot_signals(monkeypatch, tmp_path):
    monkeypatch.setattr(webapp, "TRANSLATION_SERVICE", FakeTranslator())

    history_store = webapp.HistoryStore(Path(tmp_path) / "webui-topic-suggestions")
    _persist_history_job(
        history_store,
        job_id="job-iran",
        title="Research: Iran war",
        topic="Iran war",
        action="research",
        status="succeeded",
        created_at=61.0,
    )
    _persist_history_job(
        history_store,
        job_id="job-energy",
        title="Research: Energy shock",
        topic="Energy shock",
        action="research",
        status="succeeded",
        created_at=60.0,
    )

    app = webapp.create_app(job_manager=EmptyJobManager(), history_store=history_store)
    client = app.test_client()

    response = client.get("/api/topic-suggestions?limit=6")
    assert response.status_code == 200
    payload = response.get_json()
    suggestions = payload["suggestions"]
    assert suggestions
    assert any(item["topic"] == "Iran war" for item in suggestions)
    assert any(item["kind"] == "hot-signal" for item in suggestions)
    assert suggestions[0]["reasonVi"]
    assert suggestions[0]["search"]


def test_web_ui_routes(monkeypatch, tmp_path):
    history_store = webapp.HistoryStore(Path(tmp_path) / "webui-history-live")
    manager = FakeJobManager(_make_job("job-1", "Diagnose Sources", "diagnose"))
    monkeypatch.setattr(
        webapp,
        "_load_job_report",
        lambda output_dir: {
            "reportMarkdown": "## Report\n\nSample markdown",
            "contextMarkdown": "context sample",
            "reportPath": f"{output_dir}/report.md",
            "contextPath": f"{output_dir}/last30days.context.md",
        },
    )

    app = webapp.create_app(job_manager=manager, history_store=history_store)
    client = app.test_client()

    index_response = client.get("/")
    assert index_response.status_code == 200
    assert "Bảng điều khiển last30days" in index_response.get_data(as_text=True)

    empty_action_response = client.post("/api/jobs", json={})
    assert empty_action_response.status_code == 400
    assert empty_action_response.get_json()["error"] == "Action is required"

    create_response = client.post("/api/jobs", json={"action": "diagnose"})
    assert create_response.status_code == 201
    assert create_response.get_json()["jobId"] == "job-1"

    list_response = client.get("/api/jobs")
    assert list_response.status_code == 200
    assert list_response.get_json()["jobs"][0]["jobId"] == "job-1"

    detail_response = client.get("/api/jobs/job-1")
    assert detail_response.status_code == 200
    assert detail_response.get_json()["jobId"] == "job-1"
    assert detail_response.get_json()["summary"]["overviewVi"] == "Hệ thống ghi nhận 3 tín hiệu cho Claude Code."

    report_response = client.get("/api/jobs/job-1/report")
    assert report_response.status_code == 200
    assert "Sample markdown" in report_response.get_json()["reportMarkdown"]

    cancel_response = client.post("/api/jobs/job-1/cancel")
    assert cancel_response.status_code == 200
    assert cancel_response.get_json()["ok"] is True


def test_history_page_and_api_support_pagination_and_filters(tmp_path):
    history_store = webapp.HistoryStore(Path(tmp_path) / "webui-history-store")
    _persist_history_job(
        history_store,
        job_id="job-1",
        title="Research: Claude Code",
        topic="Claude Code",
        action="research",
        status="succeeded",
        created_at=30.0,
    )
    _persist_history_job(
        history_store,
        job_id="job-2",
        title="Research: GPT-5.4",
        topic="GPT-5.4",
        action="research",
        status="failed",
        created_at=20.0,
    )
    _persist_history_job(
        history_store,
        job_id="job-3",
        title="Diagnose Sources",
        topic="System Check",
        action="diagnose",
        status="running",
        created_at=10.0,
    )

    app = webapp.create_app(job_manager=EmptyJobManager(), history_store=history_store)
    client = app.test_client()

    history_response = client.get("/history")
    assert history_response.status_code == 200
    assert "Kho lịch sử báo cáo" in history_response.get_data(as_text=True)

    pagination_response = client.get("/api/history?page=2&pageSize=1")
    assert pagination_response.status_code == 200
    pagination_payload = pagination_response.get_json()
    assert pagination_payload["pagination"]["page"] == 2
    assert pagination_payload["pagination"]["pageSize"] == 1
    assert pagination_payload["pagination"]["totalItems"] == 3
    assert pagination_payload["pagination"]["totalPages"] == 3
    assert len(pagination_payload["items"]) == 1
    assert pagination_payload["stats"]["total"] == 3
    assert pagination_payload["stats"]["failed"] == 1
    assert pagination_payload["stats"]["running"] == 1

    filtered_response = client.get("/api/history?page=1&pageSize=12&action=research&query=Claude")
    assert filtered_response.status_code == 200
    filtered_payload = filtered_response.get_json()
    assert filtered_payload["pagination"]["totalItems"] == 1
    assert filtered_payload["items"][0]["jobId"] == "job-1"
    assert "Claude Code" in filtered_payload["items"][0]["summary"]["overviewEn"]


def test_history_detail_and_report_fallback_from_persisted_store(tmp_path):
    history_store = webapp.HistoryStore(Path(tmp_path) / "webui-history-detail")
    job = _persist_history_job(
        history_store,
        job_id="job-42",
        title="Research: Claude Code",
        topic="Claude Code",
        action="research",
        status="succeeded",
        created_at=42.0,
    )

    app = webapp.create_app(job_manager=EmptyJobManager(), history_store=history_store)
    client = app.test_client()

    detail_response = client.get(f"/api/jobs/{job.job_id}")
    assert detail_response.status_code == 200
    detail_payload = detail_response.get_json()
    assert detail_payload["jobId"] == "job-42"
    assert "Claude Code" in detail_payload["summary"]["overviewVi"]
    assert detail_payload["output"] == "Claude Code completed successfully"

    report_response = client.get(f"/api/jobs/{job.job_id}/report")
    assert report_response.status_code == 200
    report_payload = report_response.get_json()
    assert "Summary for Claude Code" in report_payload["reportMarkdown"]
    assert "Context for Claude Code" in report_payload["contextMarkdown"]


def test_history_store_rehydrates_stale_summary_schema(monkeypatch, tmp_path):
    monkeypatch.setattr(webapp, "TRANSLATION_SERVICE", FakeTranslator())

    history_store = webapp.HistoryStore(Path(tmp_path) / "webui-history-rehydrate")
    job = _persist_history_job(
        history_store,
        job_id="job-stale",
        title="Research: Claude Code",
        topic="Claude Code",
        action="research",
        status="succeeded",
        created_at=55.0,
    )

    payload = json.loads(history_store.index_path.read_text(encoding="utf-8"))
    payload[0]["summary"] = {
        "overviewEn": "old",
        "overviewVi": "cu",
        "counts": [],
        "highlights": [],
        "findings": [],
    }
    history_store.index_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    refreshed = history_store.get_entry(job.job_id)
    assert refreshed is not None
    assert refreshed["summary"]["findings"][0]["headlineVi"].startswith("VI::")
    assert refreshed["summary"]["findings"][0]["summaryVi"].startswith("VI::")