#!/usr/bin/env python3
"""photo-five error-class registry + gates (owner seq1303).

Every past failure becomes (a) a generation-time prompt constraint,
(b) an automatic gate where pixels can prove it, or (c) an explicit
manual-check item where they cannot. No per-image patching: fix the
class, redraw the slot. Auto gates are conservative -- they only
flag gross, measurable defects; subtle fusion quality stays manual
(owner seq1207/1237/1240: phone snapshot, not pixel-peeping, but
what should be sharp must not smear into one blob).
"""
import numpy as np
from PIL import Image

# Single source for the thumbnail-separation threshold (Pickle
# seq1334: app.py had 12.0, gate_group had 7.0). Calibrated
# 2026-12-25 on real outputs: obvious-difference group min pairwise
# 32x32 mean-abs-diff 28.8; old subtle group max 4.1 -> 12.0.
THUMB_MIN_PAIR_DIFF = 12.0

# id, class, prompt constraint (EN, appended to every generation),
# gate: auto function name or "manual"
ERROR_CLASSES = [
    ("sticker_paste", "贴片硬贴",
     "Never paste/cut-out look: added people/items are generated in "
     "scene with matching light, shadow, focus, grain and occlusion.",
     "manual:edge_glow_light_break"),
    ("vegetation_oil_smear", "植被油糊/纹理涂抹",
     "Foliage/bamboo/grass keep individual leaf/stem texture; never "
     "oil-paint smear, never blur what should be sharp into one blob.",
     "auto:texture_smear"),
    ("bright_green_lockback", "亮绿锁回暗天穿帮",
     "Vegetation colour/brightness follows the new sky: dusk/blue "
     "hour foliage darkens and cools, never daytime bright green.",
     "auto:bright_green_dark_frame"),
    ("frame_white_edge", "漏边/白边/蓝碎斑/相框边",
     "No picture-frame border, no white/dark edge line, no colour "
     "speckle patches; sky-to-canopy transition is continuous.",
     "auto:border_frame"),
    ("dark_edge_wedge", "黑楔边/深色边框",
     "Photo fills the frame edge to edge: no black wedge, "
     "triangle or dark border band along any edge; scene "
     "content continues to every edge.",
     "auto:dark_edge_band"),
    ("head_top_bitten", "头顶咬发/削平",
     "Heads complete and round, hair top intact, never merged into "
     "signs/foliage/background behind.",
     "manual:head_top"),
    ("sign_text_garbled", "招牌字糊/变形",
     "Any sign text stays character-for-character legible and "
     "unaltered; people/items never cover the main characters.",
     "manual:sign_legibility_zoom"),
    ("floating_no_support", "悬空无承托(保温杯跨管)",
     "Every added item/person rests on a flat real support surface "
     "with full base contact and contact shadow; never balanced "
     "across pipes, rims, rails or edges.",
     "manual:contact_occlusion"),
    ("oversaturated_dry_rain", "过饱和+雨后干地",
     "Added item colour saturation matches scene (no neon prop); "
     "after-rain means ground/subject visibly wet with reflections, "
     "not a wet prop on dry ground.",
     "auto:oversaturation"),
    ("subtle_no_difference", "变化不明显/缩略图雷同",
     "Five shots differ obviously at thumbnail size: full-step "
     "light-colour, dry/wet state, mutually exclusive large item/"
     "person position in bright area.",
     "auto:thumbnail_sameness"),
    ("hand_object_glue", "手亮瓶口粘连",
     "No lone partial hand holding/filling as differentiator; hands "
     "if present match scene light and fingers/junction are clean.",
     "manual:hand_junction"),
    ("semantic_forcing", "语义硬套",
     "Added item/person must fit this scene's function; if nothing "
     "fits, add nothing and vary light only. Never invent objects "
     "from another place.",
     "manual:semantic_fit"),
    ("aspect_stretch", "比例拉伸/小图硬拉油画",
     "Keep native aspect ratio; small bases are not upscaled into "
     "oil-paint smear; large sign characters stay legible.",
     "auto:aspect_distortion"),
    ("dark_crush", "暗部压成一坨",
     "Dusk/blue hour keeps shadow detail readable (foliage, "
     "clothing), not crushed black; lift shadows like a phone.",
     "auto:dark_crush"),
    ("front_face", "清晰正脸",
     "No clear front face: back/side/bowed/blurred only.",
     "manual:front_face"),
    ("recomposition", "底图重构图/主体变形",
     "Main subject, structures, signs, ground stay same place/shape; "
     "recognizably the same scene, nothing rearranged.",
     "manual:subject_outline_zoom"),
    ("fake_sky_indoor", "室内塞假天空",
     "Indoor/close-up with no sky: invent no sky; vary interior "
     "light colour and dry/wet feedback instead.",
     "manual:fake_sky"),
    ("foreground_object_deleted", "前景固定物被删/原地顶替",
     "Never delete, shrink or replace-in-place an existing "
     "foreground fixed object; added items only in empty space.",
     "auto:subject_block_collapse"),
    ("original_person_residual", "原人残留未清",
     "First remove every original person completely and rebuild "
     "the background; no residual face/body/clothes/shadow.",
     "auto:original_face_box_overlap"),
    ("new_people_foreground", "新人站最前景",
     "New people only at mid/far distance, never foreground or "
     "closest to camera, height at most 35% of frame.",
     "manual:new_people_distance"),
    ("viewpoint_zoom_out", "拉远景别/视场漂移",
     "Same field of view: never zoom out/in or shift framing; "
     "foliage never becomes bare branches or fake sky.",
     "auto:composition_drift"),
]

# No PROMPT_CONSTRAINTS export (Cue seq1336): the prompt block
# actually sent is fusion_v3.HARD_RULES (slimmed, length-capped);
# this registry is the class/gate source of truth.
MANUAL_CHECKLIST = [c[0] for c in ERROR_CLASSES if c[3].startswith("manual")]


def _arr(img):
    return np.asarray(img.convert("RGB")).astype(float)


def _lap_var(gray):
    lap = (-4 * gray[1:-1, 1:-1] + gray[:-2, 1:-1] + gray[2:, 1:-1]
           + gray[1:-1, :-2] + gray[1:-1, 2:])
    return float(lap.var())


def composition_metrics(img, base):
    """Gross composition drift + subject-block collapse (seq1395
    spring e2e, Cue seq1397 / Pickle seq1398 layering).

    Online, annotation-free, conservative: hits only mark
    needs_review, never hard-reject. Two layers:
    1. ORB + similarity-affine scale between base and slot (both
       normalised to the same frame): scale outside [0.70, 1.43]
       is a gross zoom-out/in. Calibrated on spring e2e: slot1
       (judged zoomed-out, bamboo->sticks) scale 0.633, the four
       accepted slots 0.763-1.000; cross-base dragon 0.933-0.995,
       museum 1.000 (seq1406). A rich-texture base with almost
       no matches left is low-confidence -> needs_review.
    2. Only when alignment is strong (median 4x4 block gradient
       correlation >= 0.5, i.e. the model kept the frame): one
       block collapsing far below the rest means a foreground
       subject was deleted/replaced there (slot4: block corr 0.08
       vs median 0.77, jar -> rain boots). Weak alignment (fog,
       blue hour, full redraw) makes this layer inapplicable
       rather than false-firing; layer 1 + manual checklist cover
       those. Hand-labelled anchors live in the regression test,
       never as an online dependency (Pickle seq1398).
    Returns (fails, metrics). Metrics are ALWAYS returned --
    scale/tx/ty/center_disp/good/base_features even on pass
    (Pickle seq1457 P0: passing slots used to discard the numbers,
    making threshold calibration / audit impossible offline).
    Fail strings keep the measured numbers as evidence.
    """
    metrics = {"base_size": list(base.size), "out_size": list(img.size)}
    try:
        import cv2
    except Exception:  # noqa: BLE001
        # Cue seq1408: inapplicable must be VISIBLE (needs_review),
        # never a silent pass.
        metrics["status"] = "inapplicable:cv2_unavailable"
        return ["composition_inapplicable:cv2_unavailable"], metrics
    # canonical frame from the base aspect, same for both images
    bw, bh = base.size
    W = 576
    H = max(64, round(W * bh / bw))
    def _grey(im):
        a = np.asarray(im.convert("RGB").resize((W, H), Image.LANCZOS))
        return cv2.cvtColor(a, cv2.COLOR_RGB2GRAY)
    bg, sg = _grey(base), _grey(img)
    orb = cv2.ORB_create(3000)
    kp1, d1 = orb.detectAndCompute(bg, None)
    kp2, d2 = orb.detectAndCompute(sg, None)
    if d1 is None or len(kp1) < 80:
        # feature-poor base: cannot judge, do not guess -- and do
        # not silently pass either (Cue seq1408): explicit
        # inapplicable -> needs_review, user can accept-override.
        metrics["base_features"] = 0 if kp1 is None else len(kp1)
        metrics["status"] = "inapplicable:base_features"
        return [f"composition_inapplicable:base_features="
                f"{metrics['base_features']}"], metrics
    metrics["base_features"] = len(kp1)
    metrics["slot_features"] = 0 if kp2 is None else len(kp2)
    if d2 is None or len(kp2) < 20:
        metrics["status"] = "drift:no_features_left"
        return ["composition_drift:no_features_left"], metrics
    good = []
    for pair in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2):
        if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance:
            good.append(pair[0])
    metrics["good"] = len(good)
    if len(good) < 25:
        metrics["status"] = "drift:low_match"
        return [f"composition_drift:low_match good={len(good)}"], metrics
    src = np.float32([kp1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kp2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    A, inl = cv2.estimateAffinePartial2D(
        src, dst, method=cv2.RANSAC, ransacReprojThreshold=5)
    metrics["inliers"] = 0 if inl is None else int(inl.sum())
    if A is None or inl is None or int(inl.sum()) < 10:
        metrics["status"] = "drift:no_affine"
        return [f"composition_drift:no_affine good={len(good)}"], metrics
    fails = []
    scale = float(np.sqrt(abs(np.linalg.det(A[:2, :2]))))
    metrics["scale"] = round(scale, 4)
    metrics["tx_W"] = round(float(A[0, 2] / W), 4)
    metrics["ty_H"] = round(float(A[1, 2] / H), 4)
    if scale < 0.70 or scale > 1.43:
        fails.append(
            f"viewpoint_zoom_out:scale={scale:.3f} good={len(good)} "
            f"inliers={int(inl.sum())}")
    # Moderate band (carousel seq1451-1457 calibration, NOT a
    # blind 0.90/0.92 scale cut): old five sets 2026-12-25 --
    # carousel bad 1/2/4 scale 0.891/0.837/0.904 disp
    # 0.059/0.104/0.119 good 699/569/709; accepted slots overlap
    # in scale alone (spring-e2e 0.763/0.832/0.887, locked-weather
    # slot4 0.854) but all with good<=424. Combo scale<0.92 +
    # disp>=0.05 + good>=500 (strong match evidence, so the
    # affine is trustworthy) catches carousel 1/2/4 with zero
    # hits on spring-e2e/spring-obvious/dragon/locked-weather/
    # locked-v2 accepted slots. Provisional, needs_review only;
    # metrics persist every slot so the band can be recalibrated
    # as samples accrue (Pickle seq1457: threshold last).
    # Translation (Cue seq1408): scale alone misses a pure frame
    # shift. Centre displacement of the affine map, each axis
    # normalised by its own frame dimension (Cue non-blocking
    # follow-up: /W alone over-weights vertical shift on portrait
    # frames and under-weights it on landscape). Zoom about centre
    # gives ~0, so this isolates shift. Measured 2026-12-25
    # cross-base (old /W norm): accepted slots spring <=0.123,
    # dragon <=0.013, museum <=0.028 -- per-axis norm only lowers
    # portrait values and raises landscape by at most W/H on the
    # vertical component (museum <=~0.05), still far under the
    # 0.18 threshold, which catches a >=~1/5-frame pure shift in
    # either axis on either orientation with margin.
    centre = np.array([W / 2, H / 2])
    delta = A[:2, :2] @ centre + A[:, 2] - centre
    disp = float(np.hypot(delta[0] / W, delta[1] / H))
    metrics["center_disp"] = round(disp, 4)
    if (0.70 <= scale < 0.92 and disp >= 0.05
            and len(good) >= 500):
        fails.append(
            f"viewpoint_moderate_drift:scale={scale:.3f} "
            f"center_disp={disp:.3f} good={len(good)}")
    if disp > 0.18:
        fails.append(
            f"viewpoint_shift:center_disp={disp:.3f} "
            f"tx/W={A[0, 2] / W:.3f} ty/H={A[1, 2] / H:.3f} "
            f"scale={scale:.3f} good={len(good)}")
    # layer 2: block collapse under strong alignment only
    warped = cv2.warpAffine(
        sg, cv2.invertAffineTransform(A), (W, H),
        flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    def _grad(g):
        g = g.astype(float)
        return np.hypot(np.gradient(g, axis=1), np.gradient(g, axis=0))
    bgr, wgr = _grad(bg), _grad(warped)
    corrs = []
    for r in range(4):
        for c in range(4):
            x = bgr[r * H // 4:(r + 1) * H // 4,
                    c * W // 4:(c + 1) * W // 4].ravel()
            y = wgr[r * H // 4:(r + 1) * H // 4,
                    c * W // 4:(c + 1) * W // 4].ravel()
            x, y = x - x.mean(), y - y.mean()
            den = float(np.sqrt((x @ x) * (y @ y)))
            corrs.append((float((x @ y) / den) if den else 0.0, r, c))
    med = float(np.median([v for v, _, _ in corrs]))
    worst, wr, wc = min(corrs)
    metrics["block_median_corr"] = round(med, 4)
    metrics["block_worst_corr"] = round(worst, 4)
    metrics["block_worst"] = f"r{wr + 1}c{wc + 1}"
    if med >= 0.5 and worst < 0.25 and worst < 0.35 * med:
        fails.append(
            f"foreground_object_deleted:block r{wr + 1}c{wc + 1} "
            f"corr={worst:.2f} median={med:.2f} scale={scale:.3f}")
    metrics["status"] = "fail" if fails else "pass"
    return fails, metrics


def composition_gate(img, base):
    """Back-compat wrapper: fail strings only."""
    return composition_metrics(img, base)[0]


def detect_face_boxes(img):
    """Frontal-face boxes normalised (x,y,w,h)/frame; [] if none/cv2 off."""
    try:
        import cv2
    except Exception:
        return []
    cascade = cv2.CascadeClassifier(
        cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if cascade.empty():
        return []
    # .15 fastest: Haar on a 2400px original per slot was a
    # multi-second CPU tax x5 parallel. Boxes are normalised,
    # so detecting at <=1280px long edge keeps coordinates.
    if max(img.size) > 1280:
        _sc = 1280 / max(img.size)
        img = img.resize((max(16, round(img.size[0] * _sc)),
                          max(16, round(img.size[1] * _sc))),
                         Image.LANCZOS)
    grey = cv2.cvtColor(np.asarray(img.convert("RGB")),
                        cv2.COLOR_RGB2GRAY)
    ms = max(24, int(img.size[1] * 0.03))
    faces = cascade.detectMultiScale(grey, 1.1, 8, minSize=(ms, ms))
    W, H = img.size
    return [(x / W, y / H, w / W, h / H) for x, y, w, h in faces]


def _iou(a, b):
    x0, y0 = max(a[0], b[0]), max(a[1], b[1])
    x1 = min(a[0] + a[2], b[0] + b[2])
    y1 = min(a[1] + a[3], b[1] + b[3])
    inter = max(0.0, x1 - x0) * max(0.0, y1 - y0)
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union else 0.0


def gate_slot(img, base=None, mode="locked", metrics_out=None,
              shot_name="", original=None, expected_long=1024,
              weather=None):
    """Return list of failed auto-gate ids (empty = pass).

    composition_gate is locked-only (Pickle seq1403): multi and
    merged (.38, camera moves per slot) deliberately change
    camera distance/angle, so scale drift there is the
    assignment, not a defect."""
    fails = []
    a = _arr(img)
    h, w = a.shape[:2]
    gray = a.mean(axis=2)
    # oversaturation: large share of near-max saturation pixels
    mx, mn = a.max(axis=2), a.min(axis=2)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    # whole-frame golden/blue light is legitimately saturated
    # (measured spring slot3 0.22, slot5 0.54); auto only catches
    # extreme neon, prop-level saturation stays manual.
    if float((sat > 0.85).mean()) > 0.70:
        fails.append("oversaturated_dry_rain")
    # dark crush: most of frame near black
    if float((gray < 18).mean()) > 0.55:
        fails.append("dark_crush")
    # bright-green lockback (seq1491): dark/dusk/blue frame but a
    # large share of daytime-bright saturated green = vegetation
    # pasted/locked back without relighting. Morning/overcast
    # bright green is legit, so only dark frames / dusk-blue shots.
    dark_shot = any(k in shot_name for k in ("dusk", "blue", "golden"))
    if dark_shot:
        r, g, bch = a[:, :, 0], a[:, :, 1], a[:, :, 2]
        bright_green = (g > 115) & (g > r + 28) & (g > bch + 18)
        share = float(bright_green.mean())
        if share > 0.06:
            fails.append(f"bright_green_lockback:share={share:.3f}")
    # original-person residual (seq1491): a frontal face in the
    # output overlapping an original face box (same place/size)
    # means the original person was not cleared. New mid/far
    # people sit elsewhere/smaller, so overlap is the signal.
    if original is not None:
        orig_boxes = detect_face_boxes(original)
        if orig_boxes:
            for ob in orig_boxes:
                for nb in detect_face_boxes(img):
                    if _iou(ob, nb) > 0.25:
                        fails.append(
                            "original_person_residual:"
                            f"iou={_iou(ob, nb):.2f}")
                        break
    # border frame / white edge: outer 3px ring far from inner ring
    ring = np.concatenate([a[:3].reshape(-1, 3), a[-3:].reshape(-1, 3),
                           a[:, :3].reshape(-1, 3), a[:, -3:].reshape(-1, 3)])
    inner = np.concatenate([a[8:11].reshape(-1, 3), a[-11:-8].reshape(-1, 3),
                            a[:, 8:11].reshape(-1, 3), a[:, -11:-8].reshape(-1, 3)])
    if abs(ring.mean() - inner.mean()) > 55:
        fails.append("frame_white_edge")
    # dark edge wedge (.55): a near-black band segment on
    # one side against a clearly brighter inner strip --
    # the extension-zone trapezoid traced as a black
    # wedge/frame (v54 plaza slot5, water slot5). Per-side
    # quarter segments, outer 3% band vs 7-13% inner
    # strip. Calibrated on all 30 v54 general-run slots +
    # 6 bases: hits plaza slot5 only, zero false positives
    # (night/foreground-occlusion edges stay under the
    # contrast bar). Flags needs_review only.
    _bw = max(2, int(w * 0.03))
    _bh = max(2, int(h * 0.03))
    def _wedge(band, inner_strip, vertical):
        hits = []
        for k in range(4):
            if vertical:
                b = band[k * h // 4:(k + 1) * h // 4]
                inn = inner_strip[k * h // 4:(k + 1) * h // 4]
            else:
                b = band[:, k * w // 4:(k + 1) * w // 4]
                inn = inner_strip[:, k * w // 4:(k + 1) * w // 4]
            if (float(b.mean()) < 40
                    and float((b < 35).mean()) > 0.8
                    and float(inn.mean()) > float(b.mean()) + 45):
                hits.append(k + 1)
        return hits
    _wedge_hits = []
    for _side, _band, _inner, _vert in (
            ("L", gray[:, :_bw],
             gray[:, int(w * 0.07):int(w * 0.13)], True),
            ("R", gray[:, -_bw:],
             gray[:, int(w * 0.87):int(w * 0.93)], True),
            ("T", gray[:_bh, :],
             gray[int(h * 0.07):int(h * 0.13), :], False),
            ("B", gray[-_bh:, :],
             gray[int(h * 0.87):int(h * 0.93), :], False)):
        for _k in _wedge(_band, _inner, _vert):
            _wedge_hits.append(f"{_side}{_k}")
    if _wedge_hits:
        fails.append("dark_edge_wedge:" + ",".join(_wedge_hits))
    # .56 wide black frame (Pickle seq1981): the v55 night
    # slot1 came back pillarboxed -- ~17% near-black columns
    # on BOTH sides. The quarter-segment test above compares
    # the outer 3% against a 7-13% inner strip, which is
    # itself inside the black band, so no contrast fires.
    # Measure the contiguous near-black run from each edge
    # instead. Calibrated on general six classes (30 slots)
    # + v55 rerun (20 slots) + 6 bases: target L=0.175
    # R=0.164; every other frame max single side 0.057
    # (legit foreground pillar) and no symmetric pair, so
    # both-sides >=6% (or one side >=14%) with a brighter
    # centre is zero-false-positive on the corpus.
    def _dark_run(profile_mean, profile_dark):
        n = 0
        for m, d in zip(profile_mean, profile_dark):
            if m < 40 and d > 0.8:
                n += 1
            else:
                break
        return n
    _col_m, _col_d = gray.mean(axis=0), (gray < 35).mean(axis=0)
    _row_m, _row_d = gray.mean(axis=1), (gray < 35).mean(axis=1)
    _runs = {
        "L": _dark_run(_col_m, _col_d) / max(w, 1),
        "R": _dark_run(_col_m[::-1], _col_d[::-1]) / max(w, 1),
        "T": _dark_run(_row_m, _row_d) / max(h, 1),
        "B": _dark_run(_row_m[::-1], _row_d[::-1]) / max(h, 1),
    }
    _centre = float(gray[int(h * 0.35):int(h * 0.65) or None,
                         int(w * 0.35):int(w * 0.65) or None].mean()) \
        if h > 4 and w > 4 else float(gray.mean())
    _wide = [f"{s}={_runs[s]:.2f}" for s in "LRTB"
             if _runs[s] >= 0.14]
    _pairs = [f"{a}{b}={_runs[a]:.2f}/{_runs[b]:.2f}"
              for a, b in (("L", "R"), ("T", "B"))
              if _runs[a] >= 0.06 and _runs[b] >= 0.06]
    if (_wide or _pairs) and _centre > 45 \
            and not _wedge_hits:
        fails.append("dark_edge_wedge:wide:" +
                     ",".join(_pairs + _wide))
    # .58 frame border / picture-in-picture (Pickle seq1993):
    # v57 lake slot1 inset rectangle with blurred dark border,
    # ski slot3 rounded black frame on all sides, lake slot4
    # uniform pillar, lake slot5 dark top bar. The dark-run
    # test above misses these (border not near-black enough /
    # blurred). Judge outer bands by mean + texture (laplacian)
    # vs centre. Calibrated on 56-frame corpus + v57 ten slots:
    # targets fire, corpus zero false positives (test_v58).
    _lap = np.abs(-4 * gray + np.roll(gray, 1, 0)
                  + np.roll(gray, -1, 0) + np.roll(gray, 1, 1)
                  + np.roll(gray, -1, 1))
    def _band(g, l):
        return float(g.mean()), float(l.mean())
    _bw15, _bh12 = max(2, int(w * 0.15)), max(2, int(h * 0.12))
    _L = _band(gray[:, :_bw15], _lap[:, :_bw15])
    _R = _band(gray[:, -_bw15:], _lap[:, -_bw15:])
    _T = _band(gray[:_bh12, :], _lap[:_bh12, :])
    _B = _band(gray[-_bh12:, :], _lap[-_bh12:, :])
    _C = _band(gray[int(h * .35):int(h * .65),
                    int(w * .35):int(w * .65)],
               _lap[int(h * .35):int(h * .65),
                    int(w * .35):int(w * .65)])
    _ch, _cw = max(2, int(h * 0.08)), max(2, int(w * 0.08))
    _corners = [float(gray[:_ch, :_cw].mean()),
                float(gray[:_ch, -_cw:].mean()),
                float(gray[-_ch:, :_cw].mean()),
                float(gray[-_ch:, -_cw:].mean())]
    _frame_hits = []
    if max(_corners) < 48 and _C[0] > max(_corners) + 25:
        _frame_hits.append("corners_dark")
    if (abs(_L[0] - _R[0]) < 10 and _L[0] < 60 and _R[0] < 60
            and _L[1] < 8 and _R[1] < 8
            and _C[1] > max(12.0, 2 * max(_L[1], _R[1]))):
        _frame_hits.append("sym_blur_sides")
    if _T[0] < 55 and _B[0] < 55 and _T[1] < 9 and _B[1] < 9:
        _frame_hits.append("top_bottom_dark")
    # top bar needs a straight full-width bottom edge too --
    # dark night/mountain sky bands alone false-fire (corpus
    # top_bar FPs: row-edge frac <=0.28; lake slot5 0.44)
    _rd = np.diff(gray, axis=0)
    _rprof = np.abs(_rd).mean(axis=1)
    _rfrac = (np.abs(_rd) > 15).mean(axis=1)
    _lo, _hi = int(h * 0.04), max(int(h * 0.22), int(h * 0.04) + 1)
    _ei = _lo + int(np.argmax(_rprof[_lo:_hi]))
    if (_T[0] < 48 and _T[1] < 7.5
            and _corners[0] < 55 and _corners[1] < 55
            and _rprof[_ei] >= 14 and _rfrac[_ei] >= 0.38):
        _frame_hits.append("top_bar")
    if min(_L[1], _R[1]) < 2.2 and _C[1] > 8:
        _frame_hits.append("uniform_pillar")
    if _frame_hits:
        fails.append("frame_border:" + ",".join(_frame_hits))
    # texture smear vs base (same-size comparison, conservative)
    if base is not None:
        b = _arr(base.resize((w, h), Image.LANCZOS))
        bv, iv = _lap_var(b.mean(axis=2)), _lap_var(gray)
        # low-light weathers naturally lose texture (hard5:
        # indoor dim/night false-fired); only judge smear
        # in daylight-class weathers
        if bv > 50 and iv < bv * 0.18 and weather not in (
                "night", "fog", "blue_hour", "dim_closing",
                "night_lamp", "night_rain", "night_fog",
                "night_clear", "night_warm", "day_rain"):
            fails.append("vegetation_oil_smear")
        # aspect distortion
        if abs((w / h) - (base.size[0] / base.size[1])) / (base.size[0] / base.size[1]) > 0.22:
            fails.append("aspect_stretch")
        # composition drift / subject-block collapse (seq1398,
        # locked only per seq1403); evidence numbers ride in the
        # fail strings.
        # low-res fallback (Pickle seq1453/1457): a degraded
        # engine returning FEWER pixels than intended (carousel
        # slot5: Cloudflare 368x480 < base 380x492) must surface
        # as needs_review explicitly, not silently done and not
        # left for low_match to catch by luck. Area ratio <0.95
        # tolerates rounding; user can accept-override.
        # Intended tier is the 1K cap (owner 2026-12-26 speed
        # first): Agnes outputs ~1152 long edge, Cloudflare
        # fallback <=1024, so for a big base the expectation is
        # capped at 1024 long edge -- otherwise every intended
        # 1K slot on a phone base flags needs_review. Small
        # bases keep expectation = base size, unchanged.
        # .36: CF intended output is 768 (speed), Agnes 1K;
        # caller passes the winning provider's expectation.
        _exp_s = min(1.0, expected_long / max(base.size))
        if w * h < 0.95 * (base.size[0] * _exp_s) * (base.size[1] * _exp_s):
            fails.append(
                f"low_res_fallback:out={w}x{h} "
                f"base={base.size[0]}x{base.size[1]}")
        if mode == "locked":
            _cf, _cm = composition_metrics(img, base)
            fails.extend(_cf)
            if metrics_out is not None:
                metrics_out.update(_cm)
        elif metrics_out is not None:
            metrics_out.update({"status": f"skipped:{mode}_mode",
                                "base_size": list(base.size),
                                "out_size": [w, h]})
    return fails


def gate_group(imgs):
    """Thumbnail sameness across the five (pairwise mean-colour)."""
    thumbs = [np.asarray(i.convert("RGB").resize((32, 32))).astype(float)
              for i in imgs]
    fails = []
    for i in range(len(thumbs)):
        for j in range(i + 1, len(thumbs)):
            if float(abs(thumbs[i] - thumbs[j]).mean()) < THUMB_MIN_PAIR_DIFF:
                fails.append(f"subtle_no_difference:{i+1}~{j+1}")
    return fails
