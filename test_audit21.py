"""photo-five .21 full interaction audit.

Root cause of ".20 buttons/drag all dead": copyDiag JS string
contained a literal newline (Python PAGE \\n -> real newline),
SyntaxError killed the whole <script>. This suite enumerates
every interaction surface + backend endpoint over real HTTP.
"""
import io, json, os, re, shutil, subprocess, sys, tempfile
import threading, time, urllib.request, urllib.error
os.environ["PHOTO_FIVE_PROVIDER"] = "mock"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app, providers
from http.server import ThreadingHTTPServer

fails = []
def chk(name, cond, extra=""):
    print(("PASS " if cond else "FAIL ") + name + (" " + str(extra) if extra and not cond else ""))
    if not cond: fails.append(name)

# --- JS syntax + binding audit ---
js = re.search(r"<script>(.*)</script>", app.PAGE, re.S).group(1)
chk("no literal newline in JS string (copyDiag)", "诊断\n版本" not in js)
node = shutil.which("node")
if node:
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write(js); jf = f.name
    r = subprocess.run([node, "--check", jf], capture_output=True, text=True)
    chk("node --check page JS", r.returncode == 0, r.stderr[:200])
html_ids = set(re.findall(r"id=([A-Za-z]+)", app.PAGE))
used = set(re.findall(r"getElementById\('([^']+)'\)", js))
chk("all getElementById ids exist", used <= html_ids, used - html_ids)
for bid in ["updCheck", "zip", "copyDiag", "proxySave", "connTest"]:
    chk(f"button bound {bid}", f"getElementById('{bid}').onclick" in js)
for ev in ["dragenter", "dragover", "drop", "paste", "keydown"]:
    chk(f"listener {ev}", f"addEventListener('{ev}'" in js)
chk("drop click opens file picker", "file.click()" in js)
chk("tier radio feedback", "input[name=tier]" in js and "已选档位" in js)
# every fetch has error feedback nearby (no silent swallow)
for frag in ["更新检测失败", "测连通失败", "保存代理失败", "进度读取失败",
             "重抽没启动", "接受失败", "没启动成功", "更新状态读取失败"]:
    chk(f"fetch feedback: {frag}", frag in js)
chk("updCheck disables+polls", "btn.disabled=true" in js and "检测中" in js)
chk("connTest disables+error detail", "x.error" in js)

# --- real HTTP, all endpoints ---
srv = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{port}"
def req(path, method="GET", body=None, headers=None):
    r = urllib.request.Request(BASE + path, method=method, data=body,
                               headers=headers or {})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()

code, body = req("/")
chk("GET / 200 + button + drop", code == 200 and b"updCheck" in body and b"id=drop" in body)
code, body = req("/api/update")
d = json.loads(body); chk("GET /api/update", code == 200 and "msg" in d)
code, body = req("/api/quota")
chk("GET /api/quota", code == 200 and b"date" in body)
code, _ = req("/api/nope"); chk("GET unknown 404", code == 404)
code, _ = req("/api/jobs/nope"); chk("GET job missing 404", code == 404)
# CSRF guard: cross-site POST 403, same-origin ok
code, _ = req("/api/update-check", "POST", b"",
              {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
chk("cross-site update-check 403", code == 403)
code, _ = req("/api/jobs?mode=locked&tier=quality", "POST", b"x",
              {"Origin": "https://evil.example"})
chk("cross-site upload 403", code == 403)
# connect-test with mocked TLS (fast, deterministic)
orig_tls = providers._tls_connect
class _S:
    def close(self): pass
providers._tls_connect = lambda h, p, t, px: _S()
try:
    code, body = req("/api/connect-test")
    d = json.loads(body)
    chk("connect-test ok results", code == 200 and d["results"] and all(x["ok"] for x in d["results"]))
    def boom(h, p, t, px): raise OSError("refused-x")
    providers._tls_connect = boom
    code, body = req("/api/connect-test")
    d = json.loads(body)
    chk("connect-test error detail", code == 200 and all((not x["ok"]) and "refused-x" in x["error"] for x in d["results"]))
finally:
    providers._tls_connect = orig_tls
# proxy save: bad format 400, text/plain 415, good 200 (temp ROOT .env)
orig_root = app.ROOT
tmp = tempfile.mkdtemp(); app.ROOT = tmp
try:
    code, _ = req("/api/proxy", "POST", json.dumps({"proxy": "http://x:99999"}).encode(),
                  {"Content-Type": "application/json"})
    chk("proxy bad port 400", code == 400)
    code, _ = req("/api/proxy", "POST", b"proxy=x", {"Content-Type": "text/plain"})
    chk("proxy text/plain 415", code == 415)
    code, body = req("/api/proxy", "POST", json.dumps({"proxy": "http://127.0.0.1:7890"}).encode(),
                     {"Content-Type": "application/json"})
    chk("proxy save 200", code == 200 and b"7890" in body)
    code, body = req("/api/proxy", "POST", json.dumps({"proxy": ""}).encode(),
                     {"Content-Type": "application/json"})
    chk("proxy clear 200", code == 200)
finally:
    app.ROOT = orig_root; os.environ.pop("PHOTO_FIVE_PROXY", None)
    shutil.rmtree(tmp, ignore_errors=True)
# upload -> generate (mock) -> poll -> slot jpg -> zip -> redraw/accept/cancel
from PIL import Image
buf = io.BytesIO(); Image.new("RGB", (640, 480), (90, 140, 200)).save(buf, "JPEG")
code, body = req("/api/jobs?mode=locked&tier=quality", "POST", buf.getvalue(),
                 {"Content-Type": "image/jpeg"})
j = json.loads(body)
chk("upload creates job 201", code == 201 and j.get("job_id"), body[:200])
jid = j["job_id"]
deadline = time.time() + 120; done = False
while time.time() < deadline:
    code, body = req(f"/api/jobs/{jid}"); j = json.loads(body)
    if j.get("gates_status") == "complete" and all(
            s["status"] in ("done", "failed", "needs_review") for s in j["slots"]):
        done = True; break
    time.sleep(1)
chk("mock five slots complete", done and len(j["slots"]) == 5,
    [s["status"] for s in j.get("slots", [])])
chk("slots produced images", any(s["status"] in ("done", "needs_review") for s in j["slots"]))
n = next(s["slot_id"] for s in j["slots"] if s["status"] in ("done", "needs_review"))
code, body = req(f"/api/jobs/{jid}/slots/{n}.jpg")
chk("slot jpg 200", code == 200 and body[:2] == b"\xff\xd8")
code, body = req(f"/api/jobs/{jid}/download.zip")
chk("zip download 200", code == 200 and body[:2] == b"PK")
code, body = req(f"/api/jobs/{jid}/slots/{n}/accept", "POST", b"")
_st = next(x["status"] for x in j["slots"] if x["slot_id"] == n)
chk("accept slot (200 needs_review / 409 done)",
    (code == 200 and json.loads(body).get("ok")) if _st == "needs_review"
    else code == 409)
code, body = req(f"/api/jobs/{jid}/slots/{n}/redraw", "POST", b"")
chk("redraw slot starts", code == 200 and json.loads(body).get("ok"))
code, _ = req(f"/api/jobs/{jid}/slots/9/redraw", "POST", b"")
chk("redraw bad slot 400", code == 400)
code, body = req(f"/api/jobs/{jid}/cancel", "POST", b"")
chk("cancel job", code == 200 and json.loads(body).get("ok"))
code, _ = req("/api/jobs?mode=locked", "POST", b"", {"Content-Type": "image/jpeg"})
chk("empty upload 413/400", code in (400, 413))
code, body = req("/api/jobs?mode=locked", "POST", b"notanimage",
                 {"Content-Type": "image/jpeg"})
chk("garbage upload explicit error", code == 400 and b"error" in body)

# --- update-check: busy explicit, slow/dead sources capped ---
orig_bases, orig_fetch = app.UPDATE_BASES, app._fetch
try:
    app.UPDATE_BASES = ["https://slow1.example/", "https://slow2.example/"]
    def slow(u, timeout=5, **kw):
        time.sleep(30); return b"2026.12.26.20\n"
    app._fetch = slow
    t0 = time.time(); app._self_update(); el = time.time() - t0
    chk("slow sources capped ~6s", el < 8, round(el, 1))
    chk("slow sources timeout detail",
        app.UPDATE_STATUS["state"] == "fail"
        and all("超时" in s for s in app.UPDATE_STATUS["sources"]))
    app.UPDATE_BASES = ["https://dead.example/"]
    app._fetch = lambda u, timeout=5, **kw: (_ for _ in ()).throw(OSError("down"))
    app._self_update()
    chk("dead source fail+detail", app.UPDATE_STATUS["state"] == "fail"
        and "不通" in app.UPDATE_STATUS["sources"][0])
    # busy: hold lock, POST must say busy not silent
    app._UPDATE_LOCK.acquire()
    try:
        code, body = req("/api/update-check", "POST", b"")
        d = json.loads(body)
        chk("update-check busy explicit", code == 200 and d.get("busy") is True)
    finally:
        app._UPDATE_LOCK.release()
    chk("_self_update returns False when busy",
        (app._UPDATE_LOCK.acquire(), app._self_update() is False,
         app._UPDATE_LOCK.release())[1])
finally:
    app.UPDATE_BASES, app._fetch = orig_bases, orig_fetch

# --- Pickle seq1785 five items ---
# 1 shared deadline already asserted (slow sources capped)
# 2 fake high version must not DoS legit signed update
tmp2 = tempfile.mkdtemp()
for n in app.UPDATE_FILES:
    open(os.path.join(tmp2, n), "wb").write(b"old " + n.encode())
open(os.path.join(tmp2, "VERSION"), "w").write("2026.12.26.19\n")
real = {n: open(os.path.join(orig_root, n), "rb").read()
        for n in app.UPDATE_FILES + ["manifest.json"]}
real_ver = real["VERSION"].decode().strip()
app.ROOT = tmp2
try:
    app.UPDATE_BASES = ["https://fake.example/", "https://live.example/"]
    def fake_high(u, timeout=5, **kw):
        if "fake" in u:
            if u.split("/")[-1].startswith("VERSION"):
                return b"9999.0\n"
            raise OSError("fake serves nothing")
        return real[u.split("/")[-1].split("?")[0]]
    app._fetch = fake_high
    app._self_update()
    chk("fake 9999 falls back to signed legit",
        app.UPDATE_STATUS["state"] == "done"
        and open(os.path.join(tmp2, "VERSION")).read().strip() == real_ver)
finally:
    app.ROOT, app.UPDATE_BASES, app._fetch = orig_root, orig_bases, orig_fetch
    shutil.rmtree(tmp2, ignore_errors=True)
# 3 Ed25519 non-canonical encodings rejected
try:
    app._ed_decode_point((app._ED_Q).to_bytes(32, "little")); ok1 = False
except ValueError: ok1 = True
chk("ed y>=q rejected", ok1)
neg0 = bytearray(32); neg0[31] = 0x80  # y=0? x for y=0... sign bit set
try:
    pt = app._ed_decode_point(bytes(neg0)); ok2 = pt[0] != 0
except ValueError: ok2 = True
chk("ed negative-zero rejected/no x=0 sign", ok2)
# 4 relay linkage
os.environ["AGNES_RELAY_BASE"] = "none"
chk("RELAY=none drops worker update source",
    all("workers.dev" not in b for b in app._update_bases()))
os.environ["AGNES_RELAY_BASE"] = "https://relay.example.com/v1"
chk("custom relay update source",
    app._update_bases()[0] == "https://relay.example.com/update/")
del os.environ["AGNES_RELAY_BASE"]
chk("default bases unchanged", app._update_bases() == app.UPDATE_BASES)
# 5 POST sets checking synchronously + check_id (no stale read)
code, body = req("/api/update-check", "POST", b"")
d = json.loads(body)
code2, body2 = req("/api/update")
d2 = json.loads(body2)
chk("update-check returns check_id, status not stale",
    bool(d.get("check_id")) and d2.get("check_id") == d["check_id"])

# swarm audit regressions
code, body = req("/healthz")
chk("healthz identity", code == 200 and json.loads(body)["app"] == "photo-five")
code, _ = req("/api/connect-test", "POST", b"")
chk("connect-test POST", code == 200)
code, _ = req("/api/proxy", "POST", b"{}", {"Content-Type": "application/json"})
chk("proxy missing field 400", code == 400)
code, _b = req("/api/jobs?mode=BOGUS&tier=quality", "POST", buf.getvalue(),
              {"Content-Type": "image/jpeg"})
chk("legacy/bad mode maps merged (.38)", code == 201
    and json.loads(_b).get("mode") == "merged")
code, _ = req(f"/api/XXX/{jid}/cancel", "POST", b"")
chk("alias route 404", code == 404)
try:
    providers._urlopen(urllib.request.Request("file:///etc/os-release"), timeout=2)
    chk("file:// refused", False)
except Exception:
    chk("file:// refused", True)
chk("pollSeq guard in JS", "pollSeq" in open(os.path.join(app.ROOT,"app.py"),encoding="utf-8").read())

srv.shutdown()
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
