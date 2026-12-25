"""seq1575-1578 swarm: pre-generation scene checklist + post spec.

Deterministic local heuristics only (no extra model call): every base
gets a checklist that is injected into prompts and stored in meta;
acceptance spec per slot closes the loop after generation.
"""
SLOT_SPEC = [
    {"people": "woman", "zone": "far_left", "height_pct": [15, 20], "vehicle": "remove_or_recolour", "animal": "one_walking_left"},
    {"people": 0, "zone": "right_item", "height_pct": None, "vehicle": "different_type", "animal": "none"},
    {"people": "parent_child", "zone": "near_right", "height_pct": [30, 35], "vehicle": "move_position", "animal": "two_walking_right"},
    {"people": 0, "zone": "right_center_item", "height_pct": None, "vehicle": "remove", "animal": "one_far_walking"},
    {"people": "two", "zone": "center_left", "height_pct": [22, 28], "vehicle": "different_colour_angle", "animal": "three_walking_center"},
]
CHANGE_SET = {"people": "per-slot pool, originals removed",
  "animals": "five slots vary count/position, walking/swimming pose, clearly different species/colour, never original place or static pose",
  "vehicles": "per-instance: each original vehicle removed/recoloured/retyped/moved per slot vehicle field, never identical across five",
  "diversity": "five slots differ in people type, zone, height, vehicle treatment, weather; thumbnail pair diff gate"}
TIMEOUT_POLICY = {"agnes_hedge_s": 60, "agnes_timeout_s": 180,
                  "cloudflare_timeout_s": 120, "slot_soft_deadline_s": 240,
                  "on_429": "switch key/engine, no hard retry"}

def analyze(img):
    small = img.convert("RGB").resize((160, 160))
    px = list(small.getdata()); n = len(px)
    top = px[:160 * 40]; bot = px[160 * 110:]
    def frac(data, fn): return round(sum(1 for p in data if fn(p)) / max(1, len(data)), 3)
    sky = frac(top, lambda p: p[2] > p[0] + 18 or (max(p) - min(p) < 28 and sum(p) > 420))
    water = frac(bot, lambda p: p[2] > p[0] + 22 and p[1] > p[0] + 8)
    green = frac(px, lambda p: p[1] > p[0] + 18 and p[1] > p[2] + 10)
    bright = round(sum(sum(p) / 3 for p in px) / n / 255, 3)
    w, h = img.size
    scene = {"size": [w, h], "aspect": round(w / h, 3), "brightness": bright,
             "sky_fraction_top": sky, "water_like_bottom": water,
             "green_fraction": green,
             "has_sky": sky > 0.25, "water_risk": water > 0.18,
             "night_like": bright < 0.28, "portrait": h > w}
    checks = ["people pool woman/item/parent-child/item/two, back-man-near <=1",
              "person height <=35%, strong side profile, dry-ground landing",
              "original people/animals gone; animal clearly different",
              "five zones far-left/item-right/near-right/item/center-left"]
    if scene["water_risk"]: checks.append("WATER in lower frame: feet/item never on water")
    if not scene["has_sky"]: checks.append("no-sky/indoor: vary ambient light, invent no sky")
    if scene["night_like"]: checks.append("night base: keep readable, no black crush")
    scene["checklist"] = checks
    scene["slot_spec"] = SLOT_SPEC
    scene["change_set"] = CHANGE_SET
    scene["timeout_policy"] = TIMEOUT_POLICY
    return scene

def prompt_note(scene):
    bits = []
    if scene.get("water_risk"): bits.append("lower frame has water: landing zone must be dry bank/ground beside it, never on water")
    if not scene.get("has_sky"): bits.append("no visible sky: vary ambient light only, invent no sky")
    if scene.get("night_like"): bits.append("dark base: keep subject readable, no black crush")
    bits.append("animals: vary count and position across five, walking/swimming pose, never original place/static pose")
    bits.append("vehicles: change every original vehicle per-instance (remove/recolour/retype/move), never identical to base or other slots")
    return " SCENE CHECK: " + "; ".join(bits) + "."
