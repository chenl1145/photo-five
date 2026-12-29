#!/usr/bin/env python3
"""Publish-side: build signed manifest.json for the update set.
Private key stays OUTSIDE the repo (~/workspace/photo-five-update-signing.key);
app.py embeds only the Ed25519 public key. Run after bumping VERSION,
before pushing files (manifest.json pushed with the set)."""
import hashlib, json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from ed_sign import _signature, _publickey
ROOT = os.path.dirname(os.path.abspath(__file__))
FILES = ["app.py","providers.py","pipeline.py","fusion_v3.py","shots_v4.py",
         "error_rules.py","hedge.py","lockback.py","scene_check.py",
         "README.md","VERSION"]
version = open(os.path.join(ROOT,"VERSION")).read().strip()
files = {n: hashlib.sha256(open(os.path.join(ROOT,n),"rb").read()).hexdigest()
         for n in FILES}
payload = json.dumps({"version":version,"files":files},
                     sort_keys=True, separators=(",",":")).encode()
sk = bytes.fromhex(open(os.path.expanduser(
    "~/workspace/photo-five-update-signing.key")).read().strip())
pk = _publickey(sk)
assert pk.hex() == "14bb4422bd867c14bceda0b9cdfec89e8a6684ee73b052a46f928352aa6bb930", "signing key does not match embedded pubkey"
for n in FILES:
    if n.endswith(".py"):
        compile(open(os.path.join(ROOT, n), encoding="utf-8").read(), n, "exec")
sig = _signature(payload, sk, pk).hex()
out = {"version":version,"files":files,"sig":sig}
_tmp = os.path.join(ROOT, "manifest.json.tmp")
with open(_tmp, "w", encoding="utf-8") as fh:
    fh.write(json.dumps(out, indent=1, sort_keys=True)+"\n")
    fh.flush(); os.fsync(fh.fileno())
os.replace(_tmp, os.path.join(ROOT, "manifest.json"))
print("manifest", version, "sig", sig[:16]+"...")
