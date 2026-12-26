"""Provider adapters for photo-five.

Default free channel (owner 2026-12-25, ModelScope too slow, never
default/preferred): Agnes agnes-image-2.1-flash img2img, ~20-30s/image
concurrent. Cloudflare klein is first fallback; ModelScope
Qwen-Image-Edit-2511 (~55s+, queued) is last-resort fallback only.
Keys come from environment variables only, never from files in this repo.
On Muse, if no env key is set, the registered custom.modelscope connector
surrogate is used (no real key ever touches this process).
"""
import base64
import http.client
import io
import json
import os
import socket
import ssl
import sys
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import unquote, urlparse

from PIL import Image, ImageDraw, ImageFilter


class ProviderError(Exception):
    def __init__(self, msg, status=None, retryable=False,
                 quota_exhausted=False, kind=None):
        super().__init__(msg)
        self.status = status
        self.retryable = retryable
        # kind='connect' (TCP/TLS/proxy never established) vs
        # kind='read' (connected, generation/response timed out):
        # the batch circuit breaker and hedge policy key off this.
        self.kind = kind
        # distinguish daily-quota exhaustion (circuit-break the engine
        # for the whole job) from transient rate limiting (seq962)
        low = str(msg).lower()
        self.quota_exhausted = quota_exhausted or any(
            k in low for k in ("quota", "neurons", "魔粒", "insufficient",
                               "exceeded your", "daily limit", "额度"))


def _img_to_data_uri(img, fmt="JPEG", quality=90):
    buf = io.BytesIO()
    img.convert("RGB").save(buf, fmt, quality=quality)
    mime = "image/jpeg" if fmt == "JPEG" else "image/png"
    return f"data:{mime};base64," + base64.b64encode(buf.getvalue()).decode()


def _dot_env():
    env = {}
    envp = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    try:
        for line in open(envp, encoding="utf-8"):
            line = line.strip()
            if "=" in line and not line.startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"\'')
    except OSError:
        pass
    return env


def agnes_bases(env=None):
    """Agnes endpoint bases in race order (single source for the
    provider and the UI connect-test, Pickle seq1774 #3: the
    connect-test hardcoded the relay host and ignored
    AGNES_RELAY_BASE=none / custom relay). env defaults to
    os.environ overlaid with .env (env wins), matching
    AgnesProvider's own merge."""
    if env is None:
        env = dict(os.environ)
        for k, v in _dot_env().items():
            env.setdefault(k, v)
    relay = env.get("AGNES_RELAY_BASE",
                    "https://agnes-relay.1006116687.workers.dev/v1")
    bases = ["https://apihub.agnes-ai.com/v1",
             "https://apihub.agnes-ai.cn/v1"]
    if relay and relay.strip().lower() != "none":
        _r = relay.strip().rstrip("/")
        _u = urlparse(_r)
        if (_u.scheme == "https" and _u.hostname
                and not _u.username and not _u.query
                and not _u.fragment):
            bases.append(_r)
    return bases


def resolve_proxy(host=None):
    """Explicit proxy resolution (2026-12-26, user WinError 10060:
    Agnes unreachable direct from the user's network).

    PHOTO_FIVE_PROXY (env, else photo-five/.env) overrides;
    PHOTO_FIVE_PROXY=none forces direct. Otherwise fall back to
    urllib.request.getproxies() -- environment variables, and on
    Windows the system/registry proxy when no env var is set --
    honouring NO_PROXY for the target host. Returns a proxy URL
    or None. NOTE: plain urllib.request.urlopen already used
    getproxies() implicitly; what was missing was the .env
    override and any visibility of which route was taken."""
    override = os.environ.get("PHOTO_FIVE_PROXY")
    if override is None:
        override = _dot_env().get("PHOTO_FIVE_PROXY")
    if override is not None:
        override = override.strip()
        if override.lower() in ("", "none", "direct", "off"):
            return None
        return override if "://" in override else "http://" + override
    proxies = urllib.request.getproxies()
    proxy = (proxies.get("https") or proxies.get("http")
             or proxies.get("all"))
    if proxy and host and urllib.request.proxy_bypass(host):
        return None
    return proxy


def proxy_display(proxy):
    """Scheme://host:port only -- never credentials (diagnostics/UI)."""
    if not proxy:
        return "direct"
    u = urlparse(proxy if "://" in proxy else "http://" + proxy)
    return f"{u.scheme}://{u.hostname}:{u.port or ''}".rstrip(":")


class _TunnelResponse:
    """Minimal urlopen-response shim for the socks5 path: read(),
    headers.get_content_type(), context manager. HTTPError raised
    by caller-visible status in _urlopen, mirroring urllib."""
    def __init__(self, status, headers, body):
        self.status = status
        self._body = body
        self.headers = headers
    def read(self, *a):
        return self._body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    """Only same-host https redirects; strip Authorization."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        old, new = urlparse(req.full_url), urlparse(newurl)
        if new.scheme != "https" or new.hostname != old.hostname:
            raise ProviderError(
                f"redirect refused: {old.hostname} -> {newurl[:80]}")
        new_req = super().redirect_request(
            req, fp, code, msg, headers, newurl)
        if new_req is not None:
            new_req.remove_header("Authorization")
        return new_req


def _urlopen(req, timeout):
    """urlopen with the explicit proxy above (CF and other urllib
    callers). No proxy -> plain urlopen (system default).
    Pickle seq1757: urllib ProxyHandler does NOT speak socks5 --
    handing it a socks5:// proxy silently breaks CF/DETR for
    users whose proxy is socks5. Route socks5/socks5h through
    the raw tunnel (_proxy_tunnel + TLS + http.client) instead."""
    _u = urlparse(req.full_url)
    if _u.scheme not in ("http", "https") or not _u.hostname:
        raise ProviderError(f"refused non-http(s) URL: {_u.scheme}")
    host = _u.hostname
    proxy = resolve_proxy(host)
    if not proxy:
        # Cue seq1760: plain urlopen implicitly uses system/
        # env proxies, so PHOTO_FIVE_PROXY=none did NOT force
        # direct on this path. Empty ProxyHandler = direct.
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _SafeRedirect())
        return opener.open(req, timeout=timeout)
    scheme = urlparse(proxy).scheme.lower()
    if scheme in ("socks5", "socks5h"):
        u = urlparse(req.full_url)
        if u.scheme != "https":
            raise ProviderError(
                f"socks5 proxy path supports https only: {u.scheme}")
        sock = _tls_connect(host, u.port or 443,
                            min(timeout, 10.0), proxy)
        sock.settimeout(timeout)
        conn = http.client.HTTPSConnection(host, timeout=timeout)
        conn.sock = sock
        path = u.path + (("?" + u.query) if u.query else "")
        headers = {k: v for k, v in req.header_items()}
        try:
            conn.request(req.get_method(), path, body=req.data,
                         headers=headers)
            r = conn.getresponse()
            try:
                body = r.read(40 * 1024 * 1024 + 1)
            except TypeError:
                body = r.read()
            if len(body) > 40 * 1024 * 1024:
                raise ProviderError("response too large")
            status, hdrs = r.status, r.headers
        finally:
            conn.close()
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url, status, "socks5 tunnel HTTP error",
                hdrs, io.BytesIO(body))
        return _TunnelResponse(status, hdrs, body)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({"http": proxy, "https": proxy}),
        _SafeRedirect())
    return opener.open(req, timeout=timeout)


def _proxy_tunnel(proxy, host, port, timeout):
    """Raw TCP to (host, port) through an http CONNECT or socks5
    proxy, bounded by timeout. Returns a connected socket."""
    u = urlparse(proxy if "://" in proxy else "http://" + proxy)
    phost, pport = u.hostname, u.port or (1080 if u.scheme.startswith("socks") else 8080)
    raw = socket.create_connection((phost, pport), timeout=timeout)
    raw.settimeout(timeout)
    try:
        if u.scheme in ("socks5", "socks5h"):
            user = unquote(u.username or "")
            pw = unquote(u.password or "")
            raw.sendall(b"\x05\x02\x00\x02" if user else b"\x05\x01\x00")
            ver, method = raw.recv(2)
            if method == 0x02:
                raw.sendall(b"\x01" + bytes([len(user)]) + user.encode()
                            + bytes([len(pw)]) + pw.encode())
                if raw.recv(2)[1] != 0:
                    raise OSError("socks5 auth rejected")
            elif method != 0x00:
                raise OSError(f"socks5 no acceptable method {method}")
            hb = host.encode()
            raw.sendall(b"\x05\x01\x00\x03" + bytes([len(hb)]) + hb
                        + port.to_bytes(2, "big"))
            head = raw.recv(4)
            if len(head) < 4 or head[1] != 0:
                raise OSError(f"socks5 connect rejected {head[1] if len(head)>1 else '?'}")
            atyp = head[3]
            if atyp == 1:
                raw.recv(4)
            elif atyp == 3:
                raw.recv(raw.recv(1)[0])
            elif atyp == 4:
                raw.recv(16)
            raw.recv(2)
        else:  # http/https proxy: CONNECT tunnel
            lines = [f"CONNECT {host}:{port} HTTP/1.1",
                     f"Host: {host}:{port}"]
            if u.username:
                cred = base64.b64encode(
                    f"{unquote(u.username)}:{unquote(u.password or '')}"
                    .encode()).decode()
                lines.append(f"Proxy-Authorization: Basic {cred}")
            raw.sendall(("\r\n".join(lines) + "\r\n\r\n").encode())
            resp = b""
            while b"\r\n\r\n" not in resp and len(resp) < 65536:
                chunk = raw.recv(4096)
                if not chunk:
                    break
                resp += chunk
            status = resp.split(b" ", 2)[1] if b" " in resp else b"?"
            if status != b"200":
                raise OSError(f"proxy CONNECT HTTP {status.decode(errors='replace')}")
    except Exception:
        raw.close()
        raise
    return raw


def _tls_connect(host, port, connect_timeout, proxy):
    """TCP (+proxy tunnel) + TLS handshake, ALL bounded by
    connect_timeout. This is the connect/read split urllib cannot
    do: urlopen's single timeout covers connect and every read,
    so capping it would kill slow-but-valid generation, while
    leaving it at 55s let a dead route (WinError 10060) burn
    ~21-42s per attempt, twice with the hedge duplicate."""
    t0 = time.monotonic()
    if proxy:
        raw = _proxy_tunnel(proxy, host, port, connect_timeout)
    else:
        raw = socket.create_connection((host, port),
                                       timeout=connect_timeout)
    try:
        raw.settimeout(max(0.5, connect_timeout - (time.monotonic() - t0)))
        ctx = ssl.create_default_context()
        return ctx.wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise



class ModelScopeProvider:
    """Free instruction-edit channel. No mask parameter: mask discipline is
    enforced locally by hard paste-back outside the slot mask."""
    name = "modelscope"
    label = "ModelScope Qwen-Image-Edit-2511（免费，已直连实测）"
    stagger_s = 1.6  # connector doc: ~3 same-second starts trip burst limit

    def __init__(self, model=None, timeout=180):
        self.model = model or os.environ.get(
            "PHOTO_FIVE_MS_MODEL", "Qwen/Qwen-Image-Edit-2511")
        self.timeout = timeout
        self.base = "https://api-inference.modelscope.cn/v1"
        self.host = "api-inference.modelscope.cn"
        self.env_key = os.environ.get("MODELSCOPE_API_KEY", "")

    def available(self):
        return True  # env key or registered connector surrogate

    def _open(self, req, timeout):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, *a):
                raise ProviderError("redirect refused")
        opener = urllib.request.build_opener(NoRedirect())
        if self.env_key:
            req.add_header("Authorization", "Bearer " + self.env_key)
        else:
            # Muse registered-connector surrogate path (no real key here).
            import sys
            sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
            from dynamic_credentials import add_surrogate_to_request
            add_surrogate_to_request(req, "custom.modelscope",
                                     allowed_hosts=[self.host])
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:500]
            raise ProviderError(f"ModelScope HTTP {e.code}: {body}",
                                status=e.code,
                                retryable=e.code in (429, 500, 502, 503, 504))
        except Exception as e:
            raise ProviderError(f"ModelScope network: {e}", retryable=True)

    def edit(self, base_img, prompt, seed=None):
        """base_img: PIL Image (work size). Returns PIL Image."""
        w, h = base_img.size
        body = json.dumps({
            "model": self.model,
            "prompt": prompt,
            "image_url": _img_to_data_uri(base_img),
            "size": f"{w}x{h}",
        }).encode()
        req = urllib.request.Request(
            self.base + "/images/generations", data=body, method="POST",
            headers={"Content-Type": "application/json",
                     "X-ModelScope-Async-Mode": "true"})
        _, raw = self._open(req, 60)
        resp = json.loads(raw.decode("utf-8", "replace"))
        task_id = resp.get("task_id")
        if not task_id:
            raise ProviderError(f"ModelScope no task_id: {str(resp)[:300]}")
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            time.sleep(4)
            req2 = urllib.request.Request(
                self.base + f"/tasks/{task_id}",
                headers={"X-ModelScope-Task-Type": "image_generation"})
            _, raw2 = self._open(req2, 30)
            r2 = json.loads(raw2.decode("utf-8", "replace"))
            status = r2.get("task_status")
            if status == "SUCCEED":
                urls = r2.get("output_images") or []
                if not urls:
                    raise ProviderError("ModelScope SUCCEED but no image")
                if not str(urls[0]).startswith("https://"):
                    raise ProviderError("result URL not https")
                with _urlopen(urllib.request.Request(urls[0]),
                              timeout=60) as rr:
                    data = rr.read(32 * 1024 * 1024)
                return Image.open(io.BytesIO(data)).convert("RGB")
            if status == "FAILED":
                raise ProviderError(f"ModelScope task FAILED: {str(r2)[:300]}")
        raise ProviderError("ModelScope poll timeout", retryable=True)


class MockProvider:
    """Offline synthetic provider: draws a simple silhouette/object inside the
    slot bbox. For pipeline self-test and UI demo ONLY — output is labelled
    mock, never presented as AI generation."""
    name = "mock"
    label = "Mock 合成（离线自测，非 AI 生成）"
    stagger_s = 0

    def edit(self, base_img, prompt, seed=None, slot=None):
        img = base_img.convert("RGB").copy()
        if slot is None:
            return img
        W, H = img.size
        x, y, w, h = slot["bbox_px"]
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        tone = (38, 40, 46, 235)
        if slot["subject_type"] == "person":
            cx = x + w // 2
            head_r = max(4, int(w * 0.16))
            d.ellipse([cx - head_r, y, cx + head_r, y + 2 * head_r], fill=tone)
            d.rounded_rectangle([x + int(w * 0.18), y + 2 * head_r,
                                 x + int(w * 0.82), y + h],
                                radius=max(3, w // 6), fill=tone)
        else:
            d.rounded_rectangle([x, y + int(h * 0.25), x + w, y + h],
                                radius=max(3, w // 8), fill=(52, 48, 44, 235))
            d.rectangle([x + int(w * 0.35), y, x + int(w * 0.65),
                         y + int(h * 0.3)], fill=(52, 48, 44, 235))
        # Texture inside the silhouette: a flat fill has gradient
        # mean ~1-2.5 and trips pipeline's subject_too_soft gate
        # (threshold 5.5, calibrated on real frames at 11-16) on
        # every mock slot -- the fixture must look like a sharp
        # subject, not weaken the gate. Deterministic stripes +
        # grain clipped to the drawn alpha.
        import numpy as _np
        arr = _np.asarray(layer).astype(int)
        yy, xx = _np.mgrid[0:H, 0:W]
        tex = (((xx // 6 + yy // 6) % 2) * 46 - 23
               + _np.random.default_rng(seed or 0).integers(
                   -14, 15, (H, W)))
        m = arr[:, :, 3] > 0
        for ch in range(3):
            arr[:, :, ch] = _np.where(
                m, _np.clip(arr[:, :, ch] + tex, 0, 255),
                arr[:, :, ch])
        layer = Image.fromarray(arr.astype("uint8"), "RGBA")
        if slot.get("pose_or_state") == "blurred_passing":
            layer = layer.filter(ImageFilter.GaussianBlur(3))
        img.paste(Image.alpha_composite(img.convert("RGBA"), layer).convert("RGB"),
                  (0, 0))
        return img


class CloudflareProvider:
    """Cloudflare Workers AI FLUX.2 klein 4B (free tier, owner-approved
    2026-12-25). Official shape (developers.cloudflare.com changelog
    2026-01-15): multipart form, reference image field MUST be named
    input_image_0 and be smaller than 512x512; width/height set output.
    Free allocation 10,000 neurons/day resets 00:00 UTC. Planning
    figure (Pickle seq967 correction, 2026-12-25): output billed per MP
    with a 1MP minimum (~104.20 neurons) + input ~5.6 -> ~110/edit,
    ~91/day (~18 groups of 5). Do NOT plan on the old <=512px-tile
    estimate (~318/day); verify actual deduction on the dashboard
    after the first real run. Free plan hard-stops past allocation
    (no auto-charge
    without Workers Paid). Token from env or photo-five/.env (0600)."""
    name = "cloudflare"
    label = "Cloudflare Workers AI FLUX.2 klein 4B（免费档，2026-12-25 实测五张 9.1s）"
    stagger_s = 0.5

    def __init__(self, model=None, timeout=120):
        self.model = model or os.environ.get(
            "PHOTO_FIVE_CF_MODEL", "@cf/black-forest-labs/flux-2-klein-4b")
        self.timeout = timeout
        self.last_diag = None
        self.account = os.environ.get("CF_ACCOUNT_ID", "")
        self.token = os.environ.get("CF_API_TOKEN", "")
        if not (self.account and self.token):
            envp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                ".env")
            try:
                for line in open(envp, encoding="utf-8"):
                    line = line.strip()
                    if line.startswith("CF_ACCOUNT_ID=") and not self.account:
                        self.account = line.split("=", 1)[1].strip().strip('"\'')
                    elif line.startswith("CF_API_TOKEN=") and not self.token:
                        self.token = line.split("=", 1)[1].strip().strip('"\'')
            except OSError:
                pass

    def available(self):
        return bool(self.account and self.token)

    def detect_persons(self, img, min_score=0.55):
        """Person boxes via Workers AI DETR (@cf/facebook/detr-resnet-50),
        same free account/token as the edit channel. Real-tested
        2026-12-25: detects the tiny platform crowd in the museum base
        (full frame + mid-band tile) that HOG/OpenCV could not, which is
        what unblocked mandatory original-people removal. Returns
        [(x0, y0, x1, y1, score), ...] in img coordinates; raw DETR has
        no NMS, so near-duplicate boxes are expected (caller merges)."""
        if not self.available():
            raise ProviderError("cloudflare detector unavailable: no token")
        W, H = img.size
        tiles = [(0, 0, W, H), (0, int(H * 0.30), W, int(H * 0.80))]
        # Tiles in parallel (2026-12-26 speed): two serial CF
        # calls with 60s timeouts sat in front of every job.
        # Parallel + 10s cap bounds the pre-check at ~one call
        # (.15 fastest: 768px/q80 tiles, DETR needs no more).
        def _tile(tile):
            x0, y0, x1, y1 = tile
            crop = img.crop((x0, y0, x1, y1)).convert("RGB")
            scale = min(1.0, 768 / max(crop.size))
            if scale < 1.0:
                crop = crop.resize((max(16, int(crop.width * scale)),
                                    max(16, int(crop.height * scale))),
                                   Image.LANCZOS)
            buf = io.BytesIO()
            crop.save(buf, "JPEG", quality=80)
            body = json.dumps({"image": list(buf.getvalue())}).encode()
            req = urllib.request.Request(
                f"https://api.cloudflare.com/client/v4/accounts/"
                f"{self.account}/ai/run/@cf/facebook/detr-resnet-50",
                data=body, method="POST",
                headers={"Authorization": "Bearer " + self.token,
                         "Content-Type": "application/json"})
            try:
                with _urlopen(req, timeout=10) as r:
                    j = json.loads(r.read().decode("utf-8", "replace"))
            except urllib.error.HTTPError as e:
                raise ProviderError(
                    f"Cloudflare DETR HTTP {e.code}: "
                    f"{e.read().decode('utf-8', 'replace')[:300]}",
                    status=e.code, retryable=e.code in (429, 500, 502, 503))
            except Exception as e:
                raise ProviderError(f"Cloudflare DETR network: {e}",
                                    retryable=True)
            out = []
            for det in j.get("result") or []:
                if det.get("label") != "person":
                    continue
                score = float(det.get("score") or 0)
                if score < min_score:
                    continue
                b = det.get("box") or {}
                out.append((
                    int(x0 + b.get("xmin", 0) / scale),
                    int(y0 + b.get("ymin", 0) / scale),
                    int(x0 + b.get("xmax", 0) / scale),
                    int(y0 + b.get("ymax", 0) / scale),
                    round(score, 3)))
            return out
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=2) as ex:
            boxes = [b for part in ex.map(_tile, tiles) for b in part]
        return boxes

    def edit(self, base_img, prompt, seed=None, slot=None,
             pool_wait_s=8.0):
        if not self.available():
            raise ProviderError(
                "cloudflare 未启用：无 CF_ACCOUNT_ID/CF_API_TOKEN"
                "（账号/令牌待主人浏览器注册后填入 .env）")
        import uuid
        img = base_img.convert("RGB")
        # input must be <512x512; output keeps aspect, long edge <=1024
        # (crop paste-back in pipeline rescales to crop size anyway).
        ow, oh = img.size
        scale = min(1.0, 511 / max(ow, oh))
        if scale < 1.0:
            img = img.resize((max(16, int(ow * scale)),
                              max(16, int(oh * scale))), Image.LANCZOS)
        # Output long edge 768 (.36, was 1024): the old
        # no-upscale rule returned e.g. 352x256 for a small base,
        # useless as a fallback next to Agnes 1K. No neuron cost:
        # output is billed per MP with a 1MP minimum, so a 352px
        # output already paid the 1MP floor.
        # .36 owner: lower quality for speed. CF 768 measured
        # ~29% faster than 1024 (3.0s vs 4.3s), 512 no faster
        # and visibly softer; neurons billed 1MP floor either way.
        oscale = 768 / max(ow, oh)
        out_w = max(16, min(768, round(ow * oscale / 16) * 16))
        out_h = max(16, min(768, round(oh * oscale / 16) * 16))
        if ow >= oh:
            out_w = 768
        else:
            out_h = 768
        boundary = uuid.uuid4().hex
        buf = io.BytesIO(); img.save(buf, "JPEG", quality=92)
        parts = []
        for name, val in [("prompt", prompt), ("width", str(out_w)),
                          ("height", str(out_h))]:
            parts.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                         f'name="{name}"\r\n\r\n{val}\r\n'.encode())
        parts.append(f"--{boundary}\r\nContent-Disposition: form-data; "
                     f'name="input_image_0"; filename="crop.jpg"\r\n'
                     f"Content-Type: image/jpeg\r\n\r\n".encode()
                     + buf.getvalue() + b"\r\n")
        parts.append(f"--{boundary}--\r\n".encode())
        url = (f"https://api.cloudflare.com/client/v4/accounts/"
               f"{self.account}/ai/run/{self.model}")
        req = urllib.request.Request(
            url, data=b"".join(parts), method="POST",
            headers={"Authorization": "Bearer " + self.token,
                     "Content-Type": f"multipart/form-data; boundary={boundary}"})
        _t0 = time.monotonic()
        def _finish(img):
            # Cue seq1760: requesting 1024 is not enforcing it;
            # CF may return smaller. Normalise long edge to
            # exactly 768 so fallback size is a guarantee.
            if max(img.size) != 768:
                sc = 768 / max(img.size)
                img = img.resize(
                    (max(16, round(img.size[0] * sc)),
                     max(16, round(img.size[1] * sc))),
                    Image.LANCZOS)
            self.last_diag = {
                "provider": "cloudflare",
                "endpoint": "api.cloudflare.com",
                "connect_ms": None,
                "gen_ms": int((time.monotonic() - _t0) * 1000),
                "proxy": proxy_display(
                    resolve_proxy("api.cloudflare.com")),
                "requested_out": [out_w, out_h],
                "out": list(img.size)}
            return img
        try:
            with _urlopen(req, timeout=self.timeout) as r:
                data = r.read()
                ctype = r.headers.get_content_type()
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:400]
            raise ProviderError(f"Cloudflare HTTP {e.code}: {body}",
                                status=e.code,
                                retryable=e.code in (429, 500, 502, 503))
        except Exception as e:
            raise ProviderError(f"Cloudflare network: {e}", retryable=True)
        # FLUX models return JSON {result:{image: base64}}; some return bytes.
        if ctype == "application/json" or data[:1] == b"{":
            try:
                j = json.loads(data.decode("utf-8", "replace"))
                b64 = (j.get("result") or {}).get("image") or j.get("image")
                if b64:
                    img = Image.open(io.BytesIO(
                        base64.b64decode(b64))).convert("RGB")
                    return _finish(img)
                raise ProviderError(f"Cloudflare JSON no image: {str(j)[:300]}")
            except ProviderError:
                raise
            except Exception as e:
                raise ProviderError(f"Cloudflare bad JSON: {e}")
        try:
            img = Image.open(io.BytesIO(data)).convert("RGB")
        except Exception:
            raise ProviderError(f"Cloudflare non-image response: {data[:200]!r}")
        return _finish(img)



class SiliconFlowProvider:
    """SiliconFlow Kolors img2img. Free per pricing page, BUT account needs
    real-name verification (owner decision, not done). Env-gated key;
    model whitelist hard-coded to the free Kolors model so a paid model
    can never be selected and charged."""
    name = "siliconflow"
    label = "硅基流动 Kolors（免费图生图，未实测：待主人拍板实名）"
    stagger_s = 1.0
    ALLOWED_MODELS = {"Kwai-Kolors/Kolors"}

    def __init__(self, timeout=180):
        self.timeout = timeout
        self.key = os.environ.get("SILICONFLOW_API_KEY", "")
        self.model = "Kwai-Kolors/Kolors"
        assert self.model in self.ALLOWED_MODELS

    def available(self):
        return bool(self.key)

    def edit(self, base_img, prompt, seed=None, slot=None,
             pool_wait_s=8.0):
        if not self.available():
            raise ProviderError("siliconflow 未启用：无 SILICONFLOW_API_KEY"
                                "（注册+实名需主人拍板）")
        body = json.dumps({"model": self.model, "prompt": prompt,
                           "images": [_img_to_data_uri(base_img)]}).encode()
        req = urllib.request.Request(
            "https://api.siliconflow.cn/v1/images/generations", data=body,
            method="POST",
            headers={"Content-Type": "application/json",
                     "Authorization": "Bearer " + self.key})
        try:
            with _urlopen(req, timeout=self.timeout) as r:
                resp = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise ProviderError(f"SiliconFlow HTTP {e.code}: "
                                f"{e.read().decode('utf-8','replace')[:300]}",
                                status=e.code,
                                retryable=e.code in (429, 500, 502, 503))
        url = (resp.get("images") or [{}])[0].get("url")
        if not url:
            raise ProviderError(f"SiliconFlow no image: {str(resp)[:300]}")
        if not url.startswith("https://"):
            raise ProviderError("result URL not https")
        with _urlopen(urllib.request.Request(url), timeout=60) as rr:
            return Image.open(io.BytesIO(
                rr.read(32 * 1024 * 1024))).convert("RGB")


class AIHordeProvider:
    """AI Horde anonymous img2img. Direct-tested 2026-12-25: queue >240s
    (finished within ~10min), SD1.5 quality below phone-photo bar.
    Slow fallback only, opt-in via PHOTO_FIVE_ALLOW_HORDE=1."""
    name = "aihorde"
    label = "AI Horde 匿名图生图（免费慢速兜底，排队约10分钟）"
    stagger_s = 0

    def __init__(self, timeout=900):
        self.timeout = timeout
        self.key = os.environ.get("AIHORDE_API_KEY", "0000000000")

    def edit(self, base_img, prompt, seed=None, slot=None):
        img = base_img.copy()
        img.thumbnail((576, 576))
        w = max(64, img.size[0] // 64 * 64); h = max(64, img.size[1] // 64 * 64)
        img = img.resize((w, h))
        buf = io.BytesIO(); img.save(buf, "WEBP", quality=85)
        body = json.dumps({
            "prompt": prompt,
            "params": {"width": w, "height": h, "steps": 25,
                       "denoising_strength": 0.55, "n": 1},
            "source_image": base64.b64encode(buf.getvalue()).decode(),
            "source_processing": "img2img", "nsfw": False,
            "censor_nsfw": True}).encode()
        hdr = {"Content-Type": "application/json", "apikey": self.key,
               "Client-Agent": "photo-five:1.0"}
        req = urllib.request.Request(
            "https://aihorde.net/api/v2/generate/async", data=body,
            method="POST", headers=hdr)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                jid = json.loads(r.read()).get("id")
        except urllib.error.HTTPError as e:
            raise ProviderError(f"AIHorde HTTP {e.code}", status=e.code,
                                retryable=e.code in (429, 500, 502, 503))
        if not jid:
            raise ProviderError("AIHorde no job id")
        deadline = time.time() + self.timeout
        while time.time() < deadline:
            time.sleep(15)
            req = urllib.request.Request(
                f"https://aihorde.net/api/v2/generate/check/{jid}",
                headers=hdr)
            with urllib.request.urlopen(req, timeout=30) as r:
                chk = json.loads(r.read())
            if chk.get("faulted"):
                raise ProviderError("AIHorde job faulted", retryable=True)
            if chk.get("done"):
                req = urllib.request.Request(
                    f"https://aihorde.net/api/v2/generate/status/{jid}",
                    headers=hdr)
                with urllib.request.urlopen(req, timeout=30) as r:
                    st = json.loads(r.read())
                gens = st.get("generations") or []
                if not gens:
                    raise ProviderError("AIHorde done but no generation")
                data = gens[0]["img"]
                if data.startswith("http"):
                    with urllib.request.urlopen(data, timeout=60) as rr:
                        raw = rr.read()
                else:
                    raw = base64.b64decode(data)
                return Image.open(io.BytesIO(raw)).convert("RGB")
        raise ProviderError("AIHorde queue timeout", retryable=True)


class OVHProvider:
    """OVHcloud AI Endpoints anonymous SDXL txt2img. Direct-tested
    2026-12-25: 11.9s, 2 req/min/IP, no img2img (edits 404) so it CANNOT
    preserve the base photo — not in the default pool; scene-only fallback."""
    name = "ovh"
    label = "OVH SDXL 文生图（免费匿名，保不了底图构图）"
    stagger_s = 31  # anonymous 2/min/IP

    def edit(self, base_img, prompt, seed=None, slot=None):
        body = json.dumps({"model": "stable-diffusion-xl-base-v10",
                           "prompt": prompt, "size": "1024x1024"}).encode()
        req = urllib.request.Request(
            "https://oai.endpoints.kepler.ai.cloud.ovh.net/v1/images/generations",
            data=body, method="POST",
            headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=120) as r:
                resp = json.loads(r.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            raise ProviderError(f"OVH HTTP {e.code}", status=e.code,
                                retryable=e.code in (429, 500, 502, 503))
        item = (resp.get("data") or [{}])[0]
        if item.get("b64_json"):
            raw = base64.b64decode(item["b64_json"])
        elif item.get("url"):
            with urllib.request.urlopen(item["url"], timeout=60) as rr:
                raw = rr.read()
        else:
            raise ProviderError(f"OVH no image: {str(resp)[:200]}")
        return Image.open(io.BytesIO(raw)).convert("RGB")


class AgnesProvider:
    """Agnes AI agnes-image-2.1-flash img2img (Sapiens AI). Official
    pricing page / docs (checked 2026-12-25): image model $0, no card,
    ~30 RPM free tier. Same endpoint for txt2img and img2img:
    POST /v1/images/generations, input images in extra_body.image
    (URL or data URI), size tier 1K/2K/3K/4K + ratio. Key from env
    AGNES_API_KEY or photo-five/.env (0600). Measured 2026-12-25:
    30.3s/img, 2624x1472, no watermark, weather+person natural,
    Chinese sign strokes deformed -> pair with lockback.py."""
    name = "agnes"
    label = "Agnes Image 2.1 Flash（免费图生图，30.3s/张实测）"
    stagger_s = 2.0  # free tier ~30 RPM

    # Multi-key pool (2026-12-25): AGNES_API_KEYS=k1,k2,... or
    # AGNES_API_KEY + AGNES_API_KEY_2..9 (env or .env). Five slots
    # spread across keys, per-key concurrency capped (default 6
    # since .16 Agnes 3-key race: 5 slots x 1/key + clean 1/key
    # must not queue behind the semaphore -- probe 2026-12-26
    # 15 concurrent = 5/key, zero 429, all ok;
    # AGNES_PER_KEY_CONCURRENCY), 429 rotates to the next key.
    _sems = {}
    _sems_lock = threading.Lock()
    # Endpoint probe cache (2026-12-26): first call races .com/.cn
    # TCP+TLS (no POST, no quota); winner cached process-wide.
    # Negative result cached briefly so a dead route fails fast
    # instead of re-probing per slot. Keyed by proxy route.
    _endpoint_cache = None
    _endpoint_lock = threading.Lock()
    # Keep-alive pool (.15 fastest): TLS handshake per call was
    # pure overhead on every slot/hedge/clean. Successful
    # connections return here keyed by host; checkout reuses.
    _conn_pool = {}
    _conn_pool_lock = threading.Lock()

    @classmethod
    def _pool_put(cls, host, conn):
        with cls._conn_pool_lock:
            lst = cls._conn_pool.setdefault(host, [])
            if len(lst) < 12:
                lst.append(conn)
                return
        try:
            conn.close()
        except Exception:
            pass

    @classmethod
    def _pool_get(cls, host):
        with cls._conn_pool_lock:
            lst = cls._conn_pool.get(host) or []
            while lst:
                conn = lst.pop()
                if conn.sock is not None:
                    return conn
        return None

    @classmethod
    def warm_endpoint(cls):
        """Background warm-up: race endpoints + park the winning
        TLS connection in the pool so slot1/clean skip probe and
        handshake. Best-effort, never raises."""
        try:
            prov = cls(timeout=55)
            if not prov.available():
                return
            base, sock, _ms, _proxy = prov._pick_endpoint()
            if sock is not None:
                host = urlparse(base).hostname
                conn = http.client.HTTPSConnection(host, timeout=55)
                conn.sock = sock
                cls._pool_put(host, conn)
        except Exception:
            pass

    @classmethod
    def _sem(cls, key):
        with cls._sems_lock:
            if key not in cls._sems:
                cap = max(1, int(os.environ.get(
                    "AGNES_PER_KEY_CONCURRENCY", "6")))
                cls._sems[key] = threading.Semaphore(cap)
            return cls._sems[key]

    def __init__(self, timeout=300):
        # timeout = READ timeout (generation; app passes 55s).
        # Connect is bounded separately and much shorter -- see
        # _tls_connect. Do NOT shrink timeout to fix connect
        # hangs: that mis-kills valid 13-28s generations.
        self.timeout = timeout
        self.connect_timeout = float(os.environ.get(
            "AGNES_CONNECT_TIMEOUT", "6"))
        self.probe_timeout = float(os.environ.get(
            "AGNES_PROBE_TIMEOUT", "5"))
        self.last_diag = None
        self.model = "agnes-image-2.1-flash"
        env = dict(os.environ)
        envp = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            ".env")
        try:
            for line in open(envp, encoding="utf-8"):
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    env.setdefault(k.strip(), v.strip().strip('"\''))
        except OSError:
            pass
        keys = [k.strip() for k in env.get(
            "AGNES_API_KEYS", "").split(",") if k.strip()]
        if env.get("AGNES_API_KEY"):
            keys.append(env["AGNES_API_KEY"])
        for i in range(2, 10):
            if env.get(f"AGNES_API_KEY_{i}"):
                keys.append(env[f"AGNES_API_KEY_{i}"])
        self.keys = list(dict.fromkeys(keys))
        self.key = self.keys[0] if self.keys else ""
        # Relay base (.17 connectivity): user's own Cloudflare
        # Worker forwards to Agnes and inlines the result image
        # as b64 (result host agnes-ai.space is as unreachable
        # from his network as apihub). Races with direct bases;
        # whichever TLS-connects first wins, diag shows host.
        # workers.dev reachability from CN is NOT guaranteed --
        # if all three fail the circuit breaker still falls to
        # CF, and a local node via PHOTO_FIVE_PROXY remains.
        self.bases = agnes_bases(env)

    def available(self):
        return bool(self.key)

    def edit(self, base_img, prompt, seed=None, slot=None,
             pool_wait_s=8.0):
        if not self.available():
            raise ProviderError("agnes 未启用：无 AGNES_API_KEY")
        n = len(self.keys)
        start = (slot or 0) % n
        last = None
        # Bounded wait (2026-12-26 speed; Cue seq1728 correction):
        # a hedge duplicate must not queue behind a hung call.
        # ONE global deadline for the whole edit() call -- the
        # earlier per-key timeouts summed to (n-1)*3+5s (11s at
        # 3 keys, 17s at 5), so "total ~8s" was not true. Total
        # semaphore wait across all keys is now <=8s; saturated
        # pool raises retryable and the caller falls back to
        # Cloudflare instead of waiting out a hang.
        deadline = time.monotonic() + pool_wait_s
        for off in range(n):
            key = self.keys[(start + off) % n]
            sem = self._sem(key)
            remaining = deadline - time.monotonic()
            # Free key (incl. 429 rotation after deadline): take
            # it at once; only waiting is bounded.
            acquired = sem.acquire(blocking=False)
            if not acquired and remaining > 0:
                # Rotate quickly past a saturated key while other
                # keys remain, but never past the global deadline.
                wait = min(3.0, remaining) if off < n - 1 else remaining
                acquired = sem.acquire(timeout=wait)
            if not acquired:
                # Deadline bounds WAITING only (Cue seq1738): after it
                # expires, keep scanning the remaining keys
                # non-blocking -- a later free key must still be
                # taken instead of wrongly falling back to CF. Only
                # when every key was probed and busy is it saturated.
                if off < n - 1:
                    continue
                raise ProviderError(
                    "Agnes key pool saturated (all keys busy)",
                    retryable=True)
            try:
                _img = self._edit_key(key, base_img, prompt)
                if self.last_diag is not None:
                    self.last_diag["key_idx"] = (start + off) % n
                return _img
            except ProviderError as e:
                if self.last_diag is not None:
                    self.last_diag["key_idx"] = (start + off) % n
                last = e
                if e.status != 429:
                    raise
                # 429: rotate to next key in pool
            finally:
                sem.release()
        raise last or ProviderError("Agnes all keys 429", status=429)

    def _edit_key(self, key, base_img, prompt):
        w, h = base_img.size
        ratios = [(1, 1), (4, 3), (3, 4), (16, 9), (9, 16), (3, 2),
                  (2, 3), (21, 9)]
        ratio = min(ratios, key=lambda r: abs(w / h - r[0] / r[1]))
        # 1K cap, speed first (owner decision 2026-12-26): output
        # tier is always 1K (~1152 long edge) regardless of base
        # size -- 1K ~13s vs 2K ~25s single, and 2K five-way
        # concurrency stretched slots to 40-49s with disconnects
        # (measured 2026-12-26). Clean step goes through this same
        # edit path, so it is capped too. Cloudflare fallback is
        # already <=1024 output / <512 input, aligned as-is.
        # Upload downscale (.15 fastest): cap at 1024px/q80
        # (was 1280/q85) instead of sending a ~1MB 2400px data URI
        # per call on the user's uplink. Honest caliber (Cue
        # seq1728): this DOES reduce input detail fed to the
        # model; what is unchanged is the output spec -- and
        # that spec itself changed by owner decision to the 1K
        # cap above. Do not claim "quality unchanged".
        up = base_img
        if max(w, h) > 768:
            s = 768 / max(w, h)
            up = base_img.resize((max(16, int(w * s)),
                                  max(16, int(h * s))), Image.LANCZOS)
        body = json.dumps({
            "model": self.model, "prompt": prompt,
            "size": "1K",
            "ratio": f"{ratio[0]}:{ratio[1]}",
            "extra_body": {"image": [_img_to_data_uri(up, quality=70)]},
        }).encode()
        # Connect/read split + endpoint race (2026-12-26, user
        # .13 screenshot: every slot 80-90s, WinError 10060 ->
        # CF fallback). Root cause chain: urlopen timeout=55
        # covered connect too, a dead .com route burned the OS
        # connect timeout (~21-42s on Windows), the hedge
        # duplicate at 35s burned it again, and the old
        # ">5s slow failure: do not try .cn" rule skipped the
        # one endpoint that might work from the user's network.
        # Now: probe races .com/.cn (TCP+TLS only, 5s, cached),
        # connect capped at connect_timeout (6s), read/generation
        # keeps the full self.timeout (55s from app). A connect
        # failure therefore surfaces in <=~6s and the caller
        # falls back / circuit-breaks instead of stacking
        # 35s-hedge + second connect timeout.
        base, sock, connect_ms, proxy = self._pick_endpoint()
        host = urlparse(base).hostname
        path = urlparse(base).path + "/images/generations"
        # Keep-alive checkout (.15): reuse a pooled TLS conn when
        # the probe did not hand us a fresh socket. A pooled conn
        # may be stale (server idle-closed): one fresh retry.
        conn = None
        pooled = False
        if sock is not None:
            sock.settimeout(self.timeout)
            conn = http.client.HTTPSConnection(host, timeout=self.timeout)
            conn.sock = sock
        else:
            conn = self._pool_get(host)
            pooled = conn is not None
            if conn is not None:
                conn.timeout = self.timeout
                if conn.sock is not None:
                    conn.sock.settimeout(self.timeout)
                connect_ms = 0
        t_g = time.monotonic()
        raw_resp = status = None
        for _try in range(2):
            if conn is None:
                t_c = time.monotonic()
                try:
                    sock = _tls_connect(host, 443,
                                        self.connect_timeout, proxy)
                except Exception as e:
                    # Cached winner died: invalidate + re-probe
                    # the other endpoint once (Pickle seq1771,
                    # .14 behaviour lost in .15) instead of
                    # circuit-breaking the whole batch. Probe
                    # races both bases; survivor's socket is
                    # handed over for this request.
                    if _try == 0:
                        self._invalidate_endpoint(base)
                        try:
                            _b2, _s2, _ms2, _p2 = \
                                self._pick_endpoint()
                        except Exception:
                            _b2 = _s2 = None
                        if _s2 is not None:
                            base, proxy = _b2, _p2
                            host = urlparse(base).hostname
                            path = (urlparse(base).path
                                    + "/images/generations")
                            connect_ms = _ms2
                            _s2.settimeout(self.timeout)
                            conn = http.client.HTTPSConnection(
                                host, timeout=self.timeout)
                            conn.sock = _s2
                            pooled = False
                    if conn is not None:
                        pass  # reprobe survivor: fall to request
                    else:
                        self._invalidate_endpoint(base)
                        self.last_diag = {
                            "provider": "agnes", "endpoint": host,
                            "connect_ms": int(
                                (time.monotonic() - t_c) * 1000),
                            "gen_ms": None,
                            "proxy": proxy_display(proxy),
                            "error": f"connect: {e}"}
                        raise ProviderError(
                            f"Agnes connect failed ({host} via "
                            f"{proxy_display(proxy)}): {e}",
                            retryable=True, kind="connect")
                if conn is None:  # not reprobe survivor above
                    connect_ms = int(
                        (time.monotonic() - t_c) * 1000)
                    sock.settimeout(self.timeout)
                    conn = http.client.HTTPSConnection(
                        host, timeout=self.timeout)
                    conn.sock = sock
                    pooled = False
            try:
                conn.request("POST", path, body=body, headers={
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + key})
                r = conn.getresponse()
                try:
                    raw_resp = r.read(40 * 1024 * 1024 + 1)
                except TypeError:
                    raw_resp = r.read()
                if len(raw_resp) > 40 * 1024 * 1024:
                    raise ProviderError("Agnes response too large")
                status = r.status
                if getattr(r, "will_close", True):
                    conn.close()
                else:
                    self._pool_put(host, conn)
                conn = None
                break
            except Exception as e:
                try:
                    conn.close()
                except Exception:
                    pass
                conn = None
                if pooled and _try == 0:
                    pooled = False
                    continue  # stale pooled conn: fresh retry once
                self.last_diag = {
                    "provider": "agnes", "endpoint": host,
                    "connect_ms": connect_ms,
                    "gen_ms": int((time.monotonic() - t_g) * 1000),
                    "proxy": proxy_display(proxy),
                    "error": f"read: {e}"}
                raise ProviderError(f"Agnes network: {e}",
                                    retryable=True, kind="read")
        gen_ms = int((time.monotonic() - t_g) * 1000)
        self.last_diag = {
            "provider": "agnes", "endpoint": host,
            "connect_ms": connect_ms, "gen_ms": gen_ms,
            "proxy": proxy_display(proxy), "status": status}
        print(f"[agnes] endpoint={host} proxy={proxy_display(proxy)} "
              f"connect_ms={connect_ms} gen_ms={gen_ms} "
              f"status={status}", file=sys.stderr)
        if status >= 400:
            msg = raw_resp.decode("utf-8", "replace")[:400]
            raise ProviderError(
                f"Agnes HTTP {status}: {msg}", status=status,
                retryable=status in (429, 500, 502, 503, 504))
        try:
            resp = json.loads(raw_resp.decode("utf-8", "replace"))
        except Exception as e:
            raise ProviderError(f"Agnes bad JSON: {e}", retryable=True)
        item = (resp.get("data") or [{}])[0]
        if item.get("b64_json"):
            raw = base64.b64decode(item["b64_json"])
        elif item.get("url"):
            if not str(item["url"]).startswith("https://"):
                raise ProviderError("result URL not https")
            with _urlopen(urllib.request.Request(item["url"]),
                          timeout=30) as rr:
                raw = rr.read(32 * 1024 * 1024)
        else:
            raise ProviderError(f"Agnes no image: {str(resp)[:300]}")
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        self.last_diag["out"] = list(img.size)
        return img

    def _invalidate_endpoint(self, base):
        with AgnesProvider._endpoint_lock:
            c = AgnesProvider._endpoint_cache
            if c and c.get("base") == base:
                AgnesProvider._endpoint_cache = None

    def _pick_endpoint(self):
        """Return (base, sock_or_None, connect_ms, proxy).

        Cached winner -> (base, None, cached_ms, proxy), caller
        connects fresh. No cache -> race TCP+TLS probes to all
        bases (no POST, no quota burned), first success wins and
        its socket is handed over for the real request; losers
        are closed. All fail within probe_timeout -> ProviderError
        kind='connect' immediately (caller falls back to CF /
        circuit-breaks), negative-cached for 120s. The probe lock
        serializes the five concurrent first slots into one race.
        """
        # NO_PROXY is per-host (Pickle seq1757): .com may bypass
        # while .cn needs the proxy or vice versa. Resolve each
        # endpoint's own route; cache key covers both.
        proxies = {b: resolve_proxy(urlparse(b).hostname)
                   for b in self.bases}
        route = "|".join(proxy_display(proxies[b]) for b in self.bases)
        with AgnesProvider._endpoint_lock:
            c = AgnesProvider._endpoint_cache
            if c and c.get("route") == route:
                age = time.monotonic() - c["ts"]
                if c["ok"] and age < 1800:
                    return (c["base"], None, c["connect_ms"],
                            proxies[c["base"]])
                if not c["ok"] and age < 120:
                    raise ProviderError(
                        f"Agnes endpoints unreachable (cached probe, "
                        f"via {route}): {c['error']}",
                        retryable=True, kind="connect")
            results = {}
            lock = threading.Lock()
            done = threading.Event()
            cancelled = threading.Event()

            def probe(base):
                host = urlparse(base).hostname
                t0 = time.monotonic()
                try:
                    sock = _tls_connect(host, 443,
                                        self.probe_timeout,
                                        proxies[base])
                except Exception as e:
                    with lock:
                        results[base] = (None, None, e)
                        if len(results) == len(self.bases):
                            done.set()
                    return
                ms = int((time.monotonic() - t0) * 1000)
                with lock:
                    if cancelled.is_set() or any(
                            v[0] is not None for v in results.values()):
                        sock.close()  # loser / abandoned
                        results.setdefault(base, (None, ms, "superseded"))
                    else:
                        results[base] = (sock, ms, None)
                        done.set()

            threads = [threading.Thread(target=probe, args=(b,),
                                         daemon=True)
                       for b in self.bases]
            for t in threads:
                t.start()
            done.wait(self.probe_timeout + 0.25)
            with lock:
                winner = next((b for b, v in results.items()
                               if v[0] is not None), None)
                if winner is None:
                    cancelled.set()
                    errs = "; ".join(
                        f"{urlparse(b).hostname}: "
                        f"{results.get(b, (None, None, 'timeout'))[2]}"
                        for b in self.bases)
                    AgnesProvider._endpoint_cache = {
                        "ok": False, "route": route,
                        "ts": time.monotonic(), "error": errs}
                    self.last_diag = {
                        "provider": "agnes", "endpoint": None,
                        "connect_ms": None, "gen_ms": None,
                        "proxy": route, "error": f"probe: {errs}"}
                    print(f"[agnes] probe FAILED via {route}: {errs}",
                          file=sys.stderr)
                    raise ProviderError(
                        f"Agnes endpoints unreachable (probe "
                        f"{self.probe_timeout:.0f}s, via {route}): "
                        f"{errs}", retryable=True, kind="connect")
                sock, ms, _ = results[winner]
                cancelled.set()
                AgnesProvider._endpoint_cache = {
                    "ok": True, "base": winner, "route": route,
                    "ts": time.monotonic(), "connect_ms": ms}
                print(f"[agnes] probe winner="
                      f"{urlparse(winner).hostname} via "
                      f"{proxy_display(proxies[winner])} "
                      f"connect_ms={ms}", file=sys.stderr)
                return winner, sock, ms, proxies[winner]


def get_provider(name=None):
    if not name:
        name = os.environ.get("PHOTO_FIVE_PROVIDER", "")
    if not name:
        # Default Agnes (owner 2026-12-25: ModelScope too slow, never
        # default/preferred). No Agnes key -> Cloudflare; ModelScope
        # only when neither is available (last resort, not a default
        # choice -- explicit PHOTO_FIVE_PROVIDER still overrides).
        if AgnesProvider().available():
            name = "agnes"
        elif CloudflareProvider().available():
            name = "cloudflare"
        else:
            name = "modelscope"
    name = name.lower()
    if name == "modelscope":
        return ModelScopeProvider()
    if name == "mock":
        return MockProvider()
    if name == "cloudflare":
        return CloudflareProvider()
    if name == "siliconflow":
        return SiliconFlowProvider()
    if name == "aihorde":
        return AIHordeProvider()
    if name == "ovh":
        return OVHProvider()
    if name == "agnes":
        return AgnesProvider()
    raise ProviderError(f"unknown provider: {name}")
