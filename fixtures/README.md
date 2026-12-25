# Test fixtures

## face_strong_ai.jpg
Synthetic AI portrait of a fictional adult (no real person), generated
2026-12-25 with Agnes `agnes-image-2.1-flash` txt2img (frontal face,
plain background), downscaled to 576x768 JPEG q88.
SHA-256: 0b03fa19bbf5d727b2cb15903ba96fe9bbd773bc922a2b49b835fe4b01466acc
Purpose: strong-positive regression for the item-only face gate
(`test_composition_gate.py`) — Haar frontal-face survives
minNeighbors=20/30, so slot2/4 must demote to needs_review instead of
the weak-hit `skipped_item_only` exemption. Replaces the previous
local-only real-photo fixture that skipped on fresh checkouts.
