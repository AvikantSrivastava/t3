from argparse import Namespace
from threading import Event

from t3.devtools import chatter


def test_long_context_grows_one_conversation_and_retries(monkeypatch):
    monkeypatch.setattr(chatter, "RETRY_SECONDS", 0)
    sent = []

    def ask(node, messages):
        sent.append([m["content"] for m in messages])
        ok = len(sent) != 2
        record = {
            "ok": ok,
            "error": "down",
            "worker": "w",
            "prompt_tokens": 1,
            "cached_tokens": 0,
            "answer_tokens": 1,
            "latency": 0.1,
        }
        return record, "answer" if ok else "partial"

    book = {"short_book_title": "Book", "text": "x" * 100_000}
    args = Namespace(max_tokens=256, duration=0.01)

    chatter.read_book("node", book, 1536 * 3, args, ask, Event())

    assert [len(contents) for contents in sent] == [1, 3, 3, 5]
    assert sent[1] == sent[2]
    assert sent[3][:3] == sent[2]
    assert "partial" not in sent[3]
    assert "part 1" in sent[3][-1]
