"""Race .16 (2026-12-26 owner: Agnes first, CF fallback only).
Quality tier default: 3 Agnes keys at t0 per slot, CF delayed
hedge; all-Agnes fast-fail -> CF immediately. Fast tier keeps
.15 CF-first. Clean 3-key race. Offline mocks."""
import os, sys, tempfile, threading, time
sys.path.insert(0, '.')
os.environ['PHOTO_FIVE_PROXY'] = 'none'
from PIL import Image
import app

fails = []
def check(name, cond):
    print(('PASS' if cond else 'FAIL'), name)
    if not cond: fails.append(name)

check('default tier quality (Agnes first)',
      app.FusionJob('q', tempfile.mkdtemp()).speed_tier == 'quality')
check('bogus tier falls back quality',
      app.FusionJob('q2', tempfile.mkdtemp(),
                    speed_tier='bogus').speed_tier == 'quality')
check('meta records tier',
      app.FusionJob('q3', tempfile.mkdtemp(),
                    speed_tier='fast').meta['speed_tier'] == 'fast')
_page = app.PAGE
check('UI labels 稳质档 default checked + 最快档 opt-in',
      'value=quality checked' in _page and '稳质档' in _page
      and 'value=fast' in _page and '最快档' in _page)

calls = {'agnes': [], 'cf': 0}
lock = threading.Lock()
class AG:
    delay = 0.3
    fail = False
    def __init__(self, timeout=55): self.last_diag = None
    def edit(self, base, prompt, slot=0):
        with lock: calls['agnes'].append(slot)
        time.sleep(self.delay)
        self.last_diag = {'provider': 'agnes', 'gen_ms': 300,
                          'key_idx': slot % 3}
        if self.fail:
            e = Exception('Agnes connect failed')
            e.kind = 'connect'
            raise e
        return Image.new('RGB', (10, 10), (255, 0, 0))
class CF:
    def __init__(self): self.last_diag = None
    def available(self): return True
    def edit(self, base, prompt):
        with lock: calls['cf'] += 1
        time.sleep(0.05)
        self.last_diag = {'provider': 'cloudflare', 'gen_ms': 50}
        return Image.new('RGB', (10, 10), (0, 255, 0))

orig_ag, orig_cf = app._AG, app._CF
app._AG, app._CF = AG, CF
old_hedge = app.RACE_CF_HEDGE_AFTER_S
try:
    # quality: 3 Agnes at t0 distinct keys, CF never fires
    app.RACE_CF_HEDGE_AFTER_S = 5.0
    job = app.FusionJob('r16', tempfile.mkdtemp())
    job.base = Image.new('RGB', (100, 80))
    t0 = time.time()
    img = job._provider_edit('agnes', 'shot', 0)
    dt = time.time() - t0
    time.sleep(0.4)  # let losers settle for call count
    check('quality winner Agnes', img.getpixel((0, 0)) == (255, 0, 0))
    check('quality 3 Agnes spawned distinct slots/keys',
          len(calls['agnes']) == 3
          and len({s % 3 for s in calls['agnes']}) == 3)
    check('quality CF not spawned', calls['cf'] == 0)
    check('quality race ~one delay not serial', dt < 0.9)
    d = job._diag_tls.diag or {}
    check('diag race counts', d.get('race_tier') == 'quality'
          and d.get('race_spawned') == {'agnes': 3, 'cloudflare': 0}
          and d.get('race_429') == 0)

    # quality slow Agnes -> CF hedge after delay wins
    calls['agnes'], calls['cf'] = [], 0
    AG.delay = 2.0
    app.RACE_CF_HEDGE_AFTER_S = 0.3
    t0 = time.time()
    img = job._provider_edit('agnes', 'shot', 1)
    dt = time.time() - t0
    check('CF hedge wins slow Agnes', img.getpixel((0, 0)) == (0, 255, 0)
          and dt < 1.2 and calls['cf'] == 1)

    # quality all Agnes fast-fail -> CF immediately, no hedge wait
    calls['agnes'], calls['cf'] = [], 0
    AG.delay, AG.fail = 0.05, True
    app.RACE_CF_HEDGE_AFTER_S = 30.0
    t0 = time.time()
    img = job._provider_edit('agnes', 'shot', 2)
    dt = time.time() - t0
    check('all-Agnes fail -> CF immediate',
          img.getpixel((0, 0)) == (0, 255, 0) and dt < 2.0)
    AG.fail = False

    # clean race helper: first success wins, 3 fired
    n = [0]
    def slow():
        with lock: n[0] += 1
        time.sleep(0.5); return 'slow'
    def fast():
        with lock: n[0] += 1
        return 'fast'
    t0 = time.time()
    check('_race_first first wins',
          app._race_first([slow, fast, slow], max_wait=5) == 'fast'
          and time.time() - t0 < 0.4)
    time.sleep(0.6)
    check('_race_first fired all 3', n[0] == 3)
    def boom429():
        e = Exception('HTTP 429'); e.status = 429; raise e
    def boom():
        raise ValueError('x')
    try:
        app._race_first([boom, boom429], max_wait=5)
        check('_race_first all fail prefers 429', False)
    except Exception as e:
        check('_race_first all fail prefers 429',
              getattr(e, 'status', None) == 429)
finally:
    app._AG, app._CF = orig_ag, orig_cf
    app.RACE_CF_HEDGE_AFTER_S = old_hedge


# --- Pickle seq1771 three ---
import providers as _prov
_src_app = open('app.py').read()
check('face_gate unreachable legacy removed',
      'legacy body below unreachable' not in _src_app)
check('race dup checks hedge_budget',
      'not self.hedge_budget.stopped' in _src_app)

# fast tier: CF fast-fail -> Agnes stage2, dup at stage3 still fires
app._AG, app._CF = AG, CF
AG.delay, AG.fail = 1.0, False
class FailCF(CF):
    def edit(self, base, prompt):
        with lock: calls['cf'] += 1
        raise ValueError('cf down')
app._CF = FailCF
_old = (app.RACE_AGNES_AFTER_S, app.RACE_AGNES_DUP_AFTER_S,
        app.RACE_MAX_WAIT_S)
app.RACE_AGNES_AFTER_S, app.RACE_AGNES_DUP_AFTER_S = 0.3, 0.6
app.RACE_MAX_WAIT_S = 5.0
try:
    calls['agnes'], calls['cf'] = [], 0
    jf = app.FusionJob('r16f', tempfile.mkdtemp(), speed_tier='fast')
    jf.base = Image.new('RGB', (100, 80))
    img = jf._provider_edit('agnes', 'shot', 0)
    time.sleep(0.2)
    check('CF fast-fail does not skip Agnes dup (2 Agnes spawned)',
          img.getpixel((0, 0)) == (255, 0, 0)
          and len(calls['agnes']) == 2)
    # 429 stops dup: Agnes stage2 fails 429, no stage3 spawn
    class AG429(AG):
        def edit(self, base, prompt, slot=0):
            with lock: calls['agnes'].append(slot)
            time.sleep(0.05)
            e = Exception('HTTP 429'); e.status = 429
            self.last_diag = {'provider': 'agnes'}
            raise e
    app._AG = AG429
    calls['agnes'], calls['cf'] = [], 0
    jf2 = app.FusionJob('r16f2', tempfile.mkdtemp(), speed_tier='fast')
    jf2.base = Image.new('RGB', (100, 80))
    try:
        jf2._provider_edit('agnes', 'shot', 0)
        check('429 stops Agnes dup spawn', False)
    except Exception:
        check('429 stops Agnes dup spawn (only 1 Agnes)',
              len(calls['agnes']) == 1 and jf2.hedge_budget.stopped)
finally:
    app._AG, app._CF = orig_ag, orig_cf
    (app.RACE_AGNES_AFTER_S, app.RACE_AGNES_DUP_AFTER_S,
     app.RACE_MAX_WAIT_S) = _old

# providers: cached endpoint connect fail -> reprobe other wins
import io as _io, json as _json, base64 as _b64
class _Sock:
    def settimeout(self, t): pass
    def close(self): pass
class _Conn:
    def __init__(self, host, timeout=None):
        self.host, self.sock = host, None
    def request(self, *a, **k): pass
    def getresponse(self):
        buf = _io.BytesIO(); Image.new('RGB', (8, 8)).save(buf, 'PNG')
        body = _json.dumps({'data': [{'b64_json': _b64.b64encode(
            buf.getvalue()).decode()}]}).encode()
        return type('R', (), {'status': 200, 'will_close': True,
                              'read': lambda self: body})()
    def close(self): pass
_pr = _prov.AgnesProvider(timeout=5)
_pr.keys = ['k1']; _pr.key = 'k1'
_picks = [('https://apihub.agnes-ai.com/v1', None, 1, None),
          ('https://apihub.agnes-ai.cn/v1', _Sock(), 2, None)]
_pr._pick_endpoint = lambda: _picks.pop(0)
_orig_tls = _prov._tls_connect
_orig_conn = _prov.http.client.HTTPSConnection
_prov._tls_connect = lambda *a: (_ for _ in ()).throw(
    OSError('dead route'))
_prov.http.client.HTTPSConnection = _Conn
try:
    _img = _pr.edit(Image.new('RGB', (64, 48)), 'x', slot=0)
    check('endpoint reprobe survivor .cn used',
          _img.size == (8, 8)
          and _pr.last_diag['endpoint'] == 'apihub.agnes-ai.cn')
finally:
    _prov._tls_connect = _orig_tls
    _prov.http.client.HTTPSConnection = _orig_conn

# Pickle seq1776 #1: race fan-out capped by configured keys
class _FakeAG:
    def __init__(self, keys): self.keys = keys
_real_AG = app._AG
for _keys, _want in (([], 1), (['a'], 1), (['a', 'b'], 2),
                     (['a', 'b', 'c', 'd'], 3)):
    app._AG = lambda timeout=55, k=_keys: _FakeAG(k)
    check(f'race fan-out cap keys={len(_keys)} -> {_want}',
          app._race_agnes_n() == _want)
app._AG = _real_AG

# Pickle seq1776 #2: late failed clean threads must not
# overwrite the winner's clean_diag
class _CleanAG:
    keys = ['a', 'b', 'c']
    def __init__(self, timeout=55):
        self.last_diag = None
    def edit(self, base, prompt, slot=None):
        if slot == 0:
            self.last_diag = {'winner': True}
            return Image.new('RGB', (64, 48))
        time.sleep(0.3)
        self.last_diag = {'winner': False}
        raise RuntimeError('late loser')
_job = app.FusionJob('cd', tempfile.mkdtemp())
_job.base = Image.new('RGB', (64, 48))
_real_detr = app._detr_person_count
app._AG = _CleanAG
app._detr_person_count = lambda img: 0
try:
    _job._do_clean_edit([(0, 0, 10, 10)], 0.5)
    time.sleep(0.6)  # let late losers land
    check('clean_diag stays winner after late failures',
          _job.meta.get('clean_diag') == {'winner': True})
finally:
    app._AG = _real_AG
    app._detr_person_count = _real_detr

print('FAILURES:', fails if fails else 'none')
sys.exit(1 if fails else 0)
