# -*- coding: utf-8 -*-
"""链路存储与追踪 API 的单元测试。"""
from datetime import datetime, timedelta

import pytest

from core import trace_store, tracing


@pytest.fixture()
def store(tmp_path):
    trace_store.set_db_path(tmp_path / "traces.db")
    trace_store.reset_for_tests()
    trace_store.init()
    yield trace_store
    trace_store.reset_for_tests()
    trace_store.set_db_path(None)


def _record(tid="t1", started_at=None, outcome="sent", reply="hi"):
    return {
        "id": tid,
        "started_at": started_at or datetime.now().isoformat(timespec="seconds"),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
        "contact": "云荞",
        "platform": "Soul",
        "is_group": 0,
        "mode": "text",
        "outcome": outcome,
        "reason": None,
        "final_reply": reply,
        "latency_ms": 12,
        "prompt_tokens": 1,
        "completion_tokens": 2,
        "prompt_hash": "abc",
        "app_version": "1.0.0",
        "model": "qwen-plus",
        "temperature": 0.7,
        "payload": {"send": {"bubbles": [reply] if reply else []}},
        "replays": None,
    }


def test_round_trip_and_filters(store):
    turn = tracing.start_turn(contact="云荞", trigger={"source": "test"})
    turn.set_contact("云荞", platform="Soul", is_group=False)
    turn.record("prompts", {"system": ["s"], "user": "u", "hash": "h"})
    turn.update("llm", model="qwen-plus", temperature=0.7,
                usage={"prompt_tokens": 10, "completion_tokens": 5})
    turn.record("send", {"bubbles": ["你好"], "sent": 1})
    turn.finish("sent", final_reply="你好")
    store.flush()

    res = store.query_traces(contact="云荞")
    assert res["total"] == 1
    item = res["items"][0]
    assert item["outcome"] == "sent"
    assert item["final_reply"] == "你好"
    assert item["prompt_tokens"] == 10

    full = store.get_trace(item["id"])
    assert full["payload"]["prompts"]["user"] == "u"
    assert full["model"] == "qwen-plus"


def test_skipped_thin_record(store):
    tracing.start_turn(contact="A")
    tracing.skip("no_new_other_message")
    tracing.finish("skipped", reason="no_new_other_message")
    store.flush()

    item = store.query_traces()["items"][0]
    assert item["outcome"] == "skipped"
    assert item["final_reply"] is None
    assert item["reason"] == "no_new_other_message"


def test_finish_before_start_does_not_regress(store):
    store.write_finish(_record(tid="late-start"))
    store.flush()
    start = _record(tid="late-start", outcome="running", reply=None)
    start["finished_at"] = None
    store.write_start(start)
    store.flush()

    full = store.get_trace("late-start")
    assert full["outcome"] == "sent"


def test_replay_append(store):
    store.write_finish(_record(tid="r1"))
    store.flush()
    store.append_replay("r1", {"at": "now", "reply": "重放结果"})
    store.flush()

    full = store.get_trace("r1")
    assert full["replays"][0]["reply"] == "重放结果"


def test_retention_deletes_old_rows(store):
    old = (datetime.now() - timedelta(days=40)).isoformat(timespec="seconds")
    store.write_finish(_record(tid="old", started_at=old))
    store.write_finish(_record(tid="new"))
    store.flush()
    store.cleanup()
    store.flush()

    ids = {i["id"] for i in store.query_traces()["items"]}
    assert "new" in ids
    assert "old" not in ids


def test_abandoned_on_restart(store):
    old = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
    rec = _record(tid="stuck", started_at=old, outcome="running", reply=None)
    rec["finished_at"] = None
    store.write_start(rec)
    store.flush()

    trace_store.reset_for_tests()
    trace_store.init()
    trace_store.flush()

    full = store.get_trace("stuck")
    assert full["outcome"] == "abandoned"
    assert "进程中断" in (full["reason"] or "")


def test_redaction(store):
    out = tracing.redact({
        "api_key": "sk-1234567890",
        "Authorization": "Bearer abcdefgh",
        "prompt_tokens": 3,
        "note": "Bearer abcdefgh",
        "image": "data:image/png;base64,AAAA",
    })
    assert out["api_key"] == "***"
    assert out["Authorization"] == "***"
    assert out["prompt_tokens"] == 3
    assert out["note"] == "Bearer ***"
    assert out["image"].endswith("***")