import os

import pytest

# Set a fake token before importing bot, so the real one in .env is not loaded
os.environ["TELEGRAM_TOKEN"] = "fake-token"

import bot


# Runs before every test: use a new temporary database, never the real alerts.db
@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(bot, "DB_FILE", str(tmp_path / "test_alerts.db"))
    bot.create_table()


# --- is_triggered ---

@pytest.mark.parametrize(
    "condition, current_price, expected",
    [
        ("above", 110, True),   # Price is over the target
        ("above", 90, False),   # Price is under the target
        ("above", 100, True),   # Price equals the target
        ("below", 110, False),
        ("below", 90, True),
        ("below", 100, True),
    ],
)
def test_is_triggered(condition, current_price, expected):
    assert bot.is_triggered(condition, current_price, target=100) == expected


# --- Database functions ---

def test_add_alert_saves_all_fields():
    bot.add_alert(1, "AAPL", 250.5, "above")

    alerts = bot.get_all_alerts()

    assert len(alerts) == 1
    assert alerts[0]["chat_id"] == 1
    assert alerts[0]["symbol"] == "AAPL"
    assert alerts[0]["target"] == 250.5
    assert alerts[0]["condition"] == "above"
    assert alerts[0]["failures"] == 0
    assert alerts[0]["notified"] == 0


def test_get_chat_alerts_returns_only_that_chat():
    bot.add_alert(1, "AAPL", 250, "above")
    bot.add_alert(2, "TSLA", 300, "below")
    bot.add_alert(1, "MSFT", 400, "above")

    symbols = [item["symbol"] for item in bot.get_chat_alerts(1)]

    assert symbols == ["AAPL", "MSFT"]


def test_remove_alert_removes_only_that_alert():
    bot.add_alert(1, "AAPL", 250, "above")
    bot.add_alert(1, "MSFT", 400, "above")
    first_alert = bot.get_chat_alerts(1)[0]

    bot.remove_alert(first_alert["id"])

    symbols = [item["symbol"] for item in bot.get_chat_alerts(1)]
    assert symbols == ["MSFT"]


def test_remove_chat_alerts_keeps_other_chats():
    bot.add_alert(1, "AAPL", 250, "above")
    bot.add_alert(1, "MSFT", 400, "above")
    bot.add_alert(2, "TSLA", 300, "below")

    bot.remove_chat_alerts(1)

    assert bot.get_chat_alerts(1) == []
    assert len(bot.get_chat_alerts(2)) == 1
