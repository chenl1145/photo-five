"""Proxy-interface hardening .18 (Pickle seq1774): CSRF guard on
local POSTs, atomic UTF-8 .env write, connect-test timeout
entries + AGNES_RELAY_BASE honoured, proxy format validation.
Offline; real HTTP against Handler on an ephemeral port."""
import http.client, json, os, sys, tempfile, threading, time
sys.path.insert(0, '.')
os.environ['PHOTO_FIVE_PROXY'] = 'none'
import app
import providers
from http.server import ThreadingHTTPServer

fails = []
def check(name, cond):
    print(('PASS' if cond else 'FAIL'), name)
    if not cond: fails.append(name)

# --- unit: _valid_proxy ---
for good in ('', 'none', 'http://127.0.0.1:7890',
             'socks5://user:pass@127.0.0.1:1080',
             'socks5h://[::1]:1080', 'https://proxy.example:1',
             'http://127.0.0.1:65535'):
    check(f'valid proxy {good!r}', app._valid_proxy(good))
for bad in ('http://127.0.0.1:0', 'http://127.0.0.1:65536',
            'http://127.0.0.1', 'ftp://127.0.0.1:21',
            'http://127.0.0.1:7890/path',
            'http://127.0.0.1:7890\nEVIL=1',
            'http://127.0.0.1:7890?x=1', '127.0.0.1:7890'):
    check(f'invalid proxy {bad!r}', not app._valid_proxy(bad))

# --- unit: agnes_bases honours relay config ---
check('relay none -> 2 bases',
      len(providers.agnes_bases({'AGNES_RELAY_BASE': 'none'})) == 2)
check('custom relay -> 3rd base',
      providers.agnes_bases(
          {'AGNES_RELAY_BASE': 'https://relay.example/v1/'})[-1]
      == 'https://relay.example/v1')
check('default relay present',
      'workers.dev' in providers.agnes_bases({})[-1])

# --- integration ---
tmp = tempfile.mkdtemp()
envp = os.path.join(tmp, '.env')
with open(envp, 'w', encoding='utf-8') as fh:
    fh.write('# 中文注释\nAGNES_API_KEY=keepme')  # no trailing \n
old_root = app.ROOT
app.ROOT = tmp
srv = ThreadingHTTPServer(('127.0.0.1', 0), app.Handler)
port = srv.server_address[1]
threading.Thread(target=srv.serve_forever, daemon=True).start()
ORIGIN = f'http://127.0.0.1:{port}'

def req(method, path, body=None, headers=None):
    c = http.client.HTTPConnection('127.0.0.1', port, timeout=15)
    c.request(method, path, body=body, headers=headers or {})
    r = c.getresponse(); data = r.read(); c.close()
    return r.status, data

def env_text():
    with open(envp, encoding='utf-8') as fh:
        return fh.read()

try:
    # cross-site text/plain POST (the Pickle attack): 403, no write
    st, _ = req('POST', '/api/proxy',
                body='{"proxy":"http://evil.example:8080"}',
                headers={'Content-Type': 'text/plain',
                         'Origin': 'https://evil.example'})
    check('cross-site proxy POST 403', st == 403)
    check('.env untouched by cross-site POST',
          'evil' not in env_text() and 'keepme' in env_text())
    # same-origin but wrong Content-Type: 415
    st, _ = req('POST', '/api/proxy',
                body='{"proxy":"http://127.0.0.1:7890"}',
                headers={'Content-Type': 'text/plain',
                         'Origin': ORIGIN})
    check('text/plain proxy POST 415', st == 415)
    # Sec-Fetch-Site cross-site even without Origin: 403
    st, _ = req('POST', '/api/proxy',
                body='{"proxy":"http://127.0.0.1:7890"}',
                headers={'Content-Type': 'application/json',
                         'Sec-Fetch-Site': 'cross-site'})
    check('sec-fetch cross-site 403', st == 403)
    # DNS-rebinding Host: 403 on GET / too
    st, _ = req('GET', '/', headers={'Host': 'evil.example'})
    check('rebinding Host 403', st == 403)
    # valid same-origin JSON save
    st, data = req('POST', '/api/proxy',
                   body=json.dumps({'proxy': 'http://127.0.0.1:7890'}),
                   headers={'Content-Type': 'application/json',
                            'Origin': ORIGIN})
    check('valid proxy save 200', st == 200)
    txt = env_text()
    check('.env utf-8 comment + key preserved, no glued line',
          '# 中文注释\nAGNES_API_KEY=keepme\n'
          'PHOTO_FIVE_PROXY=http://127.0.0.1:7890\n' in txt)
    check('no tmp left after atomic write',
          not os.path.exists(envp + '.tmp'))
    # invalid port / injection rejected, old value kept
    for bad in ('http://127.0.0.1:99999',
                'http://127.0.0.1:7890\nEVIL=1'):
        st, _ = req('POST', '/api/proxy',
                    body=json.dumps({'proxy': bad}),
                    headers={'Content-Type': 'application/json',
                             'Origin': ORIGIN})
        check(f'bad proxy {bad[:24]!r} 400', st == 400)
    check('old proxy kept after rejects',
          'PHOTO_FIVE_PROXY=http://127.0.0.1:7890' in env_text()
          and 'EVIL' not in env_text())
    # auth + IPv6 accepted
    st, _ = req('POST', '/api/proxy',
                body=json.dumps(
                    {'proxy': 'socks5://u:p@[::1]:1080'}),
                headers={'Content-Type': 'application/json',
                         'Origin': ORIGIN})
    check('auth+ipv6 proxy save 200', st == 200)
    # connect-test: relay=none -> only .com/.cn, slow probe
    # reported as timeout entry, not dropped
    real_tls = providers._tls_connect
    providers._tls_connect = lambda *a, **k: time.sleep(7)
    os.environ['AGNES_RELAY_BASE'] = 'none'
    try:
        st, data = req('GET', '/api/connect-test',
                       headers={'Origin': ORIGIN})
        res = json.loads(data)['results']
        check('connect-test relay=none -> 2 entries',
              st == 200 and len(res) == 2)
        check('connect-test timeout entries filled',
              all((not r['ok']) and r['error'] == 'timeout'
                  for r in res))
    finally:
        providers._tls_connect = real_tls
        os.environ.pop('AGNES_RELAY_BASE', None)
finally:
    srv.shutdown()
    app.ROOT = old_root
    os.environ['PHOTO_FIVE_PROXY'] = 'none'

print('FAILURES:', fails if fails else 'none')
sys.exit(1 if fails else 0)
