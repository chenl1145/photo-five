"""photo-five pipeline v3 (2026-12-25, Cue seq1011 review of seq1010:
1/3/4/5 foot contact shadow / ground-edge layering / slot5 softness not
5/5; v2 below): per-foot Gaussian contact shadow (strong core under each
shoe cluster + soft ambient, centre just below the sole so it is not
hidden behind the shoe), feet keep a margin below the ground-band top
(never hugging the step trim / ground edge), slot5 sharp and in focus
like the scene (no motion blur), dark shoe soles. Then v2:
EXIF-normalize -> mandatory original-people removal
(DETR detection + edit + re-detect; no detector = refuse, never ship with
original people silently kept) -> ground-band-aware anchors (subjects only
stand on the detected flat foreground ground, never on steps/signs/walls)
-> 5 concurrent crop edits -> silhouette extraction by diff (only the
subject silhouette + soft contact shadow is composited; the regenerated
crop background is never pasted, so no rectangular patch seam) -> subject
rescaled to planned perspective height, feet aligned to the ground anchor
-> extra-person gate -> local phone-photo finish inside silhouette only.

v1 flaws fixed: fixed anchors landed on stair risers/sign platform/pillars
(floating, clipping), rectangular mask paste-back left patch seams and a
fake ellipse shadow, clean_base was skipped without OpenCV so the original
crowd stayed, far subject was too small to see.
Degradations are labelled in job metadata, never silently passed.
"""
import io
import json
import os
import random
import threading
import time
import zipfile

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from providers import ProviderError, get_provider

WORK_LONG_EDGE = 1280
SLOT_TIMEOUT_S = 300
MAX_NET_RETRY = 2
MAX_QUALITY_REDRAW = 3

# (anchor_x, ground_t, type, pose, desc); ground_t 0 = far edge of the
# detected flat ground band, 1 = near/bottom edge. Height follows t so
# perspective is consistent; every feet point is inside the ground band.
SLOT_PLAN = [
    (0.21, 0.15, "person", "back",
     "a lone person seen from behind, standing still, looking at the scene, "
     "ordinary jacket and trousers, dark-soled shoes"),
    (0.37, 0.55, "person", "side",
     "a person in side profile walking past, head turned away from camera, "
     "ordinary casual clothes, dark-soled shoes"),
    (0.52, 0.35, "person", "backpack_back",
     "a person seen from behind wearing a travel backpack, standing "
     "still looking at the scene, ordinary casual clothes, dark-soled shoes"),
    (0.67, 0.75, "person", "head_down",
     "a person with head bowed looking down at their phone, face not "
     "visible, ordinary casual clothes, dark-soled shoes"),
    (0.79, 0.92, "person", "passing_close",
     "a person passing close by, back three-quarter view, face not "
     "visible, head upright with a complete natural rounded head and "
     "full hair outline (no hat, no cap, head not bowed or flattened), "
     "ordinary casual clothes, in the same focus and sharpness "
     "as the surrounding ground (not blurred, not soft-focus), "
     "dark-soled shoes"),
]

NEGATIVE = ("不要：正脸，眼睛直视，看镜头，摆拍，畸形的手和脸，畸形肢体，"
            "重构图，改动或增删既有物件，重复主体，新文字，新招牌，logo，"
            "乱码文字，电影感，HDR过度处理，过度锐化，高饱和，油画感，"
            "广告构图，8K超清，均匀假噪点，水印，站在台阶上，悬空，穿模，"
            "运动模糊，失焦，人物比背景软，白鞋与地面粘连，无接触影，"
            "头顶削平，头部残缺，帽子，帽檐，头与招牌文字粘连")


def build_crop_prompt(slot, height_frac):
    ground = ("both feet flat on the ground" if slot["subject_type"] == "person"
              else "its base flat on the ground")
    return (
        "Keep this photo crop exactly the same: same scene, buildings, "
        "objects, signs, text, lighting, weather and camera position. "
        f"Add exactly ONE new subject in the CENTER of this crop: "
        f"{slot['subject_desc']}. The subject is fully visible, not cropped "
        f"by any frame edge, about {int(height_frac * 100)}% of the crop "
        f"height, standing/resting on the flat paved ground surface in the "
        f"lower part of the crop, {ground}, with a soft natural contact "
        "shadow in the same light direction as the scene, in the same "
        "focus and sharpness as the surrounding ground. Never place the "
        "subject on steps, stairs, a wall, a sign, a railing or a pillar, "
        "and never floating. No visible front face, not looking at the "
        "camera, not posing. The head is complete with a natural rounded "
        "top-of-head and hair outline, clearly separated from any sign or "
        "text behind it, never cut off, flattened or merged into the "
        "background. Ordinary phone main-camera snapshot look, "
        "muted colors, distant detail naturally soft. Everything else must "
        "stay completely unchanged. " + NEGATIVE)


def detect_ground_top(img):
    """Fraction of height where the flat foreground ground band starts.

    Row texture = mean |vertical gradient| per row, smoothed. Staircases /
    sign walls / facades are high-texture; a paved plaza foreground is
    flat. Scan up from the bottom until texture stays high (the steps /
    wall above the ground). Museum base measured 2026-12-25: steps rows
    ~13-17, plaza rows ~4.6-5.1, boundary at 0.83 of height. Falls back
    to 0.80 when no clear band exists (labelled by caller via meta)."""
    grey = np.asarray(img.convert("L")).astype(np.float32)
    H = grey.shape[0]
    score = np.abs(np.diff(grey, axis=0)).mean(axis=1)
    k = max(5, H // 80)
    smooth = np.convolve(score, np.ones(k) / k, mode="same")
    bottom_ref = float(np.median(smooth[int(H * 0.93):]))
    thr = max(7.0, bottom_ref * 1.8)
    sustain = max(10, H // 40)
    y = H - sustain - 2
    while y > int(H * 0.35):
        if float(np.median(smooth[y:y + sustain])) > thr:
            gt = (y + sustain) / H
            return min(0.88, max(0.50, gt)), round(bottom_ref, 2), round(thr, 2)
        y -= max(2, H // 200)
    return 0.80, round(bottom_ref, 2), round(thr, 2)


def plan_slots(W, H, ground_top=0.80):
    slots = []
    for i, (ax, t_raw, stype, pose, desc) in enumerate(SLOT_PLAN, 1):
        # Keep feet clear of both edges of the ground band: t_raw=0.15 put
        # slot1's shoes right against the step edge (Cue seq1011), and
        # t_raw=0.92 leaves no room below the feet for a contact shadow.
        # Remap into [0.32, 0.86]; height/depth follow the remapped t so
        # perspective stays consistent with where the feet actually land.
        t = 0.32 + 0.54 * t_raw
        if stype == "person":
            hf = 0.23 + 0.25 * t          # >=23% of height: always visible
            wf = 0.34
        else:
            hf = 0.15 + 0.09 * t
            wf = 0.85
        h = int(H * hf * min(1.0, (W / H) / 1.33))
        w = int(h * wf)
        feet_y = int(H * (ground_top + (0.99 - ground_top) * t))
        x = int(W * ax - w / 2)
        x = max(int(W * 0.04), min(x, int(W * 0.96) - w))
        y = feet_y - h
        depth = "far" if t < 0.3 else ("mid" if t < 0.65 else "near")
        slots.append({
            "slot_id": i, "subject_type": stype, "pose_or_state": pose,
            "subject_desc": desc, "depth_layer": depth,
            "anchor_xy": [ax, round(feet_y / H, 4)],
            "ground_t": t, "feet_y_px": feet_y,
            "bbox_px": [x, y, w, h],
            "status": "queued", "retry_count": 0, "fail_reason": None,
            "seed": random.randint(1, 10 ** 9),
        })
    return slots


def detect_foreground_poles(img):
    """x-fractions of thin dark vertical poles (bollards / queue barriers)
    standing in the lower scene. A composited silhouette always paints
    OVER the base, so a subject whose feet land behind a pole line but
    whose body covers the pole reads as standing ON it (Pickle seq1012
    fig1/2, Cue seq1013). Museum base measured 2026-12-25: luminance<60
    sustained over rows 0.70-0.90H finds exactly the 5 bollards at
    x=0.196/0.378/0.549/0.728/0.887. Width cap rejects door frames/walls."""
    grey = np.asarray(img.convert("L")).astype(int)
    H, W = grey.shape
    col = (grey[int(H * 0.70):int(H * 0.90)] < 60).mean(axis=0)
    xs = np.where(col > 0.75)[0]
    poles, start, prev = [], None, None
    for x in list(xs) + [None]:
        if x is not None and start is not None and x - prev <= 5:
            prev = x
            continue
        if start is not None and prev - start + 1 <= max(6, int(W * 0.03)):
            poles.append(round(float((start + prev) / 2 / W), 4))
        start = prev = x
    return poles


def avoid_poles(slots, poles, W):
    """Move slot centres the minimum total distance so no body covers a
    pole. Candidates per slot: original centre and just-clear-of-pole
    positions; global search (<=5 slots) because greedy gap-centre
    assignment put slot1+2 in the same gap with overlapping masks
    (measured 2026-12-25). Bbox overlap up to 25% is allowed (silhouettes
    are narrower than bboxes and depths differ; prepare shrinks masks
    to disjoint). Edge centres are penalised (foreground structures
    live there). No feasible assignment -> slots keep place, labelled
    pole_conflict, never silently shipped."""
    if not poles:
        return slots
    import itertools
    info = []
    for s in slots:
        x, y, w, h = s["bbox_px"]
        half, cx = w / 2 / W, (x + w / 2) / W
        cands = {round(cx, 4)}
        for p in poles:
            cands.add(round(p - half - 0.02, 4))
            cands.add(round(p + half + 0.02, 4))
        ok = [c for c in cands
              if 0.04 + half <= c <= 0.96 - half
              and all(abs(c - p) > half + 0.015 for p in poles)]
        info.append((s, half, cx, ok or [cx]))
    best = None
    for combo in itertools.product(*[i[3] for i in info]):
        if any(abs(combo[a] - combo[b])
               <= (info[a][1] + info[b][1]) * 0.75
               for a in range(len(combo)) for b in range(a + 1, len(combo))):
            continue
        cost = sum(abs(combo[i] - info[i][2])
                   + (0.15 if combo[i] < 0.17 or combo[i] > 0.85 else 0)
                   for i in range(len(combo)))
        if best is None or cost < best[0]:
            best = (cost, combo)
    if best is None:
        for s in slots:
            s["pole_conflict"] = True
        return slots
    for (s, half, cx, _), ncx in zip(info, best[1]):
        if abs(ncx - cx) < 1e-9:
            continue
        x, y, w, h = s["bbox_px"]
        s["bbox_px"] = [int(ncx * W - w / 2), y, w, h]
        s["anchor_xy"] = [round(ncx, 4), s["anchor_xy"][1]]
        s["pole_avoid_shift"] = round(ncx - cx, 4)
    return slots


def slot_mask(W, H, slot):
    m = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(m)
    x, y, w, h = slot["bbox_px"]
    d.rounded_rectangle([x, y, x + w, y + h], radius=max(6, w // 5), fill=255)
    return np.asarray(m)


def dilate(mask, px):
    """Non-wrapping dilation (seq971: np.roll wrapped across edges)."""
    m = mask > 0
    for _ in range(px):
        p = np.pad(m, 1)
        m = (p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1]
             | p[1:-1, :-2] | p[1:-1, 2:])
    return m


def check_disjoint(masks, W, H):
    px = max(2, int(min(W, H) * 0.015))
    dil = [dilate(m, px) for m in masks]
    bad = []
    for i in range(len(dil)):
        for j in range(i + 1, len(dil)):
            if np.any(dil[i] & dil[j]):
                bad.append([i + 1, j + 1])
    return (not bad), bad


def composite(clean_base, gen, mask):
    """Hard paste-back inside mask only (feather strictly inside).
    Used for original-people removal boxes. Returns (out, outside_diff)."""
    W, H = clean_base.size
    if gen.size != (W, H):
        gen = gen.resize((W, H), Image.LANCZOS)
    ys, xs = np.where(mask > 0)
    x0, x1 = max(0, xs.min() - 8), min(W, xs.max() + 9)
    y0, y1 = max(0, ys.min() - 8), min(H, ys.max() + 9)
    m = mask[y0:y1, x0:x1]
    alpha = np.asarray(Image.fromarray(m).filter(
        ImageFilter.GaussianBlur(3))).astype(np.float32) / 255.0
    alpha[m == 0] = 0.0
    base = np.asarray(clean_base)[y0:y1, x0:x1].astype(np.float32)
    g = np.asarray(gen)[y0:y1, x0:x1].astype(np.float32)
    region = np.clip(np.round(alpha[..., None] * g
                              + (1 - alpha[..., None]) * base),
                     0, 255).astype(np.uint8)
    outside = m == 0
    diff = int(np.abs(region[outside].astype(int)
                      - base[outside].astype(int)).max()) \
        if outside.any() else 0
    out = clean_base.copy()
    out.paste(Image.fromarray(region), (x0, y0))
    return out, diff


# --- silhouette extraction -------------------------------------------------

def _label_components(mask):
    """8-connected component labelling via run-length union-find.
    Returns (labels int32 HxW with 0=background, areas dict label->px)."""
    H, W = mask.shape
    labels = np.zeros((H, W), np.int32)
    parent = [0]

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    prev_runs = []
    for y in range(H):
        row = mask[y]
        runs = []
        x = 0
        idx = np.flatnonzero(np.diff(np.concatenate(
            ([0], row.view(np.int8), [0]))))
        for s, e in zip(idx[0::2], idx[1::2]):
            parent.append(len(parent))
            lab = len(parent) - 1
            labels[y, s:e] = lab
            runs.append((s, e, lab))
            for ps, pe, plab in prev_runs:
                if ps - 1 < e and s - 1 < pe:
                    union(lab, plab)
        prev_runs = runs
    roots = np.array([find(i) for i in range(len(parent))], np.int32)
    remap = {r: i + 1 for i, r in enumerate(sorted(set(roots[1:])))}
    lut = np.zeros(len(parent), np.int32)
    for old, root in enumerate(roots):
        if old:
            lut[old] = remap[root]
    labels = lut[labels]
    counts = np.bincount(labels.ravel(), minlength=len(remap) + 1)
    areas = {i: int(counts[i]) for i in range(1, len(remap) + 1)}
    return labels, areas


_REMBG = {"session": None, "lock": threading.Lock(), "failed": False}


def _rembg_alpha(gen_img):
    """Person silhouette via rembg u2net_human_seg (local, free).
    Real-tested 2026-12-25 on klein crop: whole person incl. legs
    against stair texture, where diff-threshold (background re-render
    diff>30 on 37% of crop) and GrabCut (lost khaki legs) both failed.
    Returns alpha uint8 or None when unavailable."""
    if _REMBG["failed"]:
        return None
    try:
        with _REMBG["lock"]:
            if _REMBG["session"] is None:
                from rembg import new_session
                _REMBG["session"] = new_session("u2net_human_seg")
        from rembg import remove
        # inference outside the lock: 5 slots run concurrently and the
        # serial lock was the 50s bottleneck (Pickle seq1012)
        out = remove(gen_img.convert("RGB"), session=_REMBG["session"])
        return np.asarray(out)[:, :, 3]
    except Exception:
        _REMBG["failed"] = True
        return None


def extract_subject(base_crop, gen_crop, subject_type="person"):
    """Diff-based subject silhouette. Colour-corrects the generated crop
    by the median background shift first (kills colour-temperature seam),
    thresholds the diff, keeps the central subject components, fills small
    interior holes, erodes 1px + feathers. Returns (gen_corrected,
    alpha uint8 HxW, stats dict). The crop background is never composited,
    so there is no rectangular patch to seam."""
    if gen_crop.size != base_crop.size:
        gen_crop = gen_crop.resize(base_crop.size, Image.LANCZOS)
    base = np.asarray(base_crop).astype(np.float32)
    gen = np.asarray(gen_crop).astype(np.float32)
    diff0 = np.abs(gen - base).max(axis=2)
    bg = diff0 < 12
    if bg.sum() > 500:
        shift = np.median((gen - base)[bg], axis=0)
        gen = np.clip(gen - shift, 0, 255)
    else:
        shift = np.zeros(3)
    if subject_type == "person":
        ra = _rembg_alpha(Image.fromarray(
            np.clip(np.round(gen), 0, 255).astype(np.uint8)))
        if ra is not None and (ra > 128).mean() > 0.005:
            keep = ra > 128
            # keep largest component only (drop stray blobs)
            labels, areas = _label_components(keep)
            if areas:
                largest = max(areas, key=areas.get)
                keep = labels == largest
            H, W = keep.shape
            ys, xs = np.where(keep)
            bbox = [int(xs.min()), int(ys.min()),
                    int(xs.max()) + 1, int(ys.max()) + 1]
            # head check: top 7% of silhouette should be head-width
            # (~0.3-0.5 of bbox), not shoulder-width (~0.9 = headless,
            # real failure slots3/5 2026-12-25)
            bh_px = bbox[3] - bbox[1]
            top = keep[bbox[1]:bbox[1] + max(3, int(bh_px * 0.07)),
                       bbox[0]:bbox[2]]
            head_w = float(top.sum(axis=1).mean()) / max(1, bbox[2] - bbox[0])
            alpha = np.where(keep, ra, 0).astype(np.uint8)
            alpha = np.asarray(Image.fromarray(alpha).filter(
                ImageFilter.GaussianBlur(1.2)))
            stats = {
                "bbox": bbox,
                "bbox_h_frac": round((bbox[3] - bbox[1]) / H, 3),
                "bbox_w_frac": round((bbox[2] - bbox[0]) / W, 3),
                "area_frac": round(float(keep.mean()), 4),
                "center_x_frac": round(
                    float((bbox[0] + bbox[2]) / 2 / W), 3),
                "touches_edge": bool(bbox[0] <= 2 or bbox[2] >= W - 2
                                     or bbox[1] <= 2 or bbox[3] >= H - 2),
                "color_shift": [round(float(v), 1) for v in shift],
                "extractor": "rembg-u2net_human_seg",
                "head_width_frac": round(head_w, 3),
            }
            gen_img = Image.fromarray(
                np.clip(np.round(gen), 0, 255).astype(np.uint8))
            return gen_img, alpha, stats
    diff = np.abs(gen - base).max(axis=2)
    mask = Image.fromarray(((diff > 30) * 255).astype(np.uint8))
    mask = mask.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))
    mask = mask.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    m = np.asarray(mask) > 0
    H, W = m.shape
    labels, areas = _label_components(m)
    if not areas:
        return None, None, {"reason": "empty_diff_mask"}
    largest = max(areas, key=areas.get)
    keep = np.zeros_like(m)
    for lab, area in areas.items():
        if area < max(150, 0.03 * areas[largest]):
            continue
        ys, xs = np.where(labels == lab)
        cx, cy = xs.mean() / W, ys.mean() / H
        if lab == largest or (0.18 < cx < 0.82 and 0.05 < cy < 0.97):
            keep |= labels == lab
    # fill small interior holes (clothing close to background colour)
    inv_labels, inv_areas = _label_components(~keep)
    border = set(np.unique(np.concatenate(
        [inv_labels[0], inv_labels[-1], inv_labels[:, 0], inv_labels[:, -1]])))
    for lab, area in inv_areas.items():
        if lab not in border and area < 0.02 * H * W:
            keep |= inv_labels == lab
    ys, xs = np.where(keep)
    if len(xs) == 0:
        return None, None, {"reason": "no_central_component"}
    bbox = [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
    alpha_img = Image.fromarray((keep * 255).astype(np.uint8))
    alpha_img = alpha_img.filter(ImageFilter.MinFilter(3))  # erode fringe
    alpha_img = alpha_img.filter(ImageFilter.GaussianBlur(1.6))
    alpha = np.asarray(alpha_img)
    stats = {
        "bbox": bbox,
        "bbox_h_frac": round((bbox[3] - bbox[1]) / H, 3),
        "bbox_w_frac": round((bbox[2] - bbox[0]) / W, 3),
        "area_frac": round(float(keep.mean()), 4),
        "center_x_frac": round(float((bbox[0] + bbox[2]) / 2 / W), 3),
        "touches_edge": bool(bbox[0] <= 2 or bbox[2] >= W - 2
                             or bbox[1] <= 2 or bbox[3] >= H - 2),
        "color_shift": [round(float(s), 1) for s in shift],
    }
    gen_img = Image.fromarray(np.clip(np.round(gen), 0, 255).astype(np.uint8))
    return gen_img, alpha, stats


def composite_subject(clean_base, gen_crop, alpha, crop_box, slot):
    """Paste only the extracted silhouette, rescaled to the planned
    perspective height and feet-aligned to the ground anchor, over a soft
    contact shadow. Returns (out_img, outside_diff, placed_bbox)."""
    W, H = clean_base.size
    bx, by, bw, bh = slot["bbox_px"]
    ys, xs = np.where(alpha > 8)
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    layer = Image.merge("RGBA", (*gen_crop.split(),
                                 Image.fromarray(alpha))).crop((x0, y0, x1, y1))
    scale = bh / max(1, y1 - y0)
    nw = max(8, int(round((x1 - x0) * scale)))
    nw = min(nw, int(W * 0.30))
    layer = layer.resize((nw, bh), Image.LANCZOS)
    # Sharpness match (Pickle seq1012 / Cue seq1013: slot5 person softer
    # than the scene): mild unsharp on RGB, blended only where alpha is
    # solid so no halo from the generated background outside the edge.
    _rgb = layer.convert("RGB")
    _sharp = _rgb.filter(ImageFilter.UnsharpMask(
        radius=1.8, percent=65, threshold=2))
    _a = np.asarray(layer.split()[3])
    _blend = np.clip((_a.astype(np.float32) - 160) / 80, 0, 1)[..., None]
    _mixed = (np.asarray(_sharp).astype(np.float32) * _blend
              + np.asarray(_rgb).astype(np.float32) * (1 - _blend))
    layer = Image.merge("RGBA", (*Image.fromarray(
        np.clip(np.round(_mixed), 0, 255).astype(np.uint8)).split(),
        layer.split()[3]))
    cx = bx + bw // 2
    px = max(0, min(cx - nw // 2, W - nw))
    py = slot["feet_y_px"] - bh
    out = clean_base.convert("RGB").copy()
    # Two-tier contact shadow (Cue seq1011: the old single whole-width
    # ellipse peaked at ~18% darkening, half of it hidden under the
    # shoes, so 1/3/4/5 read as floating / white shoes merged into pale
    # paving). Tier 1: a tight dark core under each actual foot cluster
    # (from the silhouette's bottom rows), centred just below the sole
    # line so it is visible in front of the shoe and separates it from
    # light ground. Tier 2: a wider, softer ambient pool. Neither is a
    # solid fake ellipse: both are blurred and capped below 50%.
    feet_y = slot["feet_y_px"]
    layer_alpha = np.asarray(layer.split()[3])
    foot_rows = layer_alpha[int(bh * 0.94):, :]
    col_has_foot = (foot_rows > 40).any(axis=0)
    clusters, start = [], None
    for cx_i, has in enumerate(list(col_has_foot) + [False]):
        if has and start is None:
            start = cx_i
        elif not has and start is not None:
            if cx_i - start >= 3:
                clusters.append((start, cx_i))
            start = None
    if not clusters:  # silhouette bottom empty: fall back to centre third
        clusters = [(nw // 3, 2 * nw // 3)]
    shadow = Image.new("L", (W, H), 0)
    sd = ImageDraw.Draw(shadow)
    amb_h = max(10, int(bh * 0.07))
    sd.ellipse([px - int(nw * 0.18), feet_y - amb_h // 3,
                px + nw + int(nw * 0.18), feet_y + amb_h * 2 // 3],
               fill=70)
    shadow = shadow.filter(ImageFilter.GaussianBlur(max(4, bh * 0.025)))
    core = Image.new("L", (W, H), 0)
    cd = ImageDraw.Draw(core)
    core_h = max(6, int(bh * 0.035))
    for c0, c1 in clusters:
        cw = c1 - c0
        cd.ellipse([px + c0 - int(cw * 0.45), feet_y - core_h // 3,
                    px + c1 + int(cw * 0.45), feet_y + core_h * 2 // 3],
                   fill=200)
    core = core.filter(ImageFilter.GaussianBlur(max(2, bh * 0.008)))
    sh_alpha = np.clip(
        np.asarray(shadow).astype(np.float32) / 255.0 * 0.55
        + np.asarray(core).astype(np.float32) / 255.0 * 0.55,
        0, 0.48)
    shadow = Image.fromarray(
        np.clip(sh_alpha / 0.48 * 255, 0, 255).astype(np.uint8))
    arr = np.asarray(out).astype(np.float32)
    arr *= (1 - sh_alpha[..., None])
    out = Image.fromarray(np.clip(np.round(arr), 0, 255).astype(np.uint8))
    out.paste(layer, (px, py), layer)
    # verify: outside silhouette+shadow the clean base is untouched
    allowed = np.asarray(shadow) > 0
    la = np.zeros((H, W), np.uint8)
    la[py:py + bh, px:px + nw] = np.asarray(layer.split()[3])
    allowed |= la > 0
    d = np.abs(np.asarray(out).astype(int)
               - np.asarray(clean_base).astype(int)).max(axis=2)
    outside_diff = int(d[~allowed].max()) if (~allowed).any() else 0
    return out, outside_diff, [px, py, nw, bh], la


def silhouette_quality(gen_img, alpha):
    """Foot completeness + sharpness stats (Pickle seq1012: slot5 toe
    clipped by matting and person softer than scene must redraw, not
    ship). Gross-failure gate only: subtle softness is recorded in meta
    for reviewers, thresholds calibrated on seq1010 finished frames
    (gradient mean inside silhouette 11.2-15.9; slot5 lowest)."""
    ys, xs = np.where(alpha > 8)
    if len(xs) == 0:
        return {"foot_width_frac": 0.0, "sharpness_grad": 0.0}
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    bw, bh = x1 - x0, y1 - y0
    foot = alpha[y1 - max(2, int(bh * 0.03)):y1, x0:x1] > 40
    foot_w = float((foot.any(axis=0)).mean()) if bw else 0.0
    grey = np.asarray(gen_img.convert("L")).astype(np.float32)
    mask = alpha > 200
    er = mask.copy()
    for dy, dx in ((2, 0), (-2, 0), (0, 2), (0, -2)):
        er &= np.roll(mask, (dy, dx), (0, 1))
    grad = np.zeros_like(grey)
    grad[:, :-1] += np.abs(np.diff(grey, axis=1))
    grad[:-1, :] += np.abs(np.diff(grey, axis=0))
    sharp = float(grad[er].mean()) if er.any() else 0.0
    head_zone = alpha[y0:y0 + max(3, int(bh * 0.16)), x0:x1] > 128
    cols = np.where(head_zone.any(axis=0))[0]
    if len(cols):
        tops = np.array([np.argmax(head_zone[:, c]) for c in cols])
        head_flat = float((tops <= max(2, bh * 0.01)).mean())
    else:
        head_flat = 0.0
    return {"foot_width_frac": round(foot_w, 3),
            "sharpness_grad": round(sharp, 2),
            "head_top_flat_frac": round(head_flat, 3)}


def phone_finish(img, alpha_full, seed):
    """Phone-photo finish INSIDE the silhouette only: luminance-dependent
    grain + slight desaturation. Outside pixels stay exact."""
    rng = np.random.default_rng(seed)
    mask = alpha_full > 100
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return img
    x0, x1, y0, y1 = xs.min(), xs.max() + 1, ys.min(), ys.max() + 1
    arr = np.asarray(img)[y0:y1, x0:x1].astype(np.float32)
    inside = mask[y0:y1, x0:x1][..., None]
    lum = arr.mean(axis=2, keepdims=True) / 255.0
    sigma = 1.2 + 4.5 * (1 - lum) ** 1.5
    noise = rng.normal(0, 1, arr.shape[:2])[..., None] * sigma
    arr = np.where(inside, arr + noise, arr)
    grey = arr.mean(axis=2, keepdims=True)
    arr = np.where(inside, grey + (arr - grey) * 0.94, arr)
    out = img.copy()
    out.paste(Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)), (x0, y0))
    return out


def face_gate(img, slot=None):
    """('pass'|'fail'|'skipped', detail). cv2 Haar in the head zone when
    available; otherwise labelled skipped, never silently passed."""
    try:
        import cv2
    except Exception:
        return "skipped", "opencv not installed in this python"
    try:
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        profile = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_profileface.xml")
        if cascade.empty():
            return "skipped", "haar cascade failed to load"
        arr = np.asarray(img)
        grey = cv2.cvtColor(arr, cv2.COLOR_RGB2GRAY)
        ms = max(36, int(img.size[1] * 0.04))
        faces = list(cascade.detectMultiScale(grey, 1.1, 6,
                                              minSize=(ms, ms)))
        if not profile.empty():
            faces += list(profile.detectMultiScale(grey, 1.1, 6,
                                                   minSize=(ms, ms)))
        hits = []
        for (fx, fy, fw, fh) in faces:
            if slot and slot.get("subject_type") == "person":
                bx, by, bw, bh = slot["bbox_px"]
                if not (bx - bw * 0.3 < fx + fw / 2 < bx + bw * 1.3
                        and (fy + fh / 2 - by) / max(1, bh) <= 0.35):
                    continue
            hits.append([int(fx), int(fy), int(fw), int(fh)])
        if hits:
            return "fail", f"frontal face in head zone: {hits}"
        return "pass", "no frontal face in head zone"
    except Exception as e:
        return "skipped", f"face detector error: {e}"


def cluster_boxes(boxes, W, H):
    """Merge overlapping/near person boxes (DETR has no NMS) into clusters.
    Returns list of clusters, each a list of (x0,y0,x1,y1,score)."""
    filt = []
    for (x0, y0, x1, y1, score) in boxes:
        if x1 - x0 < 6 or not (0.015 * H <= y1 - y0 <= 0.65 * H):
            continue
        filt.append((max(0, x0), max(0, y0), min(W, x1), min(H, y1), score))
    clusters = []
    for b in sorted(filt):
        placed = False
        for cl in clusters:
            for o in cl:
                if (b[0] - 14 < o[2] and o[0] - 14 < b[2]
                        and b[1] - 14 < o[3] and o[1] - 14 < b[3]):
                    cl.append(b)
                    placed = True
                    break
            if placed:
                break
        if not placed:
            clusters.append([b])
    return clusters


class Job:
    def __init__(self, job_id, workdir, provider_name=None):
        self.id = job_id
        self.dir = workdir
        os.makedirs(workdir, exist_ok=True)
        self.provider = get_provider(provider_name)
        self.pool = [self.provider]
        for cand in ("agnes", "cloudflare", "modelscope", "siliconflow"):  # Agnes first, ModelScope never preferred (owner 2026-12-25)
            if self.provider.name != cand:
                p = get_provider(cand)
                if p.available():
                    self.pool.append(p)
        if self.provider.name != "aihorde" and \
                os.environ.get("PHOTO_FIVE_ALLOW_HORDE") == "1":
            self.pool.append(get_provider("aihorde"))
        if self.provider.name != "mock" and \
                os.environ.get("PHOTO_FIVE_ALLOW_MOCK") == "1":
            self.pool.append(get_provider("mock"))
        self.lock = threading.Lock()
        self.slot_locks = [threading.Lock() for _ in range(5)]
        self.cancel_event = threading.Event()
        self.dead_providers = set()
        self.meta = {"job_id": job_id, "provider": self.provider.name,
                     "provider_label": self.provider.label,
                     "pipeline": "v2-ground-silhouette",
                     "created": time.time(), "slots": [], "notes": []}
        self.clean_base = None
        self.work_base = None
        self.masks = []
        self.t0 = None
        self.first_image_ms = None

    def _save_meta(self):
        tmp = os.path.join(self.dir, "meta.json.tmp")
        with open(tmp, "w") as f:
            json.dump(self.meta, f, ensure_ascii=False, indent=1, default=str)
        os.replace(tmp, os.path.join(self.dir, "meta.json"))

    def cancel(self):
        self.cancel_event.set()
        self.meta["cancelled"] = True
        self._save_meta()

    def _detector(self):
        if self.provider.name == "mock":
            return None  # offline self-test must stay offline
        for p in self.pool:
            if hasattr(p, "detect_persons") and p.available():
                return p
        cf = get_provider("cloudflare")
        return cf if cf.available() else None

    def _detect(self, img):
        det = self._detector()
        if det is not None:
            return det.detect_persons(img), "cloudflare-detr"
        try:
            import cv2
            hog = cv2.HOGDescriptor()
            hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
            rects, _ = hog.detectMultiScale(np.asarray(img), winStride=(8, 8),
                                            padding=(8, 8), scale=1.05)
            return ([(int(x), int(y), int(x + w), int(y + h), 0.9)
                     for (x, y, w, h) in rects], "opencv-hog")
        except Exception:
            return None, None

    def _remove_people(self, img):
        """Mandatory clean_base: detect -> edit-remove per cluster ->
        re-detect, up to 2 passes. No detector + real provider = refuse
        (seq985: never ship with original people kept and claim removed)."""
        W, H = img.size
        boxes, how = self._detect(img)
        if boxes is None:
            if self.provider.name == "mock":
                self.meta["notes"].append(
                    "mock run: no person detector, clean_base = orig "
                    "(labelled, not a real removal)")
                return img, "skipped_mock_no_detector"
            raise ProviderError(
                "no person detector available (Cloudflare token / OpenCV): "
                "refusing to generate with original people kept")
        self.meta["detector"] = how
        clusters = cluster_boxes(boxes, W, H)
        if not clusters:
            return img, "no_people_detected"
        editor = self._detector() or self.provider
        cur = img
        total_boxes = 0
        for attempt in range(2):
            for cl in clusters:
                total_boxes += len(cl)
                ux0 = min(b[0] for b in cl); uy0 = min(b[1] for b in cl)
                ux1 = max(b[2] for b in cl); uy1 = max(b[3] for b in cl)
                pad_x = max(140, int((ux1 - ux0) * 0.9))
                pad_y = max(100, int((uy1 - uy0) * 1.1))
                cx0, cy0 = max(0, ux0 - pad_x), max(0, uy0 - pad_y)
                cx1, cy1 = min(W, ux1 + pad_x), min(H, uy1 + pad_y)
                crop = cur.crop((cx0, cy0, cx1, cy1))
                gen = self._call_provider(
                    self._work_size(crop),
                    "Remove ALL people from this photo crop and fill in the "
                    "background naturally (same wall, platform, ground, "
                    "signs and text). Keep everything else exactly the "
                    "same. No new people, no new text, no new objects.",
                    None, provider=editor)
                if gen.size != crop.size:
                    gen = gen.resize(crop.size, Image.LANCZOS)
                mask = np.zeros((cy1 - cy0, cx1 - cx0), np.uint8)
                for (x0, y0, x1, y1, _s) in cl:
                    bw, bh = x1 - x0, y1 - y0
                    ex0 = max(0, int(x0 - bw * 0.35) - cx0)
                    ey0 = max(0, int(y0 - bh * 0.30) - cy0)
                    ex1 = min(cx1 - cx0, int(x1 + bw * 0.35) - cx0)
                    ey1 = min(cy1 - cy0, int(y1 + bh * 0.20) - cy0)
                    mask[ey0:ey1, ex0:ex1] = 255
                cleaned_crop, _ = composite(crop, gen, mask)
                cur = cur.copy()
                cur.paste(cleaned_crop, (cx0, cy0))
            boxes2, _ = self._detect(cur)
            clusters = cluster_boxes(boxes2 or [], W, H)
            self.meta[f"clean_pass{attempt + 1}_remaining_clusters"] = \
                len(clusters)
            if not clusters:
                break
        remaining_large = [cl for cl in clusters
                           if max(b[3] - b[1] for b in cl) > 0.08 * H]
        if remaining_large:
            raise ProviderError(
                f"original people still detected after 2 removal passes "
                f"({len(remaining_large)} large clusters); refusing to ship")
        if clusters:
            self.meta["notes"].append(
                f"{len(clusters)} tiny person clusters still detected after "
                "removal (possible statues/false positives), labelled")
        return cur, f"removed_clusters_boxes_{total_boxes}"

    def prepare(self, raw_bytes):
        img = Image.open(io.BytesIO(raw_bytes))
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.save(os.path.join(self.dir, "orig.jpg"), quality=88)
        try:  # .35: pre-.34 orig.png duplicate residue
            os.remove(os.path.join(self.dir, "orig.png"))
        except OSError:
            pass
        self.meta["orig_size"] = list(img.size)
        t = time.time()
        self.clean_base, how = self._remove_people(img)
        self.meta["clean_base"] = how
        self.meta["clean_base_ms"] = int((time.time() - t) * 1000)
        self.clean_base.save(os.path.join(self.dir, "clean_base.png"),
                             compress_level=1)
        self.work_base = self._work_size(self.clean_base)
        self.meta["work_size"] = list(self.work_base.size)
        t = time.time()
        W, H = self.clean_base.size
        gt, bottom_ref, thr = detect_ground_top(self.clean_base)
        self.meta["ground_top_frac"] = round(gt, 3)
        self.meta["ground_texture"] = {"bottom_ref": bottom_ref, "thr": thr}
        poles = detect_foreground_poles(self.clean_base)
        self.meta["foreground_poles_x"] = poles
        self.meta["slots"] = avoid_poles(plan_slots(W, H, gt), poles, W)
        for _ in range(8):
            self.masks = [slot_mask(W, H, s) for s in self.meta["slots"]]
            ok, bad = check_disjoint(self.masks, W, H)
            if ok:
                break
            for a, b in bad:
                for i in (a - 1, b - 1):
                    x, y, w, h = self.meta["slots"][i]["bbox_px"]
                    nw = max(24, int(w * 0.85))
                    self.meta["slots"][i]["bbox_px"] = \
                        [x + (w - nw) // 2, y, nw, h]
        self.meta["masks_disjoint"] = ok
        if not ok:
            raise ProviderError(
                f"anchor masks overlap after shrink: {bad}; refusing")
        self.meta["plan_masks_ms"] = int((time.time() - t) * 1000)
        self._save_meta()
        return self.meta

    def _work_size(self, img):
        W, H = img.size
        scale = min(1.0, WORK_LONG_EDGE / max(W, H))
        if scale >= 1.0:
            return img.copy()
        nw = max(16, int(W * scale) // 16 * 16)
        nh = max(16, int(H * scale) // 16 * 16)
        return img.resize((nw, nh), Image.LANCZOS)

    _quota_lock = threading.Lock()

    def _bump_quota(self, provider_name):
        import datetime
        qpath = os.path.join(os.path.dirname(os.path.abspath(self.dir)),
                             "quota.json")
        today = datetime.date.today().isoformat()
        with Job._quota_lock:
            try:
                q = json.load(open(qpath)) if os.path.exists(qpath) else {}
                if not isinstance(q, dict):
                    q = {}
            except Exception:
                q = {}
            q.setdefault(today, {})[provider_name] = \
                q.setdefault(today, {}).get(provider_name, 0) + 1
            tmp = qpath + ".tmp"
            with open(tmp, "w") as f:
                json.dump(q, f)
            os.replace(tmp, qpath)
        self.meta["quota_today"] = q.get(today, {})

    def _call_provider(self, work_img, prompt, slot, provider=None):
        prov = provider or self.provider
        try:
            out = prov.edit(work_img, prompt, seed=(slot or {}).get("seed"),
                            slot=slot)
        except TypeError:
            out = prov.edit(work_img, prompt, seed=(slot or {}).get("seed"))
        with self.lock:
            self._bump_quota(prov.name)
        return out

    def _extra_person_gate(self, img, slot):
        """DETR on the finished frame: exactly the planned subject may be
        a large person; extras (model added a crowd / original kept) fail
        the slot for redraw. Missing the planned back-view person is
        logged, not failed (silhouette presence already proven)."""
        det = self._detector()
        if det is None or self.provider.name == "mock":
            return "skipped", "no detector"
        try:
            boxes = det.detect_persons(img)
        except Exception as e:
            return "skipped", f"detector error: {e}"
        W, H = img.size
        large = [b for b in boxes if b[3] - b[1] > 0.14 * H]
        bx, by, bw, bh = slot["bbox_px"]
        extras, planned = [], 0
        for (x0, y0, x1, y1, s) in large:
            cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
            if bx - bw * 0.6 < cx < bx + bw * 1.6 and \
                    by - bh * 0.3 < cy < by + bh * 1.15:
                planned += 1
            else:
                extras.append([x0, y0, x1, y1, s])
        slot["detr_large_persons"] = len(large)
        slot["detr_planned_hits"] = planned
        if extras:
            # near-duplicate boxes of one extra person count once-ish;
            # any extra cluster is a fail
            return "fail", f"extra large persons: {extras[:4]}"
        return "pass", f"large={len(large)} planned_hits={planned}"

    def run_slot(self, idx):
        slot = self.meta["slots"][idx]
        W, H = self.clean_base.size
        bx, by, bw, bh = slot["bbox_px"]
        crop_h = int(bh * 1.8)
        crop_w = int(max(bw * 2.6, bh * 1.15))
        cx0 = max(0, min(bx + bw // 2 - crop_w // 2, W - crop_w))
        cy0 = max(0, min(slot["feet_y_px"] - int(crop_h * 0.82), H - crop_h))
        cx1, cy1 = cx0 + crop_w, cy0 + crop_h
        crop = self.clean_base.crop((cx0, cy0, cx1, cy1))
        crop_work = self._work_size(crop)
        slot["crop_box"] = [cx0, cy0, cx1, cy1]
        prompt = build_crop_prompt(slot, bh / crop_h)
        slot["prompt"] = prompt
        crop_slot = dict(slot)
        csx = crop_work.size[0] / crop_w
        csy = crop_work.size[1] / crop_h
        crop_slot["bbox_px"] = [int((bx - cx0) * csx), int((by - cy0) * csy),
                                max(8, int(bw * csx)), max(8, int(bh * csy))]
        t_start = time.time()
        attempt = 0
        pool_idx = 0
        quality_fails = 0
        while True:
            if self.cancel_event.is_set():
                slot["status"] = "failed"
                slot["fail_reason"] = "cancelled"
                break
            if time.time() - t_start > SLOT_TIMEOUT_S:
                slot["status"] = "failed"
                slot["fail_reason"] = "slot_timeout"
                break
            attempt += 1
            slot["status"] = "running" if attempt == 1 else "retrying"
            slot["retry_count"] = attempt - 1
            while pool_idx < len(self.pool) and \
                    self.pool[pool_idx].name in self.dead_providers:
                pool_idx += 1
            if pool_idx >= len(self.pool):
                slot["status"] = "failed"
                slot["fail_reason"] = "all free engines quota-exhausted"
                break
            prov = self.pool[pool_idx]
            slot["engine"] = prov.name
            try:
                gen_crop = self._call_provider(crop_work, prompt, crop_slot,
                                               provider=prov)
                if gen_crop.size != crop.size:
                    ga = gen_crop.size[0] / gen_crop.size[1]
                    ca = crop.size[0] / crop.size[1]
                    drift = abs(ga - ca) / ca
                    slot["crop_drift"] = round(drift, 4)
                    slot["crop_resized"] = True
                    if drift > 0.02:
                        raise ProviderError(
                            f"crop size drift {gen_crop.size} vs {crop.size}",
                            retryable=True)
                    gen_crop = gen_crop.resize(crop.size, Image.LANCZOS)
                gen_corr, alpha, stats = extract_subject(
                    crop, gen_crop, slot["subject_type"])
                slot["silhouette"] = stats
                reason = None
                if gen_corr is None:
                    reason = stats.get("reason", "extract_failed")
                elif stats["touches_edge"]:
                    reason = "subject_clipped_at_crop_edge"
                elif not (0.30 <= stats["bbox_h_frac"] <= 0.92):
                    reason = f"subject_height_frac_{stats['bbox_h_frac']}"
                elif stats["area_frac"] < 0.02:
                    reason = f"subject_area_frac_{stats['area_frac']}"
                elif abs(stats["center_x_frac"] - 0.5) > 0.28:
                    reason = f"subject_off_center_{stats['center_x_frac']}"
                elif stats.get("head_width_frac", 0.4) > 0.72:
                    reason = f"head_missing_width_{stats['head_width_frac']}"
                if reason is None and gen_corr is not None:
                    q = silhouette_quality(gen_corr, alpha)
                    stats.update(q)
                    if q["foot_width_frac"] < 0.12:
                        reason = f"foot_incomplete_width_{q['foot_width_frac']}"
                    elif q["sharpness_grad"] < 5.5:
                        reason = f"subject_too_soft_{q['sharpness_grad']}"
                if reason:
                    quality_fails += 1
                    slot["fail_reason"] = reason
                    if quality_fails <= MAX_QUALITY_REDRAW and \
                            time.time() - t_start < SLOT_TIMEOUT_S:
                        slot["seed"] = random.randint(1, 10 ** 9)
                        continue
                    slot["status"] = "failed"
                    break
                out, diff, placed, alpha_full = composite_subject(
                    self.clean_base, gen_corr, alpha, (cx0, cy0, cx1, cy1),
                    slot)
                slot["placed_bbox_px"] = placed
                slot["outside_max_diff"] = diff
                slot["presence_frac"] = stats["area_frac"]
                verdict, detail = self._extra_person_gate(out, slot)
                slot["extra_person_gate"] = verdict
                slot["extra_person_detail"] = detail
                if verdict == "fail":
                    quality_fails += 1
                    slot["fail_reason"] = detail
                    if quality_fails <= MAX_QUALITY_REDRAW and \
                            time.time() - t_start < SLOT_TIMEOUT_S:
                        slot["seed"] = random.randint(1, 10 ** 9)
                        continue
                    slot["status"] = "failed"
                    break
                fverdict, fdetail = face_gate(out, slot)
                slot["face_gate"] = fverdict
                slot["face_gate_detail"] = fdetail
                if fverdict == "fail" and quality_fails < MAX_QUALITY_REDRAW:
                    quality_fails += 1
                    slot["seed"] = random.randint(1, 10 ** 9)
                    continue
                if fverdict == "fail":
                    slot["status"] = "failed"
                    slot["fail_reason"] = "face_gate"
                    break
                finished = phone_finish(out, alpha_full, slot["seed"])
                finished.save(os.path.join(
                    self.dir, f"slot{slot['slot_id']}.png"), compress_level=1)
                finished.save(os.path.join(
                    self.dir, f"slot{slot['slot_id']}.jpg"), quality=94)
                slot["status"] = "done" if fverdict == "pass" \
                    else "needs_review"
                slot["file"] = f"slot{slot['slot_id']}.jpg"
                slot["fail_reason"] = None
                break
            except ProviderError as e:
                slot["fail_reason"] = str(e)[:300]
                if getattr(e, "quota_exhausted", False):
                    self.dead_providers.add(prov.name)
                    pool_idx += 1
                    continue
                if pool_idx < len(self.pool) - 1:
                    pool_idx += 1
                    continue
                if e.retryable and attempt <= MAX_NET_RETRY + MAX_QUALITY_REDRAW \
                        and time.time() - t_start < SLOT_TIMEOUT_S:
                    time.sleep(min(2 ** attempt, 8) + random.random())
                    slot["seed"] = random.randint(1, 10 ** 9)
                    continue
                slot["status"] = "failed"
                break
            except Exception as e:
                slot["status"] = "failed"
                slot["fail_reason"] = f"{type(e).__name__}: {e}"[:300]
                break
        slot["elapsed_ms"] = int((time.time() - t_start) * 1000)
        with self.lock:
            if slot["status"] in ("done", "needs_review") \
                    and self.first_image_ms is None \
                    and self.t0:
                self.first_image_ms = int((time.time() - self.t0) * 1000)
                self.meta["first_image_ms"] = self.first_image_ms
            self._save_meta()
        return slot

    def run_all(self):
        import concurrent.futures as cf
        self.t0 = time.time()
        stagger = getattr(self.provider, "stagger_s", 0)
        with cf.ThreadPoolExecutor(max_workers=5) as ex:
            futs = []
            for i in range(5):
                futs.append(ex.submit(self.run_slot, i))
                if stagger:
                    time.sleep(stagger)
            for f in futs:
                f.result()
        self.meta["total_5_ms"] = int((time.time() - self.t0) * 1000)
        done = [s for s in self.meta["slots"]
                if s["status"] in ("done", "needs_review")]
        self.meta["done_count"] = len(done)
        self.meta["retry_rate"] = (
            sum(s["retry_count"] for s in self.meta["slots"])
            / max(1, sum(s["retry_count"] + 1 for s in self.meta["slots"])))
        self._save_meta()
        return self.meta

    def redraw(self, slot_id):
        if not isinstance(slot_id, int) or not 1 <= slot_id <= 5:
            raise ValueError(f"bad slot_id {slot_id!r}")
        idx = slot_id - 1
        if not self.slot_locks[idx].acquire(blocking=False):
            raise RuntimeError(f"slot {slot_id} already running")
        try:
            self.meta["slots"][idx]["seed"] = random.randint(1, 10 ** 9)
            return self.run_slot(idx)
        finally:
            self.slot_locks[idx].release()

    def zip_bytes(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for s in self.meta["slots"]:
                if s["status"] in ("done", "needs_review"):
                    png = f"slot{s['slot_id']}.png"
                    if os.path.exists(os.path.join(self.dir, png)):
                        z.write(os.path.join(self.dir, png), png)
                    z.write(os.path.join(self.dir, s["file"]), s["file"])
            z.writestr("meta.json", json.dumps(self.meta, ensure_ascii=False,
                                               indent=1, default=str))
        return buf.getvalue()
