"""Locate ``agy`` and build what is needed to run ``agy acp``.

``agy`` is not provisioned by TwiCC: the user installs it and signs in with its own CLI.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import NamedTuple

from twicc.provider_homes import antigravity_launch_args, provider_env_overlay
from twicc.server_env import strip_django_settings_env


class AcpCommand(NamedTuple):
    """The ``agy acp`` argument list and its complete subprocess environment."""

    args: list[str]
    env: dict[str, str]


def resolve_agy_binary() -> Path:
    """``agy`` from ``PATH``, else from its installer's ``~/.local/bin`` (absent from a service ``PATH``)."""
    found = shutil.which("agy")
    if found:
        return Path(found)
    installed = Path.home() / ".local" / "bin" / "agy"
    if installed.is_file():
        return installed
    raise FileNotFoundError("agy was not found on PATH nor in ~/.local/bin")


def agy_environment() -> dict[str, str]:
    """The complete environment of an ``agy`` process launched by TwiCC."""
    env = dict(os.environ)
    strip_django_settings_env(env)
    env.update(provider_env_overlay())
    return env


def build_acp_command() -> AcpCommand:
    """The command that starts one ``agy acp`` process on the configured Antigravity home."""
    return AcpCommand([str(resolve_agy_binary()), "acp", *antigravity_launch_args()], agy_environment())
