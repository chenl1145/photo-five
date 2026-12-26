"""Update .20: parallel sources, signed manifest, manual check."""
import json, os, shutil, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import app

fails = []
def chk(name, cond):
    print(("PASS " if cond else "FAIL ") + name)
    if not cond: fails.append(name)

# manifest gate
staged = {n: open(os.path.join(app.ROOT, n), "rb").read()
          for n in app.UPDATE_FILES}
man = open(os.path.join(app.ROOT, "manifest.json"), "rb").read()
ver = staged["VERSION"].decode().strip()
chk("manifest ok", app._manifest_ok(man, staged, ver))
bad = dict(staged); bad["app.py"] = bad["app.py"] + b"#x"
chk("tampered file rejected", not app._manifest_ok(man, bad, ver))
chk("wrong version rejected", not app._manifest_ok(man, staged, "9.9.9"))
m2 = json.loads(man); m2["sig"] = "00" * 64
chk("bad sig rejected", not app._manifest_ok(
    json.dumps(m2).encode(), staged, ver))
chk("garbage manifest rejected",
    not app._manifest_ok(b"nope", staged, ver))

# mock-source update run in a temp ROOT
tmp = tempfile.mkdtemp()
for n in app.UPDATE_FILES:
    open(os.path.join(tmp, n), "wb").write(b"old " + n.encode())
open(os.path.join(tmp, "VERSION"), "w").write("2026.12.26.19\n")
orig_root, orig_bases, orig_fetch = app.ROOT, app.UPDATE_BASES, app._fetch
app.ROOT = tmp
try:
    # all sources dead -> fail with per-source detail, files untouched
    app.UPDATE_BASES = ["https://dead1.example/", "https://dead2.example/"]
    app._fetch = lambda u, timeout=8: (_ for _ in ()).throw(OSError("down"))
    app._self_update()
    chk("all dead -> fail state", app.UPDATE_STATUS["state"] == "fail")
    chk("all dead -> per-source detail",
        len(app.UPDATE_STATUS["sources"]) == 2
        and all("不通" in s for s in app.UPDATE_STATUS["sources"]))
    chk("all dead -> VERSION untouched",
        open(os.path.join(tmp, "VERSION")).read().strip()
        == "2026.12.26.19")
    # one live source serving the real signed set -> updates whole set
    real = {n: open(os.path.join(orig_root, n), "rb").read()
            for n in app.UPDATE_FILES + ["manifest.json"]}
    app.UPDATE_BASES = ["https://dead.example/", "https://live.example/"]
    def fake_fetch(u, timeout=8):
        if "dead" in u: raise OSError("down")
        name = u.split("/")[-1].split("?")[0]
        return real[name]
    app._fetch = fake_fetch
    app._self_update()
    chk("single live -> done", app.UPDATE_STATUS["state"] == "done")
    chk("single live -> VERSION updated",
        open(os.path.join(tmp, "VERSION")).read().strip() == ver)
    chk("single live -> app.py replaced",
        open(os.path.join(tmp, "app.py"), "rb").read() == real["app.py"])
    # poisoned set (tampered app.py, valid manifest) -> rejected
    open(os.path.join(tmp, "VERSION"), "w").write("2026.12.26.19\n")
    poison = dict(real); poison["app.py"] = real["app.py"] + b"\n#evil\n"
    app._fetch = lambda u, timeout=8: poison[
        u.split("/")[-1].split("?")[0]]
    app.UPDATE_BASES = ["https://live.example/"]
    app._self_update()
    chk("poisoned -> fail", app.UPDATE_STATUS["state"] == "fail")
    chk("poisoned -> VERSION untouched",
        open(os.path.join(tmp, "VERSION")).read().strip()
        == "2026.12.26.19")
    # mirror lagging behind local -> ok, says source max
    app._fetch = lambda u, timeout=8: b"2026.12.25.11\n"
    app._self_update()
    chk("lagging mirror -> ok", app.UPDATE_STATUS["state"] == "ok")
finally:
    app.ROOT, app.UPDATE_BASES, app._fetch = orig_root, orig_bases, orig_fetch
    shutil.rmtree(tmp, ignore_errors=True)

chk("relay source first", "workers.dev/update/" in app.UPDATE_BASES[0])
chk("7 sources", len(app.UPDATE_BASES) == 7)
print("FAILURES:", fails if fails else "none")
sys.exit(1 if fails else 0)
