# -*- coding: utf-8 -*-
import numpy as np

from core.conversation_cooldown import (
    ConversationCooldown, ReplyPacer, row_fingerprint,
    row_identity_fingerprint, web_other_signature,
)


def test_cooldown_after_three_no_new_messages():
    cooldown = ConversationCooldown(cooldown_seconds=600, max_attempts=3)

    assert not cooldown.is_cooled("row-1")
    cooldown.record_no_new("row-1")
    cooldown.record_no_new("row-1")
    assert not cooldown.is_cooled("row-1")

    cooldown.record_no_new("row-1")
    assert cooldown.is_cooled("row-1")

    cooldown.record_replied("row-1")
    assert not cooldown.is_cooled("row-1")


def test_force_cooldown_makes_row_cooled():
    cooldown = ConversationCooldown(cooldown_seconds=600, max_attempts=3)
    cooldown.force_cooldown("row-2", 600)
    assert cooldown.is_cooled("row-2")


def test_reply_pacer_limits_after_five_replies():
    pacer = ReplyPacer(max_replies=5, window_seconds=600, cooldown_seconds=600)
    for _ in range(4):
        pacer.record_reply("一只鄙")
    assert not pacer.is_limited("一只鄙")
    pacer.record_reply("一只鄙")
    assert pacer.is_limited("一只鄙")
    assert pacer.is_limited("一只鄙")


def test_reply_pacer_unlimited_when_zero():
    pacer = ReplyPacer(max_replies=0, window_seconds=600, cooldown_seconds=600)
    for _ in range(100):
        pacer.record_reply("陪海听风声")
    assert not pacer.at_limit("陪海听风声")
    assert not pacer.is_limited("陪海听风声")


def test_reply_pacer_at_limit_15():
    pacer = ReplyPacer(max_replies=15, window_seconds=600, cooldown_seconds=600)
    for _ in range(14):
        pacer.record_reply("陪海听风声")
    assert not pacer.at_limit("陪海听风声")
    pacer.record_reply("陪海听风声")
    assert pacer.at_limit("陪海听风声")


def test_row_identity_ignores_preview_and_time_but_tracks_avatar():
    img = np.zeros((300, 200, 3), dtype=np.uint8)
    rect = (0, 0, 200, 300)
    dot = (150, 100, 10)

    before = row_identity_fingerprint(img, rect, dot, dpi_scale=1.0)
    assert before

    # 底部消息预览、右侧时间列变化 → 身份指纹不变
    img[115:135, :, :] = 255
    img[65:105, 160:, :] = 255
    after_preview = row_identity_fingerprint(img, rect, dot, dpi_scale=1.0)
    assert before == after_preview

    # 头像/昵称区域变化 → 身份指纹改变
    img[65:105, :100, :] = 255
    after_avatar = row_identity_fingerprint(img, rect, dot, dpi_scale=1.0)
    assert after_avatar != before


def test_reply_pacer_is_per_contact():
    pacer = ReplyPacer(max_replies=5, window_seconds=600, cooldown_seconds=600)
    for _ in range(5):
        pacer.record_reply("A")
    assert pacer.is_limited("A")
    assert not pacer.is_limited("B")


def test_row_fingerprint_changes_when_row_content_changes():
    img = np.zeros((300, 200, 3), dtype=np.uint8)
    rect = (0, 0, 200, 300)
    dot = (150, 100, 10)

    before = row_fingerprint(img, rect, dot, dpi_scale=1.0)
    assert before

    img[80:120, :, :] = 255
    after = row_fingerprint(img, rect, dot, dpi_scale=1.0)

    assert after
    assert before != after


def test_web_signature_distinguishes_repeated_short_messages():
    old = [{"role": "other", "content": "是的"}]
    new = [{"role": "other", "content": "是的"}, {"role": "other", "content": "是的"}]
    assert web_other_signature(old) != web_other_signature(new)


def test_web_signature_ignores_self_messages():
    a = [{"role": "other", "content": "你好"}]
    b = [
        {"role": "other", "content": "你好"},
        {"role": "self", "content": "你好呀"},
    ]
    assert web_other_signature(a) == web_other_signature(b)


def test_row_fingerprint_ignores_right_time_column():
    img = np.zeros((300, 200, 3), dtype=np.uint8)
    rect = (0, 0, 200, 300)
    dot = (150, 100, 10)

    before = row_fingerprint(img, rect, dot, dpi_scale=1.0)
    # 右侧时间/角标列变化不应改变指纹
    img[80:120, 160:, :] = 255
    after = row_fingerprint(img, rect, dot, dpi_scale=1.0)

    assert before == after