import pytest

from pushkal_agent.chat import SYSTEM, reply, stream_reply, to_messages
from pushkal_agent.models import get_model


def test_system_prompt_comes_first():
    msgs = to_messages([{"role": "user", "content": "hi"}])
    assert msgs[0] == {"role": "system", "content": SYSTEM}


def test_reply_and_stream_agree():
    model, history = get_model(), [{"role": "user", "content": "hello"}]
    assert reply(model, history) == "".join(stream_reply(model, history))


def test_unknown_provider_is_a_clear_error():
    with pytest.raises(ValueError, match="Unknown provider"):
        get_model("nope:some-model")
