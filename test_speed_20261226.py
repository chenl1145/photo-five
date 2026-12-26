"""Speed fixes 2026-12-26: upload downscale, bounded semaphore,
.cn quick-fail only, DETR parallel. Offline, mocked network."""
import io, json, os, sys, threading, time
sys.path.insert(0, '.')
os.environ['PHOTO_FIVE_PROXY'] = 'none'  # mocks assume direct route
from PIL import Image
import providers
from providers import AgnesProvider, ProviderError

fails = []
def check(name, cond):
    print(('PASS' if cond else 'FAIL'), name)
    if not cond: fails.append(name)

# 1. 1K cap (owner 2026-12-26 speed first): 2400px base -> size 1K,
# upload downscaled to <=1280px, data URI much smaller.
# Transport is manual http.client now (connect/read split), so
# mock _tls_connect + HTTPSConnection, not urlopen.
captured = {}
class FakeSock:
    def settimeout(self, t): captured['read_timeout'] = t
    def close(self): pass
class FakeHTTPSConn:
    def __init__(self, host, timeout=None):
        captured['host'] = host; self.sock = None
    def request(self, method, path, body=None, headers=None):
        captured['body'] = json.loads(body.decode())
        captured['path'] = path
    def getresponse(self):
        buf = io.BytesIO(); Image.new('RGB', (64, 48)).save(buf, 'JPEG')
        import base64
        payload = json.dumps({'data': [{'b64_json': base64.b64encode(buf.getvalue()).decode()}]}).encode()
        return type('R', (), {'status': 200, 'read': lambda self: payload})()
    def close(self): pass
orig_tls = providers._tls_connect
orig_conn = providers.http.client.HTTPSConnection
providers._tls_connect = lambda host, port, ct, proxy: FakeSock()
providers.http.client.HTTPSConnection = FakeHTTPSConn
AgnesProvider._endpoint_cache = None
try:
    p = AgnesProvider(timeout=55)
    p.keys = ['k1']; p.key = 'k1'
    big = Image.new('RGB', (2400, 1772), (120, 130, 140))
    p.edit(big, 'x', slot=0)
    uri = captured['body']['extra_body']['image'][0]
    check('size tier capped 1K for 2400 base', captured['body']['size'] == '1K')
    check('upload data URI < 400KB (was ~1010KB)', len(uri) < 400_000)
    import base64 as _b64
    _up = Image.open(io.BytesIO(_b64.b64decode(uri.split(',', 1)[1])))
    check('upload long edge <=1280', max(_up.size) <= 1280)
    check('upload aspect preserved', abs(_up.size[0] / _up.size[1] - 2400 / 1772) < 0.01)
    check('read timeout stays 55 (generation not mis-killed)',
          captured.get('read_timeout') == 55)
    check('diag has endpoint/connect_ms/gen_ms',
          p.last_diag and p.last_diag['endpoint'] and
          p.last_diag['connect_ms'] is not None and
          p.last_diag['gen_ms'] is not None)
    small = Image.new('RGB', (513, 379), (120, 130, 140))
    p.edit(small, 'x', slot=0)
    check('small base stays 1K', captured['body']['size'] == '1K')
    _src = open('providers.py').read()
    check('no 2K/3K/4K tier literal left',
          all(t not in _src for t in ('"2K"', '"3K"', '"4K"')))
finally:
    providers._tls_connect = orig_tls
    providers.http.client.HTTPSConnection = orig_conn
    AgnesProvider._endpoint_cache = None

# 2. bounded semaphore: all keys saturated -> raises fast, no hang
p = AgnesProvider(timeout=55)
p.keys = ['ka', 'kb']; p.key = 'ka'
sems = [AgnesProvider._sem(k) for k in p.keys]
for s in sems:
    while s.acquire(blocking=False): pass
t0 = time.time()
try:
    p.edit(Image.new('RGB', (100, 100)), 'x', slot=0, pool_wait_s=0.6)
    check('saturated pool raises', False)
except ProviderError as e:
    check('saturated pool raises retryable', e.retryable)
check('saturated wait bounded (injected 0.6s)', time.time() - t0 < 2)
for s in sems:
    for _ in range(2): s.release()

# 2b. Cue seq1728: global deadline -- 5 keys all saturated must
# still total <=8s (old per-key timeouts summed to 17s)
p5 = AgnesProvider(timeout=55)
p5.keys = [f'ksat{i}' for i in range(5)]; p5.key = p5.keys[0]
sems5 = [AgnesProvider._sem(k) for k in p5.keys]
for s in sems5:
    while s.acquire(blocking=False): pass
t0 = time.time()
try:
    p5.edit(Image.new('RGB', (100, 100)), 'x', slot=0, pool_wait_s=1.0)
    check('5-key saturated raises', False)
except ProviderError as e:
    check('5-key saturated raises retryable', e.retryable)
_el = time.time() - t0
check(f'5-key saturated total wait <= injected 1.0s+slack (was {_el:.1f}s)', _el <= 1.6)
import inspect
check('default pool wait still 8s global cap',
      inspect.signature(AgnesProvider.edit).parameters['pool_wait_s'].default == 8.0)
for s in sems5:
    for _ in range(2): s.release()

# 2d. Cue seq1738: mixed busy/idle -- deadline expires while probing
# busy keys, a later free key must still be taken non-blocking
# instead of wrongly raising saturated / falling back to CF
pm = AgnesProvider(timeout=55)
pm.keys = [f'kmix{i}' for i in range(5)]; pm.key = pm.keys[0]
sems_m = [AgnesProvider._sem(k) for k in pm.keys]
for s in sems_m[:4]:
    while s.acquire(blocking=False): pass
pm._edit_key = lambda key, img, prompt: ('ok', key)
t0 = time.time()
try:
    _r = pm.edit(Image.new('RGB', (100, 100)), 'x', slot=0, pool_wait_s=0.9)
    check('mixed busy/idle takes later free key after deadline',
          _r == ('ok', 'kmix4'))
except ProviderError as e:
    check(f'mixed busy/idle takes later free key (raised {e})', False)
check('mixed busy/idle total wait <=2s (injected deadline)', time.time() - t0 <= 2)
for s in sems_m[:4]:
    for _ in range(2): s.release()

# 2c. Cue seq1728: clean attempt slots never repeat under
# concurrent hedge calls
import app as _app
_slots = _app._AttemptSlots()
_got = []
def _take_many():
    for _ in range(50):
        _got.append(_slots.take())
_threads = [threading.Thread(target=_take_many) for _ in range(8)]
for _t in _threads: _t.start()
for _t in _threads: _t.join()
check('attempt slots unique under concurrency',
      sorted(_got) == list(range(400)))

# 3. Endpoint probe race + connect fast-fail (2026-12-26 user
# WinError 10060): .com dead, .cn alive -> .cn wins, no POST
# burned on the probe; both hanging -> kind=connect within the
# probe budget, not 55s/hedge-stacked.
def _race_tls(host, port, ct, proxy):
    if host.endswith('.com'):
        raise OSError('simulated 10060 connect timeout')
    return FakeSock()
providers._tls_connect = _race_tls
AgnesProvider._endpoint_cache = None
try:
    pr = AgnesProvider(timeout=55); pr.keys = ['kr']; pr.key = 'kr'
    base, sock, ms, proxy = pr._pick_endpoint()
    check('probe race picks surviving .cn endpoint',
          base.endswith('agnes-ai.cn/v1') and sock is not None)
    sock.close()
    base2, sock2, _, _ = pr._pick_endpoint()
    check('probe winner cached (no re-probe, fresh connect)',
          base2 == base and sock2 is None)
finally:
    providers._tls_connect = orig_tls
    AgnesProvider._endpoint_cache = None

def _hang_tls(host, port, ct, proxy):
    time.sleep(10)  # connect hang: race deadline must abandon it
    return FakeSock()
providers._tls_connect = _hang_tls
AgnesProvider._endpoint_cache = None
try:
    ph = AgnesProvider(timeout=55); ph.keys = ['kh']; ph.key = 'kh'
    ph.probe_timeout = 0.5
    t0 = time.time()
    try:
        ph.edit(Image.new('RGB', (100, 100)), 'x', slot=0)
        check('connect hang raises', False)
    except ProviderError as e:
        check('connect hang raises kind=connect retryable',
              e.kind == 'connect' and e.retryable)
    check(f'connect hang fast-fails <2s (was {time.time()-t0:.1f}s)',
          time.time() - t0 < 2)
finally:
    providers._tls_connect = orig_tls
    AgnesProvider._endpoint_cache = None

# 3b. Proxy resolution: explicit override, creds never displayed
os.environ['PHOTO_FIVE_PROXY'] = 'http://user:secret@127.0.0.1:7890'
check('PHOTO_FIVE_PROXY override honoured',
      providers.resolve_proxy('apihub.agnes-ai.com')
      == 'http://user:secret@127.0.0.1:7890')
check('proxy display strips credentials',
      providers.proxy_display(providers.resolve_proxy())
      == 'http://127.0.0.1:7890')
os.environ['PHOTO_FIVE_PROXY'] = 'none'
check('PHOTO_FIVE_PROXY=none forces direct',
      providers.resolve_proxy('apihub.agnes-ai.com') is None)

# 3c. Batch circuit breaker: connect failure trips it, remaining
# Agnes calls raise instantly (no hedge, no re-probe)
import app as _app2, tempfile
_job = _app2.FusionJob('test-breaker', tempfile.mkdtemp())
_job.base = Image.new('RGB', (100, 100))
class _DownAG:
    last_diag = {'provider': 'agnes', 'endpoint': None,
                 'connect_ms': None, 'gen_ms': None,
                 'proxy': 'direct', 'error': 'probe: dead'}
    def __init__(self, timeout=None): pass
    def edit(self, *a, **k):
        raise ProviderError('probe dead', retryable=True,
                            kind='connect')
_orig_ag = _app2._AG
_app2._AG = _DownAG
try:
    try:
        _job._agnes_plain('shot', slot=0)
    except ProviderError:
        pass
    check('connect failure trips batch breaker',
          _job._agnes_down.is_set())
    t0 = time.time()
    try:
        _job._provider_edit('agnes', 'shot', 1)
        check('breaker-open Agnes raises', False)
    except ProviderError as e:
        check('breaker-open Agnes raises kind=connect instantly',
              e.kind == 'connect' and time.time() - t0 < 0.5)
finally:
    _app2._AG = _orig_ag

# 4. Cloudflare fallback output: request width/height AND actual
# returned image size, distinguished (Cue seq1741). Mock returns
# a real 1024x752 image; request must ask 1024 long edge even for
# a small 352x256 base (old no-upscale rule returned 352x256 --
# the user's screenshot). Input reference stays <512.
cf_captured = {}
class CFFakeResp:
    headers = type('H', (), {'get_content_type': staticmethod(lambda: 'application/json')})()
    def __enter__(self): return self
    def __exit__(self, *a): pass
    def read(self):
        buf = io.BytesIO(); Image.new('RGB', (1024, 752)).save(buf, 'JPEG')
        import base64
        return json.dumps({'result': {'image': base64.b64encode(buf.getvalue()).decode()}}).encode()
def cf_fake_urlopen(req, timeout=None):
    cf_captured['data'] = req.data
    return CFFakeResp()
orig_urlopen = providers._urlopen
providers._urlopen = cf_fake_urlopen
try:
    import re
    cf = providers.CloudflareProvider()
    cf.account = 'acct'; cf.token = 'tok'
    out = cf.edit(Image.new('RGB', (2400, 1772), (120, 130, 140)), 'x', slot=0)
    _w = int(re.search(rb'name="width"\r\n\r\n(\d+)', cf_captured['data']).group(1))
    _h = int(re.search(rb'name="height"\r\n\r\n(\d+)', cf_captured['data']).group(1))
    check('CF request size long edge ==1024 (2400 base)', max(_w, _h) == 1024)
    check('CF actual returned size ==1024x752 (mock)', out.size == (1024, 752))
    out2 = cf.edit(Image.new('RGB', (352, 256), (120, 130, 140)), 'x', slot=0)
    _w2 = int(re.search(rb'name="width"\r\n\r\n(\d+)', cf_captured['data']).group(1))
    _h2 = int(re.search(rb'name="height"\r\n\r\n(\d+)', cf_captured['data']).group(1))
    check('CF request size long edge ==1024 (small 352 base, no 352 out)',
          max(_w2, _h2) == 1024 and _w2 == 1024)
    check('CF actual returned long edge ==1024 (small base)',
          max(out2.size) == 1024)
    check('CF diag records actual out size',
          cf.last_diag and cf.last_diag['out'] == [1024, 752])
finally:
    providers._urlopen = orig_urlopen

# 5. low_res gate aligned to 1K cap: intended 1K/CF output on a
# 2400 base must not flag; truly degraded output still flags;
# small-base behaviour unchanged
import error_rules
_big_base = Image.new('RGB', (2400, 1773), (120, 130, 140))
def _low_res(img, base):
    return any(x.startswith('low_res_fallback')
               for x in error_rules.gate_slot(img, base))
check('Agnes 1K 1152x864 on 2400 base not low_res',
      not _low_res(Image.new('RGB', (1152, 864), (120, 130, 140)), _big_base))
check('CF 1024x752 on 2400 base not low_res',
      not _low_res(Image.new('RGB', (1024, 752), (120, 130, 140)), _big_base))
check('degraded 800x600 on 2400 base still low_res',
      _low_res(Image.new('RGB', (800, 600), (120, 130, 140)), _big_base))
check('small base 368x480 vs 400x500 still low_res',
      _low_res(Image.new('RGB', (368, 480)), Image.new('RGB', (400, 500))))

print('ALL PASS' if not fails else f'FAILURES {fails}')
sys.exit(1 if fails else 0)
