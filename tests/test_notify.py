"""Tests for the Telegram sender with a fake Telegram (no network)."""
import pytest

from shop import notify


@pytest.fixture
def calls(monkeypatch):
    sent = []

    def fake(token, method, params=None):
        sent.append((method, params))
        if method == "sendMessage" and params.get("parse_mode") and "*broken" in params["text"]:
            raise notify.NotifyError("Telegram 400: Bad Request: can't parse entities")
        if method == "getUpdates":
            return {"result": [{"message": {"chat": {"id": 111}}}, {"message": {"chat": {"id": 222}}}]}
        return {"ok": True}

    monkeypatch.setattr(notify, "_telegram", fake)
    return sent


def test_send_uses_markdown(calls):
    notify.send_telegram("*Shop summary*", "tok", "42")
    assert calls == [("sendMessage", {"chat_id": "42", "text": "*Shop summary*", "parse_mode": "Markdown"})]


def test_falls_back_to_plain_text_when_markdown_breaks(calls):
    notify.send_telegram("*broken name_x", "tok", "42")
    assert calls[-1] == ("sendMessage", {"chat_id": "42", "text": "broken name_x"})


def test_missing_settings_give_clear_error(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    with pytest.raises(notify.NotifyError, match="--setup"):
        notify.send_telegram("hi")


def test_find_chat_id_takes_latest(calls):
    assert notify.find_chat_id("tok") == "222"
