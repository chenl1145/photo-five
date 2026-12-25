#!/usr/bin/env python3
"""Regression guard (owner seq1303/1305): every absorbed error class
must stay in the prompts actually sent, both modes, and the automated
gates must keep separating obvious groups from subtle ones.
Run: .venv/bin/python test_prompt_rules.py ; exit 0 = all pass."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fusion_v3 as v3  # noqa: E402
import shots_v4 as v4  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
fails = []


def check(cond, label):
    print(("PASS " if cond else "FAIL ") + label)
    if not cond:
        fails.append(label)


# 1) Hard-rule clauses present in every prompt actually sent.
REQUIRED = [
    "FULL", "flat support surface", "thin pipe", "curved rim",
    "contact shadow", "occlusion order",          # support physics
    "hanging from", "invent foreground ground",  # seq1457 item-only
    "no lone partial hand", "fused or glued",      # hand glue
    "matte, desaturated", "fluorescent",           # plastic props
    "WHOLE", "wet", "pasted sky",                  # weather linkage
    "naturally belong", "add none",                # semantic fit
    "sign characters legible", "original person's face",
    "thumbnail size", "mutually exclusive",        # separation
]
locked = [v3.KEEP + t for _, t in v3.SHOTS]
multi = [v4.COMMON + t for _, t in v4.SHOTS]
for mode, prompts in (("locked", locked), ("multi", multi)):
    check(len(prompts) == 5, f"{mode}: five shots")
    for kw in REQUIRED:
        check(all(kw in p for p in prompts),
              f"{mode}: every prompt contains {kw!r}")

# 1b) HARD_RULES slim cap (Pickle seq1312): was 2928 chars diluting
# the main instruction. Cap 1700 for the 7 shared classes; the 2
# seq1395 classes are locked-only LOCKED_RULES (Pickle seq1403),
# capped separately so neither block re-bloats.
check(len(v3.HARD_RULES) <= 1950,
      f"HARD_RULES slim: {len(v3.HARD_RULES)} chars <= 1950")
check(len(v3.LOCKED_RULES) <= 400,
      f"LOCKED_RULES slim: {len(v3.LOCKED_RULES)} chars <= 400")
# Locked-only clauses must reach locked prompts and must NOT reach
# multi prompts (multi deliberately reframes, owner seq1084/1097).
check(all("Same field of view" in p for p in locked),
      "locked: every prompt has same-field-of-view clause (9)")
check(all("Same field of view" not in p and "never zoom" not in p
          for p in multi),
      "multi: no same-field-of-view / never-zoom clause")

# 1c) All 16 registry classes covered by a keyword in every prompt
# actually sent, both modes (Cue seq1336: few-keyword test was thin).
import error_rules  # noqa: E402
CLASS_KEYWORDS = {
    "sticker_paste": "pasted", "vegetation_oil_smear": "oil-paint",
    "bright_green_lockback": "foliage darkens",
    "original_person_residual": "remove every original person",
    "new_people_foreground": "mid/far distance",
    "frame_white_edge": "halo", "head_top_bitten": "heads whole",
    "sign_text_garbled": "legible",
    "floating_no_support": "flat support surface",
    "oversaturated_dry_rain": "desaturated",
    "subtle_no_difference": "thumbnail size",
    "hand_object_glue": "no lone partial hand",
    "semantic_forcing": "naturally belong",
    "aspect_stretch": "straight lines straight",
    "dark_crush": "black crush", "front_face": "front face",
    "recomposition": "invent signs",
    "fake_sky_indoor": "fake indoor sky",
    "foreground_object_deleted": "replace-in-place",
    "viewpoint_zoom_out": "field of view",
}
check(set(CLASS_KEYWORDS) == {c[0] for c in error_rules.ERROR_CLASSES},
      "class keyword map covers all registry classes")
# viewpoint_zoom_out is locked-only (Pickle seq1403); every other
# class keyword must be in both modes' prompts.
for mode, prompts in (("locked", locked), ("multi", multi)):
    for cid, kw in CLASS_KEYWORDS.items():
        if mode == "multi" and cid == "viewpoint_zoom_out":
            continue
        check(all(kw in p for p in prompts),
              f"{mode} class {cid}: keyword {kw!r} in every prompt")
check(not hasattr(error_rules, "PROMPT_CONSTRAINTS"),
      "unused PROMPT_CONSTRAINTS removed (HARD_RULES is sent block)")

# 2) Stagger: shots 2 and 4 add no people in both modes (seq1263/1266).
for mode, shots in (("locked", v3.SHOTS), ("multi", v4.SHOTS)):
    for idx in (1, 3):
        check("NO people" in shots[idx][1],
              f"{mode} shot{idx + 1} ({shots[idx][0]}): no-people stagger")

# 3) Locked zones mutually exclusive.
zones = ["FAR LEFT zone", "RIGHT foreground", "NEAR RIGHT zone",
         "RIGHT-CENTER foreground", "CENTER-LEFT midground"]
check(len(set(zones)) == 5, "locked zones mutually exclusive (Pickle seq1334)")
for (name, text), zone in zip(v3.SHOTS, zones):
    check(zone in text, f"locked {name}: zone {zone!r}")

# 4) Thumbnail gate calibration on real past outputs, when present:
# obvious group must pass, old subtle group must fail (2026-12-25:
# min pair 28.8 vs max pair 4.1, threshold 12).
import app  # noqa: E402

for label, rel, expect_pass in (
        ("obvious spring group", "test-output/spring-20261225", True),
        ("old subtle job", "jobs/26363a78b57d", False)):
    paths = [os.path.join(HERE, rel, f"slot{i}.jpg") for i in range(1, 6)]
    if not all(os.path.exists(p) for p in paths):
        print(f"SKIP thumbnail calibration ({label}: outputs absent)")
        continue
    pairs = app.thumbnail_pair_diffs(paths)
    worst = min(d["diff"] for d in pairs)
    check((worst >= app.THUMB_MIN_PAIR_DIFF) == expect_pass,
          f"thumbnail gate {label}: min pair diff {worst} "
          f"vs threshold {app.THUMB_MIN_PAIR_DIFF}")

print("RESULT", "FAIL " + str(fails) if fails else "ALL PASS")
sys.exit(1 if fails else 0)
