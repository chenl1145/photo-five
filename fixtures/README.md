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

## lotus_pond.jpg / street.jpg
Synthetic scenes generated 2026-12-26 with Agnes image edit from a
blank base (no real place/person): lotus pond with wooden boardwalk
on the right (person must use boardwalk, never water/lotus leaves),
Chinese street with sidewalk + bench + road (person on sidewalk/
bench, never road). Purpose: .25 physical-placement live checks.
SHA-256 lotus_pond.jpg: a23f51eae95a6473d3243b6f8fa41f2f0ca2dff8c2fe187e5091b415830c2bc8
SHA-256 street.jpg: 663c1b0a5c29c0c26f1842f27a1cf8e1f6694ec81eb5e133c42d3105d4c39c47
