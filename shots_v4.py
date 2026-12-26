#!/usr/bin/env python3
"""photo-five v4 multi mode (owner seq1084/1086/1106, relaxed
seq1207/1211).

Generic for ANY base-image type: the base is a LOCATION REFERENCE,
not a canvas and not one named place. Each output is an independent
phone snapshot taken at that spot: its own camera position, shot
scale, weather/light and person action, re-rendered whole from the
reference. No sticker paste. Acceptance (seq1207): whole-image
phone-snapshot feel; only visibly recomposed scene objects or
pasted-on-looking people fail it -- magnified detail does not.
People: East Asian appearance + everyday Chinese casual clothing,
may be softly blurred, group allowed, no clear front faces;
weather/light varies across the five.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from PIL import Image  # noqa: E402
from providers import AgnesProvider, CloudflareProvider, ModelScopeProvider  # noqa: E402
from fusion_v3 import HARD_RULES  # noqa: E402  (owner seq1303/1305)

HERE = os.path.dirname(os.path.abspath(__file__))
BASE = os.path.join(HERE, "test-output/cloudflare/clean_base.png")
OUT = os.path.join(HERE, "test-output/shots-v4")

COMMON = (
    "Use the reference image ONLY to identify this exact location and "
    "its existing buildings, structures, signs, objects and layout; do "
    "not invent elements from another place. Re-render the ENTIRE scene "
    "as a brand-new candid smartphone photo taken at this same spot from "
    "a different camera position, in different weather and light as "
    "described. Do NOT keep the reference camera angle, sky or lighting. "
    "The people described below, East Asian appearance with everyday "
    "Chinese casual clothing by default (owner seq1106), no clearly "
    "visible front face (back, side profile, bowed head or softly "
    "blurred), lit by the same light as the scene with a natural cast "
    "shadow and firm ground contact, correct perspective scale, "
    "phone-photo grain and color. Any sign text visible and in focus "
    "must match the reference exactly, never garbled; text may naturally "
    "be cropped, angled or softly out of focus depending on the shot. "
    "People vary every shot and group: elderly, student, cyclist, dog walker, friends chatting, delivery rider; NEVER default lone back-view backpack or adult holding child hand; feet on "
    "dry solid ground, never on/in water; original animals removed or "
    "replaced by a clearly different species/colour/pose/place. "
    "No watermark, no pasted-on look. "
) + HARD_RULES + (
    # Multi-appropriate form of seq1395 classes (Pickle seq1403):
    # the camera DOES move here, so no same-field-of-view rule;
    # but a visible fixed object must not be swapped for another
    # object, and no-sky close-ups must not invent sky.
    " Existing fixed objects visible in the new frame keep their "
    "identity and are never replace-in-place swapped for a "
    "different object (they may be cropped or out of frame from "
    "the new camera position); a close-up/no-sky location invents "
    "no sky, and foliage never becomes bare branches or fake sky."
)
# HARD_RULES: support physics / hands / matte props / weather
# linkage / semantic fit / text+geometry / thumbnail zones,
# absorbed once into software (owner seq1303/1305). Locked-only
# clauses (8)/(9) are NOT sent here (Pickle seq1403).

SHOTS = [
    ("1_wide_clear_morning",
     "SHOT 1, wide establishing photo: photographer stepped back and to "
     "the front-left, the whole scene in frame at a slight angle, clear "
     "blue morning sky with a few white clouds if sky is visible, crisp "
     "side-back sunlight. ONE elderly man in a flat cap, FAR LEFT, strong side profile, "
     "about 18% of frame height, walks "
     "naturally through the scene, long morning shadow."),
    ("2_medium_overcast_right45",
     "SHOT 2, medium shot from the right side at a 45-degree angle: "
     "soft overcast daylight, even diffuse light, muted colors. "
     "NO people: one large matte scene-fitting everyday item in the "
     "bright right foreground, resting flat on existing ground/floor/"
     "table, leaning on a solid wall/fixture, or hanging from an "
     "existing hook/fixture, soft contact shadow, same grey daylight; "
     "no natural empty support: add nothing, never invent foreground "
     "ground to place it."),
    ("3_close_low_golden",
     "SHOT 3, close low-angle shot: phone held low looking slightly up, "
     "golden-hour warm backlight with gentle lens flare. A woman in a long coat photographing the scene with her phone, NEAR RIGHT, strong side profile, "
     "about 35% of frame height, facing left toward "
     "the scene, the background softly blurred, warm rim light on her "
     "shoulders, long shadow stretching toward the camera."),
    ("4_frame_left_early",
     "SHOT 4, medium-wide shot framed with a natural foreground element "
     "already present in the scene on the left, clear early-morning "
     "light, cool shadows against warm sunlit surfaces. NO people "
     "and no added item: the place itself, crisp morning shadow, "
     "fresh transparent air, differentiated by camera position "
     "and light alone."),
    ("5_bluehour_tracking",
     "SHOT 5, medium-close tracking shot from the front-right at blue "
     "hour just after sunset: deep blue twilight sky if visible, any "
     "lights present in the scene glowing warm, phone night-photo look "
     "with slight grain and warm-cool color contrast. A student in a hoodie holding a book, CENTER-LEFT, strong side profile mid-stride, "
     "about 25% of frame height, face in profile, "
     "warm light spilling on their jacket, soft evening shadow."),
]

def run_one(engine, name, shot, base):
    t0 = time.time()
    prov = {"agnes": AgnesProvider, "cloudflare": CloudflareProvider}.get(
        engine, ModelScopeProvider)()
    img = prov.edit(base, COMMON + shot)
    os.makedirs(OUT, exist_ok=True)
    path = os.path.join(OUT, f"{engine}_{name}.jpg")
    img.save(path, quality=94)
    return {"engine": engine, "shot": name, "path": path,
            "size": img.size, "seconds": round(time.time() - t0, 1)}


def main():
    engine = sys.argv[1] if len(sys.argv) > 1 else "agnes"  # owner: ModelScope too slow, never default
    only = sys.argv[2] if len(sys.argv) > 2 else None
    base = Image.open(BASE).convert("RGB").resize((1600, 960),
                                                  Image.LANCZOS)
    shots = [s for s in SHOTS if not only or s[0].startswith(only)]
    results = []
    with ThreadPoolExecutor(max_workers=len(shots)) as ex:
        futs = []
        for name, shot in shots:
            futs.append(ex.submit(run_one, engine, name, shot, base))
            time.sleep(1.6)
        for f in futs:
            try:
                results.append(f.result())
            except Exception as e:  # noqa: BLE001
                results.append({"error": str(e)[:300]})
    print(json.dumps(results, ensure_ascii=False, indent=1))
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"meta_{engine}.json"), "w") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
