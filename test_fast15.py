"""Fastest tier .15 (2026-12-26): race stages, socks _urlopen,
per-host NO_PROXY, diag=earliest success, upload 1024/q80,
clean speculative constants. Offline mocks."""
import io, json, os, sys, threading, time
sys.path.insert(0, '.')
os.environ['PHOTO_FIVE_PROXY'] = 'none'
from PIL import Image
import providers, app
from providers import AgnesProvider

fails = []
def check(name, cond):
    print(('PASS' if cond else 'FAIL'), name)
    if not cond: fails.append(name)

check('fast tier CF first, Agnes at 6s / Agnes dup 16s / clean hedge 10s',
      app.RACE_AGNES_AFTER_S == 6.0 and app.RACE_AGNES_DUP_AFTER_S == 16.0
      and app.CLEAN_HEDGE_AFTER_S == 10.0)
check('.16 quality default constants: 3 keys t0, CF hedge 20s',
      app.RACE_AGNES_KEYS == 3 and app.RACE_CF_HEDGE_AFTER_S == 20.0)
_src = open('providers.py').read()
check('upload cap 1024/q80', 'max(w, h) > 1024' in _src
      and 'quality=80' in _src)
check('per-key cap default 6 (.16 race)',
      '"AGNES_PER_KEY_CONCURRENCY", "6"' in _src)
check('keep-alive pool present', '_pool_put' in _src and 'warm_endpoint' in _src)

# socks5 _urlopen goes through tunnel, not ProxyHandler
os.environ['PHOTO_FIVE_PROXY'] = 'socks5://127.0.0.1:1080'
class FakeSock:
    def settimeout(self, t): pass
    def close(self): pass
class FakeConn:
    def __init__(self, host, timeout=None): self.sock = None
    def request(self, method, path, body=None, headers=None):
        FakeConn.path = path
    def getresponse(self):
        import email.message
        hdrs = email.message.Message()
        hdrs['Content-Type'] = 'application/json'
        return type('R', (), {'status': 200, 'headers': hdrs,
                              'read': lambda self: b'{"ok":1}'})()
    def close(self): pass
orig_tls, orig_conn = providers._tls_connect, providers.http.client.HTTPSConnection
providers._tls_connect = lambda h, p, ct, proxy: FakeSock()
providers.http.client.HTTPSConnection = FakeConn
try:
    import urllib.request
    req = urllib.request.Request('https://api.cloudflare.com/x',
                                 data=b'{}', method='POST')
    with providers._urlopen(req, timeout=5) as r:
        check('socks5 _urlopen tunnel response', r.read() == b'{"ok":1}')
finally:
    providers._tls_connect, providers.http.client.HTTPSConnection = orig_tls, orig_conn
os.environ['PHOTO_FIVE_PROXY'] = 'none'

# per-host NO_PROXY: .com bypass, .cn proxied (Pickle seq1757)
os.environ.pop('PHOTO_FIVE_PROXY', None)
os.environ['https_proxy'] = 'http://127.0.0.1:7890'
os.environ['no_proxy'] = 'apihub.agnes-ai.com'
try:
    check('NO_PROXY .com direct',
          providers.resolve_proxy('apihub.agnes-ai.com') is None)
    check('NO_PROXY .cn still proxied',
          providers.resolve_proxy('apihub.agnes-ai.cn')
          == 'http://127.0.0.1:7890')
finally:
    os.environ.pop('https_proxy', None); os.environ.pop('no_proxy', None)
    os.environ['PHOTO_FIVE_PROXY'] = 'none'

# race: slow Agnes, CF hedge wins; diag = CF (earliest success)
app.RACE_AGNES_AFTER_S = 0.2; app.RACE_AGNES_DUP_AFTER_S = 5.0
app.RACE_MAX_WAIT_S = 5.0
class SlowAG:
    def __init__(self, timeout=55): self.last_diag = None
    def edit(self, base, prompt, slot=0):
        time.sleep(1.2)
        self.last_diag = {'provider': 'agnes', 'gen_ms': 1200}
        return Image.new('RGB', (10, 10), (255, 0, 0))
class FastCF:
    def __init__(self): self.last_diag = None
    def available(self): return True
    def edit(self, base, prompt):
        time.sleep(0.1)
        self.last_diag = {'provider': 'cloudflare', 'gen_ms': 100}
        return Image.new('RGB', (10, 10), (0, 255, 0))
orig_ag, orig_cf = app._AG, app._CF
app._AG, app._CF = SlowAG, FastCF
try:
    import tempfile
    job = app.FusionJob('t15', tempfile.mkdtemp(), speed_tier='fast')
    job.base = Image.new('RGB', (100, 80))
    t0 = time.time()
    img = job._provider_edit('agnes', 'shot', 0)
    dt = time.time() - t0
    check('CF hedge wins race <1s', dt < 1.0)
    check('winner is CF image', img.getpixel((0, 0)) == (0, 255, 0))
    check('diag is earliest success (CF, not _sink[-1] loser)',
          (job._diag_tls.diag or {}).get('provider') == 'cloudflare')
    # CF slow -> Agnes hedge at stage2 wins
    class SlowCF(FastCF):
        def edit(self, base, prompt):
            time.sleep(1.2)
            self.last_diag = {'provider': 'cloudflare', 'gen_ms': 1200}
            return Image.new('RGB', (10, 10), (0, 255, 0))
    app._CF = SlowCF
    class FastAG(SlowAG):
        def edit(self, base, prompt, slot=0):
            self.last_diag = {'provider': 'agnes', 'gen_ms': 10}
            return Image.new('RGB', (10, 10), (255, 0, 0))
    app._AG = FastAG
    img = job._provider_edit('agnes', 'shot', 1)
    check('Agnes hedge wins over slow CF, diag agnes',
          img.getpixel((0, 0)) == (255, 0, 0)
          and (job._diag_tls.diag or {}).get('provider') == 'agnes')
finally:
    app._AG, app._CF = orig_ag, orig_cf
    app.RACE_AGNES_AFTER_S = 6.0; app.RACE_AGNES_DUP_AFTER_S = 16.0
    app.RACE_MAX_WAIT_S = 56.0

# Cue seq1760: PROXY=none forces direct (empty ProxyHandler),
# CF output enforced 1024, update VERSION-last + rollback
check('proxy none explicit direct opener',
      'ProxyHandler({})' in open('providers.py').read())
check('update VERSION last + rollback',
      '_order = [n for n in UPDATE_FILES if n != "VERSION"]'
      in open('app.py').read())
import base64 as _b64
class _CFResp:
    headers = type('H', (), {'get_content_type':
                              lambda self: 'application/json'})()
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def read(self):
        buf = io.BytesIO()
        Image.new('RGB', (352, 256)).save(buf, 'JPEG')
        return json.dumps({'result': {'image': _b64.b64encode(
            buf.getvalue()).decode()}}).encode()
_orig_urlopen = providers._urlopen
providers._urlopen = lambda req, timeout: _CFResp()
try:
    cf = providers.CloudflareProvider()
    cf.account, cf.token = 'a', 't'
    out = cf.edit(Image.new('RGB', (352, 256)), 'x')
    check('CF small return enforced to 1024 long edge',
          max(out.size) == 1024 and cf.last_diag['out'][0] == 1024
          and cf.last_diag['requested_out'][0] == 1024)
finally:
    providers._urlopen = _orig_urlopen

print('FAILURES:', fails if fails else 'none')
sys.exit(1 if fails else 0)
