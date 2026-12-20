"""Composer attachments for ``agy``: every file is handed over by path, in the prompt text.

``agy`` concatenates the text blocks of a ``session/prompt`` with no separator (checked on
``agy`` 1.6.1), so the attachments list and the user's text go out as one block, separated
by a blank line. The compute takes the list back out of the stored request
(:func:`split_request_attachments`).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from twicc.core.services.attachments.manifest import CLOSE_TAG, OPEN_TAG, build_manifest
from twicc.agent.exceptions import SendDeliveryError
from twicc.core.ui_messages import ui_message, ui_message_text

if TYPE_CHECKING:
    from twicc.core.services.attachments.types import AttachmentContent

SEPARATOR = "\n\n"


def prompt_text(content: AttachmentContent) -> str:
    """The prompt text of a message with attachments: the list, then the user's text."""
    if content.native_parts:
        # The policy delivers nothing natively: a native part means the plan was not made for agy.
        key = "backend.antigravity.filesOnly"
        raise SendDeliveryError(
            ui_message_text("Antigravity sessions take attachments as files only.", key), ui_message=ui_message(key),
        )
    manifest = build_manifest(content.manifest)
    return f"{manifest}{SEPARATOR}{content.user_text}" if content.user_text else manifest


class RequestAttachments(NamedTuple):
    # The whole ``<twicc:attachments>`` block, tags included.
    block: str
    # Where the block starts in the content, and where the user's text starts after it.
    start: int
    end: int


def split_request_attachments(content: str, request_start: int) -> RequestAttachments | None:
    """Locate the attachments block TwiCC wrote at the head of the request starting at ``request_start``.

    Only a block that opens the request counts: a list typed further down by the user stays text.
    """
    if not content.startswith(OPEN_TAG, request_start):
        return None
    close = content.find(CLOSE_TAG, request_start)
    if close == -1:
        return None
    block_end = close + len(CLOSE_TAG)
    end = block_end
    while end < len(content) and content[end] == "\n":
        end += 1
    return RequestAttachments(content[request_start:block_end], request_start, end)
