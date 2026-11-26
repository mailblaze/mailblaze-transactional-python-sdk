from __future__ import annotations

import re
import tomllib
from importlib import metadata
from pathlib import Path

import pytest

import mailblaze_transactional as mb

ROOT = Path(__file__).resolve().parents[1]


def _pyproject_version() -> str:
    path = ROOT / "pyproject.toml"
    if not path.exists():  # installed wheel test run without the source tree
        return metadata.version("mailblaze-transactional")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    version: str = data["project"]["version"]
    return version


def test_version_is_single_sourced() -> None:
    assert mb.__version__ == metadata.version("mailblaze-transactional") == _pyproject_version()
    assert re.fullmatch(r"\d+\.\d+\.\d+", mb.__version__)


def test_user_agent_uses_the_package_version() -> None:
    from mailblaze_transactional import _core

    assert f"mailblaze-transactional-python-sdk/{mb.__version__}" == _core.USER_AGENT


def test_changelog_has_an_entry_for_this_version() -> None:
    changelog = ROOT / "CHANGELOG.md"
    if changelog.exists():
        assert f"## [{mb.__version__}] - " in changelog.read_text(encoding="utf-8")


def test_release_runs_the_checks_before_publishing() -> None:
    workflows = ROOT / ".github" / "workflows"
    if not workflows.exists():
        pytest.skip("workflows are not part of the source distribution")
    ci = (workflows / "ci.yml").read_text(encoding="utf-8")
    release = (workflows / "release.yml").read_text(encoding="utf-8")
    assert "\n  workflow_call:\n" in ci
    for step in ("ruff check", "ruff format --check", "mypy --strict", "pyright", "pytest"):
        assert step in ci
    assert "uses: ./.github/workflows/ci.yml" in release
    build = release[release.index("\n  build:\n") :]
    assert "\n    needs: checks\n" in build.split("\n  publish:\n")[0]
    assert "\n    needs: build\n" in release[release.index("\n  publish:\n") :]


def test_public_api() -> None:
    for name in mb.__all__:
        assert hasattr(mb, name), name
    assert (Path(mb.__file__).parent / "py.typed").exists()
    assert mb.DEFAULT_BASE_URL == "https://control.mailblaze.com/api"
    assert mb.MAX_ATTACHMENT_ENCODED_BYTES == 10 * 1024 * 1024


def test_exception_hierarchy() -> None:
    for cls in (
        mb.ApiError,
        mb.AuthenticationError,
        mb.QuotaError,
        mb.DomainNotVerifiedError,
        mb.ValidationError,
        mb.NotFoundError,
        mb.SendFailedError,
        mb.TransportError,
    ):
        assert issubclass(cls, mb.MailBlazeError)
    assert issubclass(mb.UnconfirmedSendError, mb.TransportError)
    assert not issubclass(mb.UnconfirmedSendError, mb.ApiError)
    assert issubclass(mb.ConfigurationError, ValueError)
    assert not issubclass(mb.ConfigurationError, mb.MailBlazeError)
