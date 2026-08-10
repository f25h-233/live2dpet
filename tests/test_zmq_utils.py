"""Tests for shared/zmq_utils.py recv_json — the malformed-frame surface
the backend main loops guard against.

Invariant: every failure mode below must raise an exception the main-loop
guard catches ((ValueError, TypeError, AttributeError)). Any other escape
type (or a silent hang) would kill the backend process or break the REP
state machine.
"""

import json

import pytest

from shared.protocol import ControlMessage
from shared.zmq_utils import recv_json


class FakeSocket:
    def __init__(self, payload: bytes):
        self.payload = payload

    def recv(self, flags: int = 0) -> bytes:
        return self.payload


def _recv(payload: bytes):
    return recv_json(FakeSocket(payload))


def test_valid_control_message_parses():
    msg = _recv(json.dumps({"type": "ping", "sender": "frontend"}).encode("utf-8"))
    assert isinstance(msg, ControlMessage)
    assert msg.type == "ping"


@pytest.mark.parametrize(
    "payload, expected",
    [
        (b"{not valid json", ValueError),           # JSONDecodeError ⊂ ValueError
        (b"[1, 2, 3]", AttributeError),             # list has no .get
        (b'"just a string"', AttributeError),       # str has no .get
        (b"{}", ValueError),                        # missing type field
        (b'{"type": "bogus"}', ValueError),         # unknown type
        (b'{"type": "chat_request"}', ValueError),  # missing required field
    ],
    ids=["bad-json", "non-object-array", "non-object-string",
         "missing-type", "unknown-type", "validation"],
)
def test_malformed_frames_raise_guardable_errors(payload, expected):
    with pytest.raises(expected):
        _recv(payload)
