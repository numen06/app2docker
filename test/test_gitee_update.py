from io import BytesIO
from urllib.error import HTTPError
from unittest.mock import Mock

import pytest

from backend import version


PAGE = "https://gitee.com/numen06/app2docker/releases"


def card(tag):
    return f"""<div data-tag="{tag}" class="release-tag-item">
    <div><a class="title" href="/numen06/app2docker/releases/tag/{tag}">Release {tag}</a></div>
    <div><textarea class="content">First &amp; second&#x000A;## Changes</textarea></div>
    </div>"""


def response(text, url=PAGE):
    result = BytesIO(text.encode())
    result.geturl = lambda: url
    return result


def error(status=403, detail=b"403 Forbidden (Rate Limit Exceeded)"):
    return HTTPError(version.GITEE_RELEASES_LIST_API, status, "failed", {}, BytesIO(detail))


@pytest.fixture
def http_client(monkeypatch):
    client = Mock()
    monkeypatch.setattr(version, "urlopen", client)
    monkeypatch.setattr(version, "_release_cache", None)
    monkeypatch.setattr(version, "_release_cache_at", 0)
    monkeypatch.setenv("GITEE_UPDATE_CACHE_SECONDS", "600")
    return client


def test_normal_api_needs_no_html(http_client):
    http_client.return_value = response('[{"tag_name":"v4.0.0","body":"Changes"}]')
    assert version.check_gitee_update()["latest_version"] == "4.0.0"
    assert http_client.call_count == 1


@pytest.mark.parametrize("status", [403, 429])
def test_gitee_limit_uses_release_cards_and_preserves_cache(http_client, status):
    html = card("v3.9.0") + card("v3.10.0") + card("v4.0.0-rc") + card("v5.0.0").replace(
        "/numen06/", "/someone/"
    )
    http_client.side_effect = [error(status), response(html), response('[{"tag_name":"v4.0.0"}]')]
    result = version.check_gitee_update()
    assert result["success"] and result["latest_version"] == "3.10.0"
    assert result["release_url"] == PAGE + "/tag/v3.10.0"
    assert result["release_body"] == "First & second\n## Changes"
    assert result["release_name"] == "Release v3.10.0"
    assert version.check_gitee_update() == result
    assert [c.args[0].full_url for c in http_client.call_args_list] == [
        version.GITEE_RELEASES_LIST_API, PAGE
    ]
    assert version.check_gitee_update(force_refresh=True)["latest_version"] == "4.0.0"


def test_non_limit_forbidden_is_not_retried(http_client):
    http_client.side_effect = error(403, b"Forbidden")
    assert not version.check_gitee_update()["success"]
    assert http_client.call_count == 1


@pytest.mark.parametrize("page", [
    response("<html>Sign in</html>"),
    response(card("v9.0.0"), "https://example.org/"),
    response(card("v9.0.0") + " " * (2 * 1024 * 1024)),
])
def test_invalid_fallback_cannot_report_current_or_success(http_client, page):
    http_client.side_effect = [error(), page]
    result = version.check_gitee_update()
    assert not result["success"] and not result["latest_version"]
    assert version._release_cache is None
