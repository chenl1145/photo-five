#!/usr/bin/env python3
"""photo-five locked-mode fusion (owner seq1128/1134/1136, relaxed
seq1207/1211).

Generic for ANY base-image type (not tied to one location): keep the
same camera angle and overall composition -- the main structures,
landmarks, signs/text if any, ground, barriers, vegetation and
objects stay roughly where they are and recognizably the same, not
visibly rearranged. Sky/weather/light may change across the five,
but the WHOLE frame must be relit consistently -- never a pasted
sky, never a pasted person. Indoor / no-sky scenes: vary the
interior light and time-of-day feel instead of inventing a sky.
People (owner seq1106): East Asian appearance with everyday Chinese
casual clothing by default, may be softly blurred, a group may be
added when the scene suits it, no clear front faces. Owner
seq1263/1266: NOT every shot adds people -- stagger the five across
no-people (light/weather only), item-only, and people; any added
item must fit the base scene's content/function, otherwise add
nothing.
Acceptance (seq1207): judge the WHOLE image as an ordinary phone
snapshot taken on the spot. Only two things fail it: the base
scene's objects visibly recomposed, or added people looking pasted
on instead of naturally fused (light, shadow, perspective, focus).
Magnified seams, small brightness differences and ratio decimals
are NOT gates; mild blur/noise/compression is fine.

Universal base rules (owner seq1285, Pickle seq1286, Cue seq1287;
do NOT make the owner test base type after base type):
Classify the base SEMANTICALLY first -- never by a fixed colour
mask (green != vegetation) -- and protect sign text, main subject
and composition by meaning:
  1. Wide scene with sky: sky + whole-frame light change together;
     back/side-view single person or small group at mid/far distance,
     never foreground (owner seq1491).
  2. Nature / vegetation: borrow texture and mood only; never
     hard-lock daytime bright green into dusk/blue hour (white
     edges / picture-frame seams); foliage darkens with the sky.
  3. Close-up / indoor, no sky: invent NO fake sky; separate the
     five by strong light-colour steps + dry/wet surface feedback,
     plus a scene-fitting, medium-large item (or partial action)
     in a BRIGHT area, thumbnail-visible, never hidden in a dark
     corner. A lone partial hand holding/filling is NOT used as
     the differentiator (hand/object junction fuses badly).
  4. Text signs / small base: keep native aspect, do not upscale
     ~4x into oil-paint smear; large sign characters stay legible,
     small print may soften like a phone snapshot.
Obvious-difference rule (owner seq1279/1285): the five must be
distinguishable at THUMBNAIL size -- light-colour steps pulled
wide (clear sun patches / misty overcast / whole-frame golden /
wet reflective after-rain / deep blue hour), each shot's added
person/item in a mutually exclusive position, big enough and in
bright light, with real support surface, contact shadow and
occlusion. Subtle-only light tweaks or small dark-corner props
FAIL even if fusion is clean. Self-check before delivery:
thumbnail distinguishability, sign legibility, no sticker look,
no hand/object glue, textures that should be sharp not smeared.
Four HARD gates (Pickle seq1289), any one fails -> redraw that
slot only: (1) light-colour disconnect (added layer / background
not relit with the frame); (2) contact/occlusion break (floating,
no contact shadow, wrong overlap order); (3) semantic forcing
(item/person does not fit this scene's function); (4) thumbnail
sameness (five not distinguishable small). Zoom-check sign large
characters and main-subject outline before delivery.
Owner seq1303/1305 (2026-12-25): stop hand-fixing generated images
one by one. Every error class found on any base image is absorbed
ONCE into the software -- the HARD_RULES prompt block below, the
staggered five-shot plan, and the automated gates in app.py
(thumbnail-pair distance, face gate, per-slot checklist in meta) --
so a different base image does not repeat it. test_prompt_rules.py
fails if any rule drops out of the prompts actually sent.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402
from providers import AgnesProvider, CloudflareProvider, ModelScopeProvider  # noqa: E402

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    "test-output/cloudflare/clean_base.png")
OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                   "test-output/fusion-v3")

LOCK = (
    "Keep the exact same camera angle, composition and geometry as the "
    "reference image: every existing building, structure, sign, object, "
    "plant, road, ground surface and background element stays in exactly "
    "the same place, same shape and proportions; any visible sign text "
    "stays legible and unaltered, and nothing from another place is "
    "invented or added to the scene. Change the sky and weather exactly "
    "as described below and relight the WHOLE scene consistently for that "
    "weather: facade and surface light, reflections, ground brightness, "
    "shadow direction and softness, and the people's light all match the "
    "new sky; atmospheric haze softly blends distant edges into the sky, "
    "no hard cut-out seams, no leftover tint from the original weather. "
    "If the reference has no visible sky (indoor or close-up scene), keep "
    "the setting and instead vary the ambient light and colour temperature "
    "as described. Candid smartphone snapshot taken on the spot: people "
    "truly present, never pasted on, feet firmly planted where the ground "
    "allows with natural contact shadow, correct perspective scale, "
    "clothing detail visible (not black silhouettes), slight phone-photo "
    "grain and mild compression feel, natural snapshot tones, not a "
    "cinematic poster. People default to East Asian appearance with "
    "everyday Chinese casual clothing. Every person's face is turned "
    "away from the camera, bowed, in side profile or softly blurred; "
    "nobody looks at the camera and no front face is clearly visible. "
    "Extra background people may appear small and softly blurred when "
    "the shot calls for a group, placed only where people could "
    "naturally stand or walk in this scene. "
)
# Error classes absorbed from every base image tried so far
# (owner seq1303/1305: fix the software once, never hand-fix outputs
# one by one). This block is appended to EVERY prompt actually sent,
# both modes; test_prompt_rules.py guards it.
# Slimmed 2026-12-25 (Pickle seq1312): same 7 error classes, half
# the words, so the block stops diluting the main shot instruction.
# test_prompt_rules.py asserts length cap + every class keyword.
# seq1395/1397/1398 (spring e2e): +2 classes -- foreground fixed
# object deleted/replaced in place (slot4 jar -> rain boots) and
# field-of-view zoom-out turning bamboo into bare sticks + fake
# sky (slot1). Pickle seq1403: both are LOCKED-only -- multi mode
# deliberately changes camera position/distance (owner
# seq1084/1097), so they live in LOCKED_RULES below, NOT in the
# shared HARD_RULES that shots_v4 also sends. Multi keeps a softer
# no-replace-in-place / no-fake-sky clause (shots_v4.COMMON).
HARD_RULES = (
    "HARD RULES: "
    # seq1491: original people cleared first, new people mid/far only
    "(0) Original people: FIRST remove every original person "
    "completely, rebuild the background behind them, no residual "
    "face/body/clothes/shadow; THEN any new people only at "
    "mid/far distance, never foreground or closest to camera, "
    "height <=35% of frame. "
    # support physics (thermos straddling pipe/rim, floating props)
    "(1) Support: added person/item FULL base/feet flat on a wide "
    "flat support surface, leaning on "
    "a solid wall/fixture, hanging from existing hook/fixture, "
    "or held whole-hand in a people shot; never straddling "
    "thin pipe, spout, tap, railing, curved rim, narrow ledge, "
    "step edge, sign or plant; never floating/sinking; contact "
    "shadow, correct occlusion order. No natural empty support: "
    "add nothing, never invent foreground ground to make room. "
    # hand/object glue
    "(2) Hands: no lone partial hand or hand under spout/tap, "
    "none fused or glued to object/phone/hand; visible "
    "hands/heads whole, five fingers, clear grip gap or hidden; "
    "no extra/merged limbs. "
    # plastic saturated props
    "(3) Props: matte, desaturated, slightly worn items; "
    "never fluorescent/neon/glossy-plastic/pure-colour; "
    "same light/wet-dry/scale/focus, no own fill light. "
    # weather linkage
    "(4) Weather linkage: WHOLE frame relit together -- sky/"
    "ambient, facade, ground, vegetation, reflections, shadows, "
    "added layer; after-rain ground AND subject wet and "
    "reflective, golden whole-frame warm, blue-hour foliage "
    "darkens; no wet prop on dry ground/pasted sky, "
    "no fake indoor sky, "
    "halo edges or leftover tint. "
    # semantic fit
    "(5) Semantic fit: only people/items naturally belonging "
    "to THIS scene; if none fits, add none, vary light only; "
    "never force generic prop/duplicate or invent signs, "
    "logos or structures. "
    # text / geometry / original people
    "(6) Large sign characters legible and unaltered, straight "
    "lines straight, nothing warped, no oil-paint smear, "
    "no black crush; never "
    "preserve the original person's face or identity; no clear "
    "front face, nobody looks at the camera, no posing. "
    # thumbnail separation
    "(7) Distinguishable from other four at thumbnail size "
    "by light step AND mutually exclusive position zone "
    "below, large, bright area, never small dark-corner prop."
)
# Locked-mode only (Pickle seq1403): multi deliberately reframes.
LOCKED_RULES = (
    # foreground fixed object deleted / replaced in place (seq1395)
    " (8) Never delete, shrink or replace-in-place any existing "
    "foreground fixed object (vat, pipe, cup, table, bench, sign, "
    "fixture); added items go only in empty space beside them. "
    # field-of-view drift / foliage -> fake sky (seq1395)
    "(9) Same field of view: never zoom out/in or shift framing; "
    "close-up/no-sky scenes invent no sky and never turn "
    "foliage/bamboo into bare branches or fake sky."
)
LOCK = LOCK + HARD_RULES + LOCKED_RULES
# error_rules.py is the registry + auto/manual gates for the same
# classes (owner seq1303); HARD_RULES above is the prompt block.
KEEP = LOCK  # back-compat alias

# Five staggered weathers/lights (owner seq1263/1266: NOT every shot
# adds people -- group / item-only / person / item-only / couple;
# positions mutually exclusive, seq1279/1285 obvious at thumbnail).
SHOTS = [
    ('morning_clear_group',
     'Weather/light: CLEAR morning, strong diagonal sun patches, crisp shadows, blue sky with a few soft white '
     'clouds if sky is visible, neutral daylight, soft morning sun from '
     'the left, cool clean light, soft short shadows, no orange tint. '
     'People, CENTER midground zone: a small group of young Chinese visitors together where people would '
     'naturally gather in this scene, seen from behind, one raising a phone to photograph the scene, the '
     'others looking around and chatting; a couple more people small and softly blurred further back. '
     'Close-up/no-sky scene instead: no people, one large matte scene-fitting item resting/leaning/hanging on an existing '
     'fixture in the bright center foreground, or none if no natural support.'),
    ('overcast_item_only',
     'Weather/light: MISTY overcast, background softened by thin mist, desaturated cool, pale grey-white clouded sky '
     'if visible, soft diffuse light with almost no hard shadows, even neutral tones. '
     'NO people in this shot. Item only, RIGHT foreground zone: ONE ordinary matte everyday item that '
     'naturally belongs to this scene (for example a worn backpack, a thermos or a shopping bag ONLY if it '
     'fits this place), medium-large and thumbnail-visible IF a natural empty support exists: resting '
     'flat on existing ground/floor/table, leaning on a solid wall/fixture, or hanging from an existing '
     'hook/fixture, contact shadow, away from pipe/spout/rim/railing/step edge; no empty support '
     '(close-up/full-frame): add nothing, never zoom out or invent foreground ground; misty light '
     'alone differentiates the shot.'),
    ('golden_dusk_phone',
     'Weather/light: GOLDEN hour, WHOLE frame warm orange-gold incl. background, warm orange-pink sunset sky if '
     'visible, warm backlight, long soft shadows toward the camera, rim light on edges and hair. '
     'People, LEFT midground zone (not foreground): a young Chinese man on the left side seen from behind at a three-quarter angle, '
     'head bowed looking at his phone held with a clear visible grip; behind him three people stand '
     'together small and softly blurred, one pointing at something in the scene. '
     'Close-up/no-sky scene instead: no people, one large matte scene-fitting item resting/leaning/hanging on an existing '
     'fixture in the bright left foreground catching warm light, or none if no support.'),
    ('after_rain_item_only',
     'Weather/light: AFTER RAIN, ground/stone/subject visibly wet with reflections and drips, sky clearing '
     'with soft blue-grey clouds if visible, wet ground with gentle reflections where the surface allows, '
     'fresh saturated colors, soft directional light, no rain falling; every surface (ground, stone, '
     'walls, vegetation) is wet together, none left dry. '
     'NO people in this shot. Item only, RIGHT-CENTER foreground zone: ONE matte desaturated everyday '
     'item that naturally belongs to this scene (for example a closed dark umbrella leaning flat against '
     'a solid wall with its tip on the wet ground, or a wet tote bag hanging from an existing hook, '
     'ONLY if it fits this place; never footwear standing empty in open space), medium-large IF a '
     'natural empty support exists: flat on existing wet ground, '
     'leaning on a solid wall/fixture, or hanging from an existing hook/fixture, with contact shadow '
     'and water reflection; never a bright saturated open umbrella, never balanced on a rim/pipe/ledge; '
     'no empty support: add nothing, never zoom out or invent foreground ground; wet surfaces alone '
     'differentiate the shot.'),
    ('blue_hour_couple',
     'Weather/light: BLUE hour, deep blue whole frame, foliage darkened with it, warm light glow, deep blue twilight '
     'sky if visible with a faint warm band at the horizon, any lights already present in the scene switched '
     'on with warm glow, cool blue ambient light, soft long shadows fading. '
     'People, LEFT-CENTER midground zone (not foreground): a young Chinese man in a hoodie seen from behind at a three-quarter angle '
     'turning his head away from the camera, hands in pockets; a young couple walks away together small '
     'in the right background, slightly blurred. '
     'Close-up/no-sky scene instead: no people, one large matte scene-fitting item resting/leaning/hanging on an existing '
     'fixture in the bright left-center foreground under warm light, or none if no support.'),
]

def run_one(engine, idx, name, shot, base):
    t0 = time.time()
    prov = {"agnes": AgnesProvider, "cloudflare": CloudflareProvider}.get(
        engine, lambda: ModelScopeProvider(timeout=400))()
    img = prov.edit(base, LOCK + shot)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"{engine}_{name}.jpg")
    img.save(path, quality=94)
    return {"engine": engine, "shot": name, "path": path,
            "size": img.size, "seconds": round(time.time() - t0, 1)}


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "probe"
    base = Image.open(BASE).convert("RGB")
    results = []
    if mode == "probe":
        with ThreadPoolExecutor(max_workers=2) as ex:
            futs = [ex.submit(run_one, e, 0, SHOTS[0][0], SHOTS[0][1], base)
                    for e in ("agnes", "cloudflare")]  # never ModelScope first (owner 2026-12-25)
            for f in futs:
                try:
                    results.append(f.result())
                except Exception as e:  # noqa: BLE001
                    results.append({"error": str(e)[:300]})
    else:
        engine = mode
        only = [int(x) for x in sys.argv[2].split(",")] \
            if len(sys.argv) > 2 else list(range(5))
        with ThreadPoolExecutor(max_workers=5) as ex:
            futs = []
            for i, (name, shot) in enumerate(SHOTS):
                if i not in only:
                    continue
                futs.append(ex.submit(run_one, engine, i, name, shot, base))
                time.sleep(1.6)
            for f in futs:
                try:
                    results.append(f.result())
                except Exception as e:  # noqa: BLE001
                    results.append({"error": str(e)[:300]})
    print(json.dumps(results, ensure_ascii=False, indent=1))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"meta_{mode}.json"), "w") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
