"""Tests for GitHub search source module."""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', 'scripts'))

from lib.github_search import GitHubSearchClient, parse_issue_results, parse_repository_results, search_github


class TestParseRepositoryResults(unittest.TestCase):
    def test_parses_repository_payload(self):
        response = {
            "items": [
                {
                    "full_name": "example/agent-stack",
                    "html_url": "https://github.com/example/agent-stack",
                    "description": "Agent framework for production rollouts.",
                    "pushed_at": "2026-03-28T08:12:00Z",
                    "stargazers_count": 4200,
                    "forks_count": 310,
                    "language": "Python",
                    "topics": ["agents", "llm", "automation"],
                }
            ]
        }

        items = parse_repository_results(response)

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["title"], "example/agent-stack")
        self.assertEqual(item["source_domain"], "github.com")
        self.assertEqual(item["date"], "2026-03-28")
        self.assertEqual(item["date_confidence"], "high")
        self.assertGreater(item["relevance"], 0.3)
        self.assertIn("4200 stars", item["snippet"])

    def test_handles_empty_payload(self):
        self.assertEqual(parse_repository_results({}), [])


class TestParseIssueResults(unittest.TestCase):
    def test_parses_pull_request_payload(self):
        response = {
            "items": [
                {
                    "title": "Add guarded rollout for agent sessions",
                    "html_url": "https://github.com/example/agent-stack/pull/42",
                    "body": "Adds staged rollout flags and regression tests for session recovery.",
                    "updated_at": "2026-03-30T14:20:00Z",
                    "comments": 18,
                    "state": "open",
                    "pull_request": {"url": "https://api.github.com/repos/example/agent-stack/pulls/42"},
                }
            ]
        }

        items = parse_issue_results(response)

        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertIn("PR", item["title"])
        self.assertIn("example/agent-stack", item["title"])
        self.assertEqual(item["date"], "2026-03-30")
        self.assertIn("18 comments", item["snippet"])
        self.assertGreater(item["relevance"], 0.4)

    def test_handles_empty_payload(self):
        self.assertEqual(parse_issue_results({}), [])


class TestSearchGitHubIntegration(unittest.TestCase):
    @patch("lib.github_search.http.get")
    def test_combines_issue_and_repository_results(self, mock_get):
        mock_get.side_effect = [
            {
                "items": [
                    {
                        "title": "Fix agent retries",
                        "html_url": "https://github.com/example/agent-stack/issues/7",
                        "body": "Issue about retry behavior",
                        "updated_at": "2026-03-29T09:00:00Z",
                        "comments": 4,
                        "state": "open",
                    }
                ]
            },
            {
                "items": [
                    {
                        "full_name": "example/agent-stack",
                        "html_url": "https://github.com/example/agent-stack",
                        "description": "Agent framework",
                        "pushed_at": "2026-03-28T08:12:00Z",
                        "stargazers_count": 4200,
                        "forks_count": 310,
                    }
                ]
            },
        ]

        items = search_github("agent tooling", "2026-03-01", "2026-03-31")

        self.assertEqual(len(items), 2)
        self.assertEqual(mock_get.call_count, 2)
        self.assertIn("/search/issues?", mock_get.call_args_list[0].args[0])
        self.assertIn("/search/repositories?", mock_get.call_args_list[1].args[0])

    def test_partial_failure_still_returns_results(self):
        client = GitHubSearchClient()

        with patch.object(client, "search_issues", return_value=[
            {
                "id": "GHI1",
                "title": "PR · example/repo: ship rollout",
                "url": "https://github.com/example/repo/pull/1",
                "source_domain": "github.com",
                "snippet": "Recent PR",
                "date": "2026-03-30",
                "date_confidence": "high",
                "relevance": 0.7,
                "why_relevant": "Recent PR",
            }
        ]), patch.object(client, "search_repositories", side_effect=RuntimeError("rate limit")):
            items = client.search("agent tooling", "2026-03-01", "2026-03-31", repository_limit=3, issue_limit=3)

        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["source_domain"], "github.com")


if __name__ == "__main__":
    unittest.main()