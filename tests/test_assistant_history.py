import pytest

from app.auth import create_customer, init_auth_db
from app.assistant_history import append_exchange, clear_history, get_history, init_db


def test_history_is_customer_scoped_and_persistent(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANTUM_DB_PATH", str(tmp_path / "assistant-history.sqlite3"))
    init_auth_db()
    init_db()
    first = create_customer("first-history@example.com", "strong-password-123")
    second = create_customer("second-history@example.com", "strong-password-456")

    append_exchange(first["id"], "Hello", "Hello there")
    append_exchange(first["id"], "How are you?", "Ready to help")
    append_exchange(second["id"], "Private question", "Private answer")

    assert [item["content"] for item in get_history(first["id"])] == [
        "Hello", "Hello there", "How are you?", "Ready to help"
    ]
    assert [item["content"] for item in get_history(second["id"])] == [
        "Private question", "Private answer"
    ]

    clear_history(first["id"])
    assert get_history(first["id"]) == []
    assert len(get_history(second["id"])) == 2


def test_history_is_bounded_to_latest_100_messages(monkeypatch, tmp_path):
    monkeypatch.setenv("QUANTUM_DB_PATH", str(tmp_path / "assistant-history-limit.sqlite3"))
    init_auth_db()
    init_db()
    customer = create_customer("history-limit@example.com", "strong-password-789")
    for index in range(55):
        append_exchange(customer["id"], f"Question {index}", f"Answer {index}")
    messages = get_history(customer["id"], limit=100)
    assert len(messages) == 100
    assert messages[0]["content"] == "Question 5"
    assert messages[-1]["content"] == "Answer 54"
