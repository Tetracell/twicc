"""Launching ``agy``: where it is found, and which environment it gets."""

import pytest

from twicc.providers.antigravity import bin as agy_bin
from twicc.providers.antigravity.helpers import AntigravityHelpers


def test_purge_drops_the_markers_of_an_enclosing_session_only():
    env = {
        "ANTIGRAVITY_LS_ADDRESS": "a",
        "ANTIGRAVITY_CSRF_TOKEN": "b",
        "ANTIGRAVITY_CONVERSATION_ID": "c",
        "ANTIGRAVITY_PROJECT_ID": "d",
        "ANTIGRAVITY_SOMETHING_ELSE": "kept",
        "PATH": "/bin",
    }
    AntigravityHelpers().purge_env_vars(env)
    assert env == {"ANTIGRAVITY_SOMETHING_ELSE": "kept", "PATH": "/bin"}


def test_the_installer_directory_is_searched_after_path(monkeypatch, tmp_path):
    monkeypatch.setattr(agy_bin.shutil, "which", lambda name: None)
    monkeypatch.setattr(agy_bin.Path, "home", lambda: tmp_path)
    with pytest.raises(FileNotFoundError):
        agy_bin.build_acp_command()

    binary = tmp_path / ".local" / "bin" / "agy"
    binary.parent.mkdir(parents=True)
    binary.touch()
    command = agy_bin.build_acp_command()
    assert command.args[:2] == [str(binary), "acp"]
    assert "DJANGO_SETTINGS_MODULE" not in command.env
