import os, stat, sys, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir(os.path.dirname(os.path.abspath(__file__)))
import app

# .32: planner wait is plain PLAN_WAIT_S again (no budget fn)
assert not hasattr(app, "_plan_budget_s")
src = open("app.py", encoding="utf-8").read()
assert "timeout = PLAN_WAIT_S" in src
assert "PLAN_WAIT_S + 1" in src
assert "review_wait = REVIEW_WAIT_S" in src

# .env proxy saver tightens a pre-existing 0644 file to 0600
# (.31 fix kept after the key endpoint removal)
if os.name != "nt":
    with tempfile.TemporaryDirectory() as d:
        envp = os.path.join(d, ".env")
        open(envp, "w").write("AGNES_API_KEY=keepme\n")
        os.chmod(envp, 0o644)
        app._save_proxy_env("none", root=d)
        mode = stat.S_IMODE(os.stat(envp).st_mode)
        assert mode == 0o600, oct(mode)
        assert "keepme" in open(envp).read()

# CSRF guard on POSTs (same _post gate as /api/proxy)
class H(dict):
    def get(self, k, d=None):
        return super().get(k, d)


assert app._local_request_ok(
    H(Host="127.0.0.1:8765", Origin="http://127.0.0.1:8765"), 8765)
assert not app._local_request_ok(
    H(Host="127.0.0.1:8765", Origin="https://evil.example"), 8765)
assert not app._local_request_ok(
    H(Host="127.0.0.1:8765", **{"Sec-Fetch-Site": "cross-site"}), 8765)
print("test_v31 PASS")
