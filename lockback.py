"""原图锁回 (2026-12-25): model edits whole frame (weather/people) but
garbles sign text; warp the original base onto the output geometry
(ORB homography) and feather-paste the sign/building region back.

Measured on Agnes probe: H scale x0.981/y1.038, shift (27,-29)px at
2624x1472 -- naive paste ghosts; aligned paste does not. Raw paste
keeps dusk colour on a morning frame (visible seam); colour-matched
paste (per-channel mean/std transfer inside mask) fixes most of it.
Free/local only (OpenCV), no provider call.
"""
import cv2
import numpy as np


def align_base(base_bgr, out_bgr):
    """Warp base (resized to out size first) onto output geometry."""
    h, w = out_bgr.shape[:2]
    b = cv2.resize(base_bgr, (w, h), interpolation=cv2.INTER_LANCZOS4)
    orb = cv2.ORB_create(5000)
    k1, d1 = orb.detectAndCompute(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), None)
    k2, d2 = orb.detectAndCompute(cv2.cvtColor(out_bgr, cv2.COLOR_BGR2GRAY),
                                  None)
    if d1 is None or d2 is None:
        return b, None, 0
    pairs = cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(d1, d2, k=2)
    good = [p[0] for p in pairs
            if len(p) == 2 and p[0].distance < 0.75 * p[1].distance]
    if len(good) < 30:
        return b, None, len(good)
    src = np.float32([k1[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([k2[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    H, inl = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if H is None:
        return b, None, len(good)
    warped = cv2.warpPerspective(b, H, (w, h),
                                 flags=cv2.INTER_LANCZOS4,
                                 borderMode=cv2.BORDER_REPLICATE)
    return warped, H, int(inl.sum())


def sign_mask(shape, regions=None, warped=None):
    """Default: trapezoid over sign wall (avoids dusk-sky corners a
    rectangle drags in) + red-stroke mask for the 秦汉馆 extension
    (rectangle there pasted a dark background block). Custom regions
    = list of (x0,y0,x1,y1) fractions for other bases."""
    h, w = shape[:2]
    m = np.zeros((h, w), np.float32)
    if regions:
        for x0, y0, x1, y1 in regions:
            cv2.rectangle(m, (int(x0 * w), int(y0 * h)),
                          (int(x1 * w), int(y1 * h)), 1.0, -1)
        return m
    poly = np.array([[(0.325, 0.350), (0.715, 0.350),
                      (0.728, 0.588), (0.312, 0.588)]],
                    np.float32)
    poly[:, :, 0] *= w
    poly[:, :, 1] *= h
    cv2.fillPoly(m, [poly.astype(np.int32)], 1.0)
    if warped is not None:
        hsv = cv2.cvtColor(warped, cv2.COLOR_BGR2HSV)
        red = ((hsv[:, :, 0] < 12) | (hsv[:, :, 0] > 168)) & \
            (hsv[:, :, 1] > 90) & (hsv[:, :, 2] > 40)
        roi = np.zeros((h, w), bool)
        roi[int(0.41 * h):int(0.57 * h), int(0.70 * w):int(0.86 * w)] = True
        strokes = (red & roi).astype(np.float32)
        strokes = cv2.dilate(strokes, np.ones((19, 19), np.uint8))
        m = np.maximum(m, strokes)
    return m


def _colour_match(src, ref, mask):
    out = src.astype(np.float32).copy()
    sel = mask > 0.5
    if not sel.any():  # 空选区 mean/std=NaN 会污染整图（共识 seq1434）
        return np.clip(out, 0, 255)
    for c in range(3):
        s, r = src[:, :, c][sel], ref[:, :, c][sel]
        out[:, :, c] = (out[:, :, c] - s.mean()) * \
            (r.std() / max(s.std(), 1e-6)) + r.mean()
    return np.clip(out, 0, 255)


def _person_protect(out_bgr):
    """Do-not-paste mask over generated people at ANY height (relock v3,
    Pickle seq1192: head top above the sign mask got sheared flat).
    rembg silhouette only as protection -- nothing cut out or pasted.
    Returns float32 0..1 or None when rembg unavailable."""
    try:
        from PIL import Image
        from pipeline import _rembg_alpha
        rgb = cv2.cvtColor(out_bgr, cv2.COLOR_BGR2RGB)
        person = _rembg_alpha(Image.fromarray(rgb))
        if person is None or (person > 32).mean() < 0.001:
            return None
        protect = cv2.dilate((person > 32).astype(np.float32),
                             np.ones((17, 17), np.uint8))
        return cv2.GaussianBlur(protect, (15, 15), 0)
    except Exception:  # noqa: BLE001 - protection optional, never block
        return None


def lockback(base_bgr, out_bgr, regions=None, feather_px=14,
             colour_match=True):
    """Return (result_bgr, info)."""
    warped, H, inl = align_base(base_bgr, out_bgr)
    mask = sign_mask(out_bgr.shape, regions, warped=warped)
    protect = _person_protect(out_bgr)
    if protect is not None:
        mask = mask * (1.0 - np.clip(protect, 0, 1))
    src = _colour_match(warped, out_bgr, mask) if colour_match \
        else warped.astype(np.float32)
    k = max(3, feather_px * 2 + 1)
    alpha = cv2.GaussianBlur(mask, (k, k), 0)[:, :, None]
    res = src * alpha + out_bgr.astype(np.float32) * (1 - alpha)
    info = {"homography": None if H is None else
            [[round(float(v), 5) for v in row] for row in H],
            "inliers": inl, "colour_match": colour_match,
            "feather_px": feather_px,
            "person_protect": protect is not None}
    return np.clip(res, 0, 255).astype(np.uint8), info
