"""Provider-neutral GitHub adapter contract tests."""

import pytest

from app.repository_provider import GitHubRepositoryProvider, _split_repository


def test_repository_name_parser_rejects_ambiguous_paths():
    assert _split_repository("octo-org/project") == ("octo-org", "project")
    with pytest.raises(ValueError):
        _split_repository("octo-org/project/extra")
    with pytest.raises(ValueError):
        _split_repository("../project")


@pytest.mark.asyncio
async def test_github_provider_normalizes_repository_domain_fields():
    class FakeGitHub:
        async def get_repository(self, owner, repo):
            assert (owner, repo) == ("octo-org", "project")
            return {
                "full_name": "octo-org/project",
                "default_branch": "trunk",
                "private": True,
                "archived": False,
                "html_url": "https://github.com/octo-org/project",
            }

    provider = GitHubRepositoryProvider(FakeGitHub())
    result = await provider.get_repository("octo-org/project")
    assert result == {
        "provider": "github",
        "full_name": "octo-org/project",
        "default_branch": "trunk",
        "private": True,
        "archived": False,
        "html_url": "https://github.com/octo-org/project",
    }


def test_repository_provider_does_not_expose_github_write_operations():
    class ReadOnlyGitHub:
        pass

    provider = GitHubRepositoryProvider(ReadOnlyGitHub())
    assert not hasattr(provider, "create_pull_request")
