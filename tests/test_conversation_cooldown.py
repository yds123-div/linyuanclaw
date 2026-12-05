# -*- coding: utf-8 -*-
import numpy as np

from core.conversation_cooldown import ConversationCooldown, row_fingerprint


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