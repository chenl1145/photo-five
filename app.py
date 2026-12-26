#!/usr/bin/env python3
"""photo-five local web service. Stdlib only (no Flask needed).

Start:  .venv/bin/python app.py   # http://127.0.0.1:8765 (venv has cv2; system python3 does NOT -- seq1457 P0. Plain `python3 app.py` auto-re-execs into .venv when cv2 is missing there.)
Env:    PHOTO_FIVE_PROVIDER=agnes|cloudflare|modelscope|mock (default Agnes; ModelScope last-resort fallback only, never default -- owner 2026-12-25 too slow; free only)
        Auto gates are ALWAYS ON (owner seq1508): they only flag
        needs_review, never block zip download; there is no switch.
        MODELSCOPE_API_KEY=...    (optional on Muse: connector surrogate)
        PHOTO_FIVE_PORT=8765
"""
import copy
import json
import os
import re
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from pipeline import Job

ROOT = os.path.dirname(os.path.abspath(__file__))
JOBS_DIR = os.path.join(ROOT, "jobs")
JOBS = {}

PAGE = """<!doctype html><html lang=zh><meta charset=utf-8>
<title>photo-five · 底图生成五张</title>
<style>body{font-family:system-ui;margin:24px;background:#111;color:#eee}
#drop{border:2px dashed #666;border-radius:12px;padding:36px;text-align:center;cursor:pointer}
#drop.over{border-color:#4da3ff;background:#1a2433}
body.over{outline:3px dashed #4da3ff;outline-offset:-10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;margin-top:18px}
.card{background:#1c1c1c;border-radius:10px;padding:10px;min-height:180px}
.card img{width:100%;border-radius:6px}
.st{color:#9ab;font-size:13px}button{margin-top:8px;padding:6px 14px;border-radius:6px;border:0;cursor:pointer}
.card img{cursor:zoom-in}#lb{display:none;position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:9;text-align:center}#lb img{max-width:96vw;max-height:90vh;margin-top:3vh}#lb .cap{color:#ddd;margin-top:8px}#modeTip{color:#fc9}
</style>
<h2>photo-five · 上传底图，生成五张 <span class=st>版本 __VERSION__</span> <span class=st id=upd></span> <button id=updCheck>立即检测更新</button></h2>
<p class=st>生成图，非实拍。任意类型底图通用。默认锁构图：底图物件大致不重构图，天空天气/光线五张各异并整图联动重打光，人物东亚长相默认、可模糊、可一群人、无清晰正脸，融合自然不贴片；手机随手一拍的效果为准。</p>
<p>模式：
<label><input type=radio name=mode value=locked checked> 锁构图（默认，天空天气可变）</label>
<label><input type=radio name=mode value=multi> 多机位（换左右/远近/天气，底图只作地点参考）</label></p>
<p>档位：
<label><input type=radio name=tier value=quality checked> 稳质档（默认，Agnes 三 key 齐发优先，Cloudflare 只兜底）</label>
<label><input type=radio name=tier value=fast> 最快档（Cloudflare 先发竞速，快但画质弱）</label></p>
<p class=st>自动闸常开（缩略图/正脸/饱和暗部等）：只提醒标 needs_review，不拦打包下载；觉得误报点「接受此图」或单张重抽。</p>
<p id=modeTip></p><p id=cleanWarn style="color:#fc9"></p>
<div id=drop>拖底图到页面任意位置，松手立刻生成五张；或点击选择底图<input type=file id=file accept="image/*" hidden></div>
<p><button id=zip disabled>打包下载五张 (zip)</button> <button id=copyDiag>一键复制诊断</button> <span class=st id=info></span></p>
<p class=st id=proxyInfo></p>
<p class=st>Agnes 连不上时：先点「测连通」看三条路（直连.com/.cn/中转）哪条通；中转是主人自用 Cloudflare Worker（默认进竞速，胜出时 Agnes key 与底图经该 Worker 转发，含此默认值的 exe 不要外传；AGNES_RELAY_BASE=none 可关）。有本地节点填这里（例 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080，留空=系统代理，none=直连）：
<input id=proxyInput size=34 placeholder="代理地址"> <button id=proxySave>保存代理</button> <button id=connTest>测连通</button> <span id=connResult></span></p>
<div class=grid id=grid></div><div id=lb onclick="if(event.target===this)closeLb()"><img id=lbImg><div class=cap id=lbCap></div></div>
<script>
let jobId=null,timer=null,lastFile=null,jobMode=null,baseInfo='',lastJob=null,lbIdx=0,uploadSeq=0,dragDepth=0,internalDrag=false;const esc=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const drop=document.getElementById('drop'),file=document.getElementById('file'),info=document.getElementById('info');
drop.onclick=()=>{file.value='';file.click();};
// Whole page is the drop target (owner seq1560/1561): after the first
// five render, the grid fills the page and dropping outside the small
// dashed box used to do nothing. Any drop anywhere starts a new round.
function setOver(on){drop.classList.toggle('over',on);document.body.classList.toggle('over',on);}
window.addEventListener('dragenter',e=>{e.preventDefault();dragDepth++;setOver(true);});
window.addEventListener('dragover',e=>{e.preventDefault();if(e.dataTransfer)e.dataTransfer.dropEffect='copy';setOver(true);});
window.addEventListener('dragleave',e=>{e.preventDefault();if(--dragDepth<=0){dragDepth=0;setOver(false);}});
document.addEventListener('dragstart',()=>{internalDrag=true;});
document.addEventListener('dragend',()=>{internalDrag=false;dragDepth=0;setOver(false);});
window.addEventListener('drop',e=>{e.preventDefault();dragDepth=0;setOver(false);if(internalDrag){internalDrag=false;return;}
 const fs=e.dataTransfer?[...e.dataTransfer.files]:[];
 if(!fs.length&&e.dataTransfer)for(const it of e.dataTransfer.items||[]){const g=it.kind==='file'?it.getAsFile():null;if(g)fs.push(g);}
 const f=fs.find(x=>!x.type||x.type.startsWith('image/'))||fs[0];
 if(f)upload(f);else info.textContent='没识别到图片文件，再拖一次底图进来';});
file.onchange=()=>{const f=file.files[0];file.value='';upload(f);};
document.addEventListener('paste',e=>{const f=[...(e.clipboardData?e.clipboardData.files:[])].find(x=>x.type.startsWith('image/'));if(f)upload(f);});
async function chkUpd(){try{const r=await fetch('/api/update');const d=await r.json();document.getElementById('upd').textContent=d.msg||'';
 if(d.proxy)document.getElementById('proxyInfo').textContent='网络代理: '+d.proxy+'（PHOTO_FIVE_PROXY 可覆盖，none=直连）';
 if(d.state==='done'&&!window._updAlerted){window._updAlerted=d.msg;alert(d.msg);}}catch(e){}}
chkUpd();setInterval(chkUpd,5000);
document.getElementById('updCheck').onclick=async()=>{document.getElementById('upd').textContent='更新检查中…';await fetch('/api/update-check',{method:'POST'});chkUpd();};
async function upload(f){if(!f)return;lastFile=f;const seq=++uploadSeq;
 // Immediate visible reaction + drop the old round at once, so a
 // second base image never looks ignored and stale polls cannot
 // repaint the previous five over the new round.
 clearInterval(timer);jobId=null;lastJob=null;document.getElementById('zip').disabled=true;
 document.getElementById('cleanWarn').textContent='';document.getElementById('modeTip').textContent='';
 info.textContent='已识别新底图「'+(f.name||'粘贴的图片')+'」，正在生成五张…';
 document.getElementById('grid').innerHTML=[1,2,3,4,5].map(n=>'<div class=card><div class=st>#'+n+' · 生成中…</div></div>').join('');
 window.scrollTo({top:0,behavior:'smooth'});
 try{
  const mode=document.querySelector('input[name=mode]:checked').value;
  const tier=document.querySelector('input[name=tier]:checked').value;
  const r=await fetch('/api/jobs?mode='+mode+'&tier='+tier,{method:'POST',body:await f.arrayBuffer(),
    headers:{'Content-Type':f.type||'application/octet-stream'}});
  const j=await r.json();
  if(seq!==uploadSeq)return;
  if(!r.ok||!j.job_id)throw new Error(j.error||('HTTP '+r.status));
  jobId=j.job_id; jobMode=mode; baseInfo='通道: '+j.provider_label+' · 档位:'+(tier==='fast'?'最快档(CF优先)':'稳质档(Agnes优先)')+' · 模式:'+(mode==='locked'?'锁构图':'多机位')+' · 底图:'+(f.name||'粘贴的图片'); info.textContent=baseInfo+' · 生成中…';
  render(j); timer=setInterval(poll,2000);poll();
 }catch(err){if(seq===uploadSeq)info.textContent='这张底图没启动成功：'+err.message+'，再拖一次即可';}}
async function poll(){const id=jobId;if(!id)return;const r=await fetch('/api/jobs/'+id);const j=await r.json();if(id!==jobId)return;render(j);
 if(j.gates_status==='complete'&&j.slots.every(s=>['done','failed','needs_review'].includes(s.status))){clearInterval(timer);
  document.getElementById('info').textContent=baseInfo+' · 首张 '+(j.first_image_ms||'-')+'ms · 五张 '+(j.total_5_ms||'-')+'ms';}}
function render(j){lastJob=j;document.getElementById('zip').disabled=!j.slots.some(s=>['done','needs_review'].includes(s.status));document.getElementById('cleanWarn').textContent=j.clean_base_needs_review?('底图原人未清净/未验（'+(j.clean_base||'')+'）：五张全部标 needs_review，人工看过再接受；打包不拦。'):'';const g=document.getElementById('grid');g.innerHTML='';
 j.slots.forEach(s=>{const c=document.createElement('div');c.className='card';
  c.innerHTML='<div class=st>#'+s.slot_id+' '+s.depth_layer+' · '+s.subject_type+'/'+s.pose_or_state+' · '+s.status+
   (s.status==='running'&&s.started_at_ms?' · <span class=live data-t='+s.started_at_ms+'>'+((Date.now()-s.started_at_ms)/1000).toFixed(1)+'s</span> · '+esc(s.stage||'生成中'):(s.elapsed_ms?' · '+(s.elapsed_ms/1000).toFixed(1)+'s':''))+(s.variant_label?' · 变体:'+esc(s.variant_label):'')+
   (s.face_gate?' · 正脸闸:'+s.face_gate:'')+
   (s.outside_max_diff!==undefined?' · mask外diff:'+s.outside_max_diff:'')+'</div>'+
   (['done','needs_review'].includes(s.status)?'<img title="点击放大" onclick="openLb('+s.slot_id+')" src="/api/jobs/'+jobId+'/slots/'+s.slot_id+'.jpg?t='+Date.now()+'">':'')+
   (s.gate_fails&&s.gate_fails.length?'<div class=st>闸:'+esc(s.gate_fails.join(','))+'</div>':'')+
  (s.manual_checklist?'<div class=st>人工核对(' + esc(s.manual_checklist_status||'pending') + '):'+esc(s.manual_checklist.join('/'))+'</div>':'')+
   (s.diag?'<div class=st>诊断: '+esc(s.diag.provider||'')+' '+(esc(s.diag.endpoint||''))+' connect='+(s.diag.connect_ms??'-')+'ms gen='+(s.diag.gen_ms??'-')+'ms out='+esc(JSON.stringify(s.diag.out||''))+' proxy='+esc(s.diag.proxy||'')+'</div>':'')+
   (s.thumbnail_flag?'<div class=st>'+esc(s.thumbnail_flag)+'</div>':'')+
   (s.fail_reason?'<div class=st>'+esc(s.fail_reason)+'</div>':'')+
   '<br><button onclick="redraw('+s.slot_id+')">单张重抽</button>'+
   (s.status==='needs_review'?' <button onclick="acceptSlot('+s.slot_id+')">接受此图</button>':'');
  g.appendChild(c);});}
document.querySelectorAll('input[name=mode]').forEach(r=>r.onchange=()=>{const m=document.querySelector('input[name=mode]:checked').value;const t=document.getElementById('modeTip');if(jobId&&lastFile&&m!==jobMode){t.innerHTML='已切换到'+(m==='locked'?'锁构图':'多机位')+'，当前五张仍是旧模式结果。<button onclick="upload(lastFile)">按新模式重跑整组</button>';}else t.textContent='';});
function lbSlots(){return lastJob?lastJob.slots.filter(s=>['done','needs_review'].includes(s.status)).map(s=>s.slot_id):[]}
function openLb(n){const a=lbSlots();lbIdx=Math.max(0,a.indexOf(n));showLb();}
function showLb(){const a=lbSlots();if(!a.length)return;const n=a[lbIdx];document.getElementById('lbImg').src='/api/jobs/'+jobId+'/slots/'+n+'.jpg?t='+Date.now();document.getElementById('lbCap').textContent='#'+n+' / '+a.length+' · ←/→切换 · Esc关闭';document.getElementById('lb').style.display='block';}
function closeLb(){document.getElementById('lb').style.display='none';}
document.addEventListener('keydown',e=>{if(document.getElementById('lb').style.display!=='block')return;const a=lbSlots();if(e.key==='Escape')closeLb();else if(e.key==='ArrowRight'){lbIdx=(lbIdx+1)%a.length;showLb();}else if(e.key==='ArrowLeft'){lbIdx=(lbIdx-1+a.length)%a.length;showLb();}});
setInterval(()=>document.querySelectorAll('.live').forEach(el=>el.textContent=((Date.now()-+el.dataset.t)/1000).toFixed(1)+'s'),500);
async function redraw(n){await fetch('/api/jobs/'+jobId+'/slots/'+n+'/redraw',{method:'POST'});
 clearInterval(timer);timer=setInterval(poll,2000);poll();}
async function acceptSlot(n){await fetch('/api/jobs/'+jobId+'/slots/'+n+'/accept',{method:'POST'});poll();}
document.getElementById('zip').onclick=()=>location='/api/jobs/'+jobId+'/download.zip';
document.getElementById('copyDiag').onclick=async()=>{const j=lastJob;let t='photo-five 诊断\n版本: '+document.querySelector('h2 .st').textContent+'\n代理: '+document.getElementById('proxyInfo').textContent+'\n更新: '+document.getElementById('upd').textContent+'\n';
 if(j){t+='job='+j.job_id+' mode='+j.mode+' base='+JSON.stringify(j.base_size||'')+' clean='+(j.clean_base||'')+'\n';
  j.slots.forEach(s=>{t+='#'+s.slot_id+' '+s.status+' provider='+(s.provider||'-')+' elapsed_ms='+(s.elapsed_ms??'-')+' diag='+JSON.stringify(s.diag||null)+' attempts='+JSON.stringify(s.attempts||[])+' fail='+(s.fail_reason||'')+'\n';});}
 try{await navigator.clipboard.writeText(t);info.textContent='诊断已复制，粘贴发回来即可';}
 catch(e){const ta=document.createElement('textarea');ta.value=t;document.body.appendChild(ta);ta.select();document.execCommand('copy');ta.remove();info.textContent='诊断已复制（兼容模式）';}};
document.getElementById('proxySave').onclick=async()=>{const v=document.getElementById('proxyInput').value.trim();const r=await fetch('/api/proxy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({proxy:v})});const d=await r.json();document.getElementById('connResult').textContent=d.msg||d.error||'';chkUpd();};
document.getElementById('connTest').onclick=async()=>{const el=document.getElementById('connResult');el.textContent='测连通中…';try{const r=await fetch('/api/connect-test');const d=await r.json();el.textContent=d.results.map(x=>x.host+': '+(x.ok?('通 '+x.ms+'ms'):('不通'))).join(' · ');}catch(e){el.textContent='测连通失败: '+e.message;}};
</script></html>"""



# --- v3/v4 fusion job (owner seq1128/1134/1136, relaxed seq1207/1211) --
# Generic for any base-image type. Default mode=locked: overall
# composition and the scene's own objects stay roughly in place, not
# visibly recomposed; sky/weather/light MAY change across the five
# with whole-scene relight, never pasted (indoor scenes vary interior
# light, no invented sky). Whole-frame edit via free Agnes (default;
# ModelScope too slow, last-resort fallback only, owner 2026-12-25);
# Cloudflare klein whole-frame garbles text (probe 2026-12-25) so CF
# is only a degraded fallback. People seq1106: East Asian appearance
# + everyday Chinese casual clothing, blur allowed, group allowed,
# no clear front faces. Acceptance seq1207: whole-image phone
# snapshot; only obvious recomposition or pasted-on people fail --
# magnified seams/brightness/ratios are not gates, locked-band diff
# in meta is an internal record only. mode=multi: base is location
# reference only (shots_v4).
import io as _io
import zipfile as _zipfile
from concurrent.futures import ThreadPoolExecutor as _TPE
from PIL import Image as _Image
from providers import (ModelScopeProvider as _MS,
                       CloudflareProvider as _CF,
                       AgnesProvider as _AG,
                       MockProvider as _MOCK,
                       ProviderError as _ProviderError,
                       proxy_display as _proxy_display,
                       resolve_proxy as _resolve_proxy)
import fusion_v3 as _v3
from error_rules import (MANUAL_CHECKLIST as _MANUAL,
                         THUMB_MIN_PAIR_DIFF,
                         gate_group as _gate_group,
                         gate_slot as _gate_slot,
                         detect_face_boxes as _detect_faces)
from hedge import HedgeBudget, run_hedged
import shots_v4 as _v4
import scene_check as _scene



# --- automated gates (owner seq1303/1305: absorb errors into the
# software once; do not hand-fix outputs one by one) ---
FOUR_HARD_CHECKLIST = [
    "light-colour linkage: whole frame relit, added layer same light",
    "contact/occlusion: full base on flat support, contact shadow, "
    "no pipe/rim/ledge straddle, no hand-object glue",
    "semantic fit: person/item belongs to this scene, matte "
    "desaturated prop, sign large characters legible",
    "thumbnail separation: five distinguishable small, positions "
    "mutually exclusive",
]
# THUMB_MIN_PAIR_DIFF imported from error_rules (single source,
# calibrated 12.0; Pickle seq1334).


def thumbnail_pair_diffs_images(images):
    """Pairwise 32x32 mean-abs-diff between in-memory images.

    Gate code uses this on a stable snapshot (Cue seq1370): it
    never reopens slot files, so a concurrent redraw quarantining
    another slot cannot raise mid-gate or swap the image judged."""
    import itertools
    thumbs = []
    for im in images:
        thumbs.append(list(im.convert("RGB").resize((32, 32)).getdata()))
    out = []
    for a, b in itertools.combinations(range(len(images)), 2):
        diff = sum(abs(x - y) for pa, pb in zip(thumbs[a], thumbs[b])
                   for x, y in zip(pa, pb)) / (32 * 32 * 3)
        out.append({"pair": [a + 1, b + 1], "diff": round(diff, 1)})
    return out


def thumbnail_pair_diffs(paths):
    """Path wrapper kept for callers/tests; loads each file once."""
    images = []
    for path in paths:
        with _Image.open(path) as im:
            images.append(im.convert("RGB"))
    return thumbnail_pair_diffs_images(images)


def _face_gate(img):
    """Frontal-face gate (moved module-level .15 so each slot
    thread runs it in parallel instead of _apply_gates serially
    over five). Frontal only: side/back/bowed allowed.
    minNeighbors=10 calibrated 2026-12-25 (6 false-fired on
    stone/sign, 10 -> 0); strong = survives 20 (Cue seq1404)."""
    try:
        import cv2
        import numpy as _np
    except Exception as e:  # noqa: BLE001
        return "skipped", f"opencv unavailable: {e}"
    try:
        cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades
            + "haarcascade_frontalface_default.xml")
        if cascade.empty():
            return "skipped", "haar cascade failed to load"
        # .15: detect at <=1280px (boxes only evidence here)
        if max(img.size) > 1280:
            _sc = 1280 / max(img.size)
            img = img.resize((max(16, round(img.size[0] * _sc)),
                              max(16, round(img.size[1] * _sc))),
                             _Image.LANCZOS)
        grey = cv2.cvtColor(_np.asarray(img), cv2.COLOR_RGB2GRAY)
        ms = max(36, int(img.size[1] * 0.04))
        faces = cascade.detectMultiScale(grey, 1.1, 10, minSize=(ms, ms))
        if len(faces):
            strong = cascade.detectMultiScale(
                grey, 1.1, 20, minSize=(ms, ms))
            if len(strong):
                return "fail", ("STRONG frontal face(s): "
                                f"{strong.tolist()}")
            return "fail", f"frontal face(s): {faces.tolist()}"
        return "pass", "no frontal face"
    except Exception as e:  # noqa: BLE001
        return "skipped", f"face detector error: {e}"


def _cv2_available():
    try:
        import cv2  # noqa: F401
        return True
    except Exception:  # noqa: BLE001
        return False


def _is_429(exc):
    # Structured status first; string fallback only with HTTP/status
    # context (Pickle seq1462, same tightening as hedge.py seq1434):
    # bare "429" would misfire on e.g. "timeout after 429 ms".
    for attr in ("status", "status_code", "code"):
        v = getattr(exc, attr, None)
        if isinstance(v, int) and v == 429:
            return True
    return bool(re.search(
        r"(?i)(?:^\s*429\b|\b(?:http(?:/\d(?:\.\d)?)?|"
        r"status(?:\s*code)?)\b[=:\s]*429\b)", str(exc)))


# Injectable for tests; production short backoff before one Agnes
# retry (Pickle seq1453: 429 -> brief backoff retry, only then
# degrade to Cloudflare low-res fallback).
AGNES_429_BACKOFF_S = float(os.environ.get(
    "PHOTO_FIVE_429_BACKOFF_S", "2"))
# Race stages (seconds from slot start). .16 owner decision
# 2026-12-26: default 稳质档 = Agnes first (3 keys fired at t0
# per slot, first success wins), Cloudflare only a delayed
# hedge -- CF quality-for-speed is NOT the default. 最快档
# keeps the .15 CF-first race as an explicit opt-in.
RACE_AGNES_KEYS = 3          # quality tier: keys fired at t0
RACE_CF_HEDGE_AFTER_S = 20.0  # quality tier: CF hedge delay
RACE_AGNES_AFTER_S = 6.0     # fast tier: CF first (.15)
RACE_AGNES_DUP_AFTER_S = 16.0
RACE_MAX_WAIT_S = 56.0
CLEAN_HEDGE_AFTER_S = 10.0   # fast tier clean hedge


def _race_agnes_n():
    """Keys to fire at t0, capped by keys actually configured
    (Pickle seq1776 #1): with 1 key configured, firing 3x at
    the same key only burns quota and invites 429."""
    try:
        keys = getattr(_AG(), "keys", None)
        if keys is None:
            return RACE_AGNES_KEYS
        return min(RACE_AGNES_KEYS, max(1, len(keys)))
    except Exception:
        return 1


# --- original-people trigger (Pickle seq1519 / Cue seq1520) ---
# Frontal-face detection alone misses back/side-view, small and
# occluded people (the Shuanglongxiang base is exactly back-view).
# Trigger = frontal face OR human-segmentation area fraction above
# threshold. Seg unavailable / clean failure must surface as
# needs_review in meta, never a silent prompt-only pass.
HUMAN_SEG_THRESHOLD = 0.005  # 0.5% of frame
# Below-threshold seg is NOT proof of no people (Cue seq1528):
# a distant/occluded person can cover <0.5%. DETR person count
# arbitrates every low-seg base too; DETR unavailable with seg
# above this floor -> needs_review, never a silent pass.
SMALL_SEG_UNVERIFIED_FLOOR = 0.001  # 0.1% of frame
_HUMAN_SEG = {"session": None, "failed": False,
              "fail_count": 0, "next_retry": 0.0}
HUMAN_SEG_FN = None  # injectable for tests: fn(img)->fraction|None
HUMAN_SEG_BACKEND_FN = None  # test seam: fn(img)->fraction, may raise
DETR_FN = None  # injectable: fn(img)->person count|None (None=unavail)


def _detr_person_count(img):
    """Cloudflare DETR person count (free tier), None unavailable.
    Measured 2026-12-25 on 8 scene bases: crowd 45, 7 empty
    scenes 0 -- while rembg seg false-positived 0.56-8.7% on
    empty landmark/night/vertical/closeup/indoor, which alone
    would waste a clean call and risk deleting the subject."""
    if DETR_FN is not None:
        return DETR_FN(img)
    try:
        cf = _CF()
        if not cf.available():
            return None
        return len(cf.detect_persons(img))
    except Exception:  # noqa: BLE001
        return None


def _human_seg_fraction(img):
    """Fraction of frame covered by people (rembg u2net_human_seg,
    local/free, already used by pipeline._rembg_alpha). None when
    the segmenter is unavailable -- caller must not read that as
    "no people"."""
    if HUMAN_SEG_FN is not None:
        return HUMAN_SEG_FN(img)
    if _HUMAN_SEG["failed"]:
        return None
    if time.time() < _HUMAN_SEG["next_retry"]:
        return None  # bounded backoff after a transient failure
    try:
        if HUMAN_SEG_BACKEND_FN is not None:
            frac = HUMAN_SEG_BACKEND_FN(img)
        else:
            if _HUMAN_SEG["session"] is None:
                from rembg import new_session
                _HUMAN_SEG["session"] = new_session(
                    "u2net_human_seg")
            from rembg import remove
            small = img.convert("RGB")
            if max(small.size) > 1024:
                small.thumbnail((1024, 1024), _Image.LANCZOS)
            out = remove(small, session=_HUMAN_SEG["session"])
            import numpy as _np
            alpha = _np.asarray(out)[:, :, 3]
            frac = float((alpha > 128).mean())
    except ImportError as e:
        # Only a missing dependency is cached as unavailable
        # (Pickle seq1530 / Cue seq1531).
        _HUMAN_SEG["failed"] = True
        print(f"photo-five: human seg dependency missing: {e!r}",
              file=sys.stderr)
        return None
    except Exception as e:  # noqa: BLE001
        # Single init/inference failure: this call returns None
        # (caller flags needs_review), later jobs retry after
        # bounded backoff -- never a permanent fuse.
        _HUMAN_SEG["session"] = None
        _HUMAN_SEG["fail_count"] += 1
        _backoff = min(60.0, 5.0 * 2 ** (_HUMAN_SEG["fail_count"] - 1))
        _HUMAN_SEG["next_retry"] = time.time() + _backoff
        print(f"photo-five: human seg call failed ({e!r}); "
              f"retry after {_backoff:.0f}s", file=sys.stderr)
        return None
    _HUMAN_SEG["fail_count"] = 0
    _HUMAN_SEG["next_retry"] = 0.0
    return frac


REDRAW_VARIANTS = [
    ("原版", ""),
    ("换位置姿态", " REDRAW VARIANT: clearly change the added subject's position and pose/state versus a typical first attempt, different clothing/object colour, keep the same weather and all locked-scene rules."),
    ("换远近", " REDRAW VARIANT: place the added subject noticeably nearer or farther (mid/far ground, never extreme foreground), different pose and colour, keep the same weather and all locked-scene rules."),
    ("换细节", " REDRAW VARIANT: different subject count or object choice that still fits the scene, different pose/position/colour, keep the same weather and all locked-scene rules."),
]


class _AttemptSlots:
    """Thread-safe attempt counter (Cue seq1728): hedge duplicates
    run _clean_call concurrently; increment-then-read as two steps
    could hand both calls the same slot (same key). Take the
    attempt number in one locked step so slots never repeat."""

    def __init__(self):
        self._lock = threading.Lock()
        self._next = 0

    def take(self):
        with self._lock:
            slot = self._next
            self._next += 1
            return slot


def _race_first(fns, max_wait=45.0):
    """Fire all fns at t0 concurrently, first success wins
    (.16 clean 3-key race). Losers are daemon threads, abandoned
    (their quota is spent -- explicit trade, free tier).
    All fail -> prefer a 429 error, else first error."""
    results, errors = [], []
    cond = threading.Condition()
    alive = [len(fns)]
    def _w(fn):
        try:
            r = fn()
            with cond:
                if not results:
                    results.append(r)
        except Exception as e:  # noqa: BLE001
            with cond:
                errors.append(e)
        finally:
            with cond:
                alive[0] -= 1
                cond.notify_all()
    for fn in fns:
        threading.Thread(target=_w, args=(fn,), daemon=True).start()
    deadline = time.monotonic() + max_wait
    with cond:
        while not results and alive[0] > 0:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            cond.wait(left)
        if results:
            return results[0]
        if errors and alive[0] == 0:
            for e in errors:
                if _is_429(e):
                    raise e
            raise errors[0]
    raise TimeoutError(f"race exceeded {max_wait}s")


class FusionJob:
    def __init__(self, job_id, workdir, mode="locked", gates_enabled=True,
                 speed_tier="quality"):
        # Owner seq1508: gates always on, no switch (page/env/
        # param all ignored); they only flag needs_review and
        # never block zip download (Pickle seq1509).
        self.gates_enabled = True
        self.id = job_id
        self.dir = workdir
        self.mode = mode if mode in ("locked", "multi") else "locked"
        # .16: 稳质档 quality (Agnes 3-key race, CF hedge only)
        # is the default; 最快档 fast (CF-first) is opt-in.
        self.speed_tier = speed_tier if speed_tier in (
            "quality", "fast") else "quality"
        os.makedirs(workdir, exist_ok=True)
        self.lock = threading.Lock()
        # Per-slot single-flight (Cue seq1367): a second redraw of a
        # running slot is rejected, never queued onto shared state /
        # tmp file. Plain Lock (not RLock): start_redraw() claims in
        # the handler thread and the worker thread releases it.
        # Claim holders call _run_slot_locked() directly; everyone
        # else goes through _run_slot()'s fail-fast acquire.
        self._slot_locks = [threading.Lock() for _ in range(5)]
        # _apply_gates touches all five slots: serialize it so two
        # different-slot redraws cannot interleave gate verdicts.
        self._gates_lock = threading.RLock()
        # Serializes meta.json snapshot+write+replace as one unit
        # (Cue seq1463): without it a slow older snapshot could
        # os.replace over a newer one.
        self._persist_lock = threading.Lock()
        # Commit atomicity (Cue seq1380): a redraw's start transition
        # (clear verdicts, status=running, quarantine file, drop the
        # group verdict) and a gate round's verdict commit (snapshot
        # revalidation + writing face/thumbnail/group verdicts) hold
        # this lock, so they cannot interleave. Without it, a redraw
        # starting between _snapshot_fresh() and the verdict writes
        # still got the old five's verdict written over it. Held only
        # for short state transitions, never across provider calls or
        # gate computation.
        self._commit_lock = threading.Lock()
        # Test seam (seq1380 regression): called inside _commit_lock
        # after the snapshot revalidates, before verdicts are written.
        # Production leaves it None; a test hook must not synchronously
        # start a redraw (it would block on _commit_lock) -- spawn a
        # thread instead.
        self._gate_commit_hook = None
        self.cancel_event = threading.Event()
        self.t0 = None
        shots = _v3.SHOTS if self.mode == "locked" else _v4.SHOTS
        # PHOTO_FIVE_PROVIDER really selects the primary engine
        # (Pickle seq1334: it was documented but hardcoded Agnes).
        # Default Agnes; ModelScope only when explicitly chosen or
        # as last-resort fallback, never default (owner 2026-12-25).
        _labels = {
            "agnes": "Agnes agnes-image-2.1-flash（稳质档默认：三key齐发竞速，Cloudflare延迟兜底；最快档CF先发）",
            "cloudflare": "Cloudflare FLUX.2 klein（PHOTO_FIVE_PROVIDER 指定；Agnes/魔搭兜底）",
            "modelscope": "ModelScope（PHOTO_FIVE_PROVIDER 指定，慢速精出；不作默认）",
            "mock": "Mock 合成（离线自测，非 AI 生成）",
        }
        _want = os.environ.get("PHOTO_FIVE_PROVIDER", "agnes").strip().lower()
        self.provider_name = _want if _want in _labels else "agnes"
        self._provider_label_base = _labels[self.provider_name]
        self.meta = {"job_id": job_id, "mode": self.mode,
                     "provider": self.provider_name,
                     "provider_label": _labels[self.provider_name],
                     "fallback_providers": [],
                     "pipeline": "fusion-" + self.mode,
                     "speed_tier": self.speed_tier,
                     "gates_enabled": self.gates_enabled,
                     # seq1452/1457 P0: slot status alone is NOT
                     # "gates done" -- a poller snapshot taken
                     # while face/thumbnail gates still ran read
                     # 5x done + thumbnail incomplete and was
                     # misreported as gate_fails empty. Readers
                     # must wait for gates_status == complete.
                     "gates_status": "pending",
                     "proxy": _proxy_display(_resolve_proxy()),
                     "cv2_available": _cv2_available(),
                     "created": time.time(), "notes": [],
                     "slots": [{"slot_id": i + 1, "depth_layer": self.mode,
                                "subject_type": name, "pose_or_state": "",
                                "status": "pending", "stage": "待生成",
                                "variant_idx": 0, "variant_label": "原版",
                                "redraw_count": 0,
                                "checklist": FOUR_HARD_CHECKLIST}
                               for i, (name, _) in enumerate(shots)]}
        if _want not in _labels:
            self.meta["notes"].append(
                f"unknown PHOTO_FIVE_PROVIDER={_want!r}, using agnes")
        self.base = None
        # Batch circuit breaker (2026-12-26): first Agnes CONNECT
        # failure (dead route, WinError 10060 class) trips this;
        # remaining slots + clean skip Agnes straight to CF
        # instead of each slot re-burning connect timeouts.
        # Generation slowness does NOT trip it (hedge's job).
        self._agnes_down = threading.Event()
        self._agnes_down_reason = ""
        self._diag_tls = threading.local()
        self.shots = shots
        self.hedge_budget = HedgeBudget(max_hedges=5)  # every slot may truncate its tail once  # per batch
        self.clean_base_img = None
        self._slots_started = False

    def _persist_meta(self):
        """Atomically persist meta.json in the job dir (seq1457
        P0): gate verdicts/metrics must survive on disk, not only
        in the in-memory dict a poller may snapshot mid-gate."""
        try:
            # Snapshot+write+replace under one lock (Cue seq1463):
            # a concurrent older snapshot must never land after a
            # newer one and resurrect stale gate state on disk.
            with self._persist_lock:
                with self.lock:
                    snap = copy.deepcopy(self.meta)
                tmp = os.path.join(
                    self.dir, f".meta.{uuid.uuid4().hex}.tmp")
                with open(tmp, "w") as fh:
                    json.dump(snap, fh, ensure_ascii=False)
                os.replace(tmp, os.path.join(self.dir, "meta.json"))
        except Exception as e:  # noqa: BLE001 - must not kill job
            # Not silent (Cue seq1463): surface on stderr; the
            # in-memory meta stays authoritative for the poller.
            print(f"photo-five: meta persist failed job={self.id}: "
                  f"{e!r}", file=sys.stderr)

    def prepare(self, raw):
        img = _Image.open(_io.BytesIO(raw)).convert("RGB")
        img.save(os.path.join(self.dir, "orig.png"))
        w, h = img.size
        scale = min(1.0, 1280 / max(w, h))  # .15 fastest: output
        # is 1K-capped and uploads <=1024, a 2400px working base
        # only taxed resize/gate CPU per slot
        self.base = img.resize((int(w * scale), int(h * scale)),
                               _Image.LANCZOS) if scale < 1 else img
        self.orig = self.base.copy()
        self._cleaned = False
        self.meta["base_size"] = list(self.base.size)
        self.meta["scene_checklist"] = _scene.analyze(self.base)
        for _i, _spec in enumerate(_scene.SLOT_SPEC):
            self.meta["slots"][_i]["subject_spec"] = _spec
        self._persist_meta()

    def _propagate_clean_base_review(self):
        """Cue seq1528: clean_base_needs_review must reach the
        five slots and the UI, not sit in meta alone. Every
        finished slot is demoted done -> needs_review with a
        visible gate_fails entry; pending/running slots carry
        the flag and are demoted when they finish (called again
        at slot finish and in _apply_gates). Zip stays allowed
        (owner seq1508: gates flag, never block download); a
        user accept records the override explicitly.

        Cue seq1537: the whole read-modify-write holds
        _commit_lock, the same lock accept() and a redraw's
        start transition hold, so propagation cannot interleave
        with either: it either lands before an accept (which
        then records the override and flips back to done) or
        after it (and sees the override, keeping done), and it
        never writes over a slot a redraw just claimed as
        running. Callers must not already hold _commit_lock."""
        with self._commit_lock:
            self._propagate_clean_base_review_locked()

    def _propagate_clean_base_review_locked(self):
        if not self.meta.get("clean_base_needs_review"):
            return
        for slot in self.meta["slots"]:
            slot["clean_base_needs_review"] = True
            fails = slot.setdefault("gate_fails", [])
            if "clean_base_unverified" not in fails:
                fails.append("clean_base_unverified")
            _ov = slot.get("gate_override") or {}
            if slot["status"] == "done" and not (
                    _ov.get("accepted_by") == "user"
                    and _ov.get("clean_base_needs_review")):
                # A user who saw the flag and accepted stays
                # accepted across later gate rounds.
                slot["status"] = "needs_review"
                slot["stage"] = "待复核"

    def _clean_original_people(self):
        """seq1491 + seq1519/1520: base with people -> clear
        originals FIRST (one edit), five shots then add new
        mid/far people on the clean base. Trigger = frontal face
        OR human-seg area > HUMAN_SEG_THRESHOLD (back/side/small/
        occluded people included). Empty/still-life bases skip the
        extra call. Seg unavailable or clean failure is recorded
        as clean_base_needs_review -- never a silent prompt-only
        pass (Cue seq1520)."""
        if getattr(self, "_cleaned", False) or self.provider_name == "mock":
            return
        self._cleaned = True
        # Parallel pre-checks: face + human-seg (first load ~12s)
        # + DETR (~4s) used to run serially before slot1 started.
        _pre = {}
        def _bg(name, fn):
            try:
                _pre[name] = fn(self.base)
            except Exception:
                _pre[name] = None
        # DETR first (~4s): 0 persons skips clean in every
        # branch below, so the ~12s human-seg never runs on
        # empty bases. Only DETR>=1/unavailable pays for seg.
        _detr_first = _detr_person_count(self.base)
        if _detr_first == 0:
            self.meta["original_persons_detr"] = 0
            self.meta["clean_base"] = "DETR 0 persons, no clean"
            self.meta["clean_base_needs_review"] = False
            self._persist_meta()
            return
        _pre["detr"] = _detr_first
        if _detr_first is not None and _detr_first >= 1:
            # .15 fastest: DETR already confirms people -- seg
            # (first load ~12s) + face pre-checks only arbitrated
            # false positives, which DETR>=1 settles. Straight
            # to clean; meta records what was skipped.
            self.meta["original_persons_detr"] = _detr_first
            self.meta["original_faces"] = None
            self.meta["human_seg_fraction"] = None
            return self._do_clean_edit([], None)
        _ths = [threading.Thread(target=_bg, args=("frac", _human_seg_fraction), daemon=True)]
        for _t in _ths:
            _t.start()
        try:
            boxes = _detect_faces(self.base)
        except Exception:
            boxes = []
        for _t in _ths:
            _t.join()
        frac = _pre.get("frac")
        _detr_cached = _pre.get("detr")
        self.meta["original_faces"] = len(boxes)
        self.meta["human_seg_fraction"] = (
            None if frac is None else round(frac, 4))
        if not boxes and frac is None:
            detr = _detr_cached
            self.meta["original_persons_detr"] = detr
            if detr == 0:
                self.meta["clean_base"] = (
                    "DETR 0 persons, no clean (seg unavailable)")
                self.meta["clean_base_needs_review"] = False
                self._persist_meta()
                return
            self.meta["clean_base"] = (
                "human seg unavailable, original people unverified")
            self.meta["clean_base_needs_review"] = True
            self._propagate_clean_base_review()
            self._persist_meta()
            return
        if not boxes and frac <= HUMAN_SEG_THRESHOLD:
            # Cue seq1528: seg <=0.5% does not prove nobody --
            # distant/occluded people are smaller than that.
            # DETR arbitrates: >=1 person -> clean anyway;
            # 0 -> confirmed empty; unavailable with seg above
            # the floor -> needs_review, not a silent pass.
            detr = _detr_cached
            self.meta["original_persons_detr"] = detr
            if detr == 0:
                self.meta["clean_base"] = (
                    f"no original people (seg {frac:.4f} <= "
                    f"{HUMAN_SEG_THRESHOLD}, DETR 0 persons)")
                self.meta["clean_base_needs_review"] = False
                self._persist_meta()
                return
            if detr is None and frac <= SMALL_SEG_UNVERIFIED_FLOOR:
                self.meta["clean_base"] = (
                    f"no original people (seg {frac:.4f} <= "
                    f"{SMALL_SEG_UNVERIFIED_FLOOR}, DETR unavailable)")
                self.meta["clean_base_needs_review"] = False
                self._persist_meta()
                return
            if detr is None:
                self.meta["clean_base"] = (
                    f"small-person check unverified (seg "
                    f"{frac:.4f}, DETR unavailable), needs review")
                self.meta["clean_base_needs_review"] = True
                self._propagate_clean_base_review()
                self._persist_meta()
                return
            # detr >= 1: fall through to the clean edit below
            # (small/distant/occluded original person).
        # Seg/face alone false-positive on empty scenes (measured
        # 2026-12-25, 8 bases: seg 2.6-8.7% indoor/closeup/
        # vertical, Haar faces on empty closeup/indoor); DETR
        # confirms real people (back/side included, crowd=45,
        # 7 empty=0) before burning a clean call / deleting a
        # subject. DETR unavailable -> conservative: clean anyway.
        detr = _detr_cached
        self.meta["original_persons_detr"] = detr
        if detr == 0:
            self.meta["clean_base"] = (
                f"DETR 0 persons, no clean (faces={len(boxes)} "
                f"seg={frac} false positive)")
            self.meta["clean_base_needs_review"] = False
            self._persist_meta()
            return
        return self._do_clean_edit(boxes, frac)

    def _do_clean_edit(self, boxes, frac):
        """Clean edit itself (.15: hedge 25->10s, max_wait 45;
        result stored as clean_base_img for redraws -- speculative
        parallel slots keep their original-base snapshot)."""
        prompt = ("Remove every person from this photo completely. "
                  "Rebuild the background behind them naturally -- "
                  "ground, walls, vegetation, signs continue "
                  "seamlessly. No residual face, body, clothes or "
                  "shadow of any person. Keep everything else, "
                  "composition, light and colours exactly as-is. "
                  "Add nobody and nothing new.")
        try:
            if self._agnes_down.is_set():
                raise _ProviderError(
                    "Agnes circuit open (connect failure earlier "
                    f"this batch): {self._agnes_down_reason}",
                    retryable=True, kind="connect")
            _clean_slots = _AttemptSlots()
            _diag_lock = threading.Lock()
            _diag_won = [False]
            def _clean_call():
                prov = _AG(timeout=55)
                try:
                    img = prov.edit(self.base, prompt,
                                    slot=_clean_slots.take())
                except Exception as e:
                    if getattr(e, "kind", None) == "connect":
                        self._agnes_down_reason = str(e)[:200]
                        self._agnes_down.set()
                    # Failure diag only fills an empty slot; it
                    # must never overwrite the winner's (Pickle
                    # seq1776 #2: late failed/abandoned threads
                    # clobbered clean_diag in finally).
                    with _diag_lock:
                        if not _diag_won[0] and getattr(
                                prov, "last_diag", None):
                            self.meta["clean_diag"] = prov.last_diag
                    raise
                with _diag_lock:
                    if not _diag_won[0]:
                        _diag_won[0] = True
                        if getattr(prov, "last_diag", None):
                            self.meta["clean_diag"] = prov.last_diag
                return img
            if self.speed_tier == "quality":
                # .16: clean also keys at t0, first wins.
                img = _race_first(
                    [_clean_call] * _race_agnes_n(),
                    max_wait=45.0).convert("RGB")
            else:
                img = run_hedged(_clean_call, CLEAN_HEDGE_AFTER_S,
                                 HedgeBudget(max_hedges=1),
                                 max_wait=45.0).convert("RGB")
            img.save(os.path.join(self.dir, "clean_base.png"))
            self.clean_base_img = img
            if not getattr(self, "_slots_started", False):
                self.base = img
            # Post-clean local re-verify (Cue seq1524): a returned
            # edit is not proof people are gone. Residual seg over
            # threshold (or seg now unavailable) -> needs_review.
            # .15: DETR resid (~seconds) before seg (first load
            # ~12s); seg only when DETR unavailable.
            _rd = _detr_person_count(img)
            if _rd is not None:
                resid = 0.0 if _rd == 0 else 1.0
                self.meta["clean_base_residual_detr"] = _rd
            else:
                resid = _human_seg_fraction(img)
            self.meta["clean_base_residual_fraction"] = (
                None if resid is None else round(resid, 4))
            if resid is None or resid > HUMAN_SEG_THRESHOLD:
                self.meta["clean_base"] = (
                    f"clean returned but residual unverified/high "
                    f"(resid {resid}), needs review")
                self.meta["clean_base_needs_review"] = True
            else:
                self.meta["clean_base"] = (
                    f"original people cleared first "
                    f"({len(boxes)} face(s), seg {frac}, "
                    f"resid {resid:.4f})")
                self.meta["clean_base_needs_review"] = False
        except Exception as e:  # noqa: BLE001
            self.meta["clean_base"] = (
                f"clean failed, needs review: {e}")[:160]
            self.meta["clean_base_needs_review"] = True
        self._propagate_clean_base_review()
        self._persist_meta()

    def _prompt(self, shot):
        note = _scene.prompt_note(self.meta.get("scene_checklist") or {})
        return (_v3.KEEP if self.mode == "locked" else _v4.COMMON) + shot + note

    def _locked_weather(self, shot):
        """Whole-frame weather+people edit; internal locked-band diff."""
        import numpy as _np
        base = self.base
        img = _MS(timeout=600).edit(base, self._prompt(shot)).convert("RGB")
        if img.size != base.size:
            # 禁默默非等比拉伸（共识 seq1434：2000x1200→2048x1149 差
            # 约6.9% 会变形）；比例差>2% 显式失败，舍入级差异才 resize。
            _ar_b = base.size[0] / base.size[1]
            _ar_i = img.size[0] / img.size[1]
            if abs(_ar_i / _ar_b - 1) > 0.02:
                raise ValueError(
                    f"locked_weather 比例不符 base={base.size} "
                    f"out={img.size}，拒绝非等比拉伸")
            img = img.resize(base.size, _Image.LANCZOS)
        w, h = base.size
        band = (int(w * 0.30), int(h * 0.33), int(w * 0.72), int(h * 0.58))
        a = _np.asarray(base.crop(band)).astype(int)
        b = _np.asarray(img.crop(band)).astype(int)
        return img, {"locked_band_mean_abs_diff":
                     round(float(abs(a - b).mean()), 2)}

    def _agnes_plain(self, shot, slot=0, diag_sink=None, base=None):
        """Agnes whole-frame edit (30.3s measured), no paste-back.

        The old museum sign-region lockback paste was removed
        2026-12-25 (owner seq1207/1211): it hard-pasted a fixed
        trapezoid of the base image, which is exactly the pasted-on
        look the owner ruled out and wrong for other scene types.
        Whole-frame fusion only."""
        prov = _AG(timeout=55)
        try:
            return prov.edit(base if base is not None else self.base,
                             self._prompt(shot), slot=slot)
        except Exception as e:
            if getattr(e, "kind", None) == "connect":
                self._agnes_down_reason = str(e)[:200]
                self._agnes_down.set()
            raise
        finally:
            # Hedge runs this in a worker thread: thread-local
            # would be lost, so also append to the caller's sink.
            d = getattr(prov, "last_diag", None)
            self._diag_tls.diag = d
            if diag_sink is not None and d:
                diag_sink.append(d)

    def _provider_edit(self, name, shot, slot=0, base=None):
        """One engine call, race by tier (.16, owner 2026-12-26
        Agnes-first, CF quality-for-speed not default):
        quality 稳质档 (default): Agnes RACE_AGNES_KEYS keys all
        fired at t0 per slot (distinct keys via _AttemptSlots),
        first success wins; Cloudflare only as delayed hedge at
        +RACE_CF_HEDGE_AFTER_S, or immediately if every Agnes
        attempt already failed (connect/429 -- no triple wait:
        attempts run in parallel and the endpoint probe /
        circuit breaker fail fast). Probe 2026-12-26: 15
        concurrent (5/key) zero 429, per-slot winners
        17.8-25.4s, group ~25s vs .14 Agnes path 42s and .15
        CF-first 12.7s. Burns ~3x free Agnes quota per slot.
        fast 最快档 (opt-in): .15 CF at t0, Agnes +6s, Agnes
        duplicate +16s.
        Diag = earliest SUCCESSFUL attempt (Pickle seq1757),
        enriched with race counts (spawned / 429s)."""
        base = base if base is not None else self.base
        if name == "agnes":
            if self._agnes_down.is_set():
                raise _ProviderError(
                    "Agnes circuit open (connect failure earlier "
                    f"this batch): {self._agnes_down_reason}",
                    retryable=True, kind="connect")
            _slots = _AttemptSlots()
            _sink = []  # (t_end, ok, diag)
            _sink_lock = threading.Lock()
            def _record(ok, diag):
                if diag:
                    with _sink_lock:
                        _sink.append((time.monotonic(), ok, diag))
            def _agnes_call():
                _d = []
                try:
                    img = self._agnes_plain(
                        shot, slot + _slots.take(), diag_sink=_d,
                        base=base)
                    _record(True, _d[-1] if _d else None)
                    return img
                except Exception:
                    _record(False, _d[-1] if _d else None)
                    raise
            def _cf_call():
                prov = _CF()
                try:
                    img = prov.edit(base, self._prompt(shot))
                    _record(True, getattr(prov, "last_diag", None))
                    return img
                except Exception:
                    _record(False, getattr(prov, "last_diag", None))
                    raise
            results, errors = [], []
            cond = threading.Condition()
            alive = [0]
            def _worker(fn):
                try:
                    r = fn()
                    with cond:
                        if not results:
                            results.append(r)
                except Exception as e:  # noqa: BLE001
                    if _is_429(e) or getattr(e, "status", None) in range(500, 600):
                        self.hedge_budget.stop()
                    with cond:
                        errors.append(e)
                finally:
                    with cond:
                        alive[0] -= 1
                        cond.notify_all()
            def _spawn(fn):
                with cond:
                    alive[0] += 1
                threading.Thread(target=_worker, args=(fn,),
                                 daemon=True).start()
            def _wait_until(t_abs):
                with cond:
                    while not results and alive[0] > 0:
                        left = t_abs - time.monotonic()
                        if left <= 0:
                            break
                        cond.wait(left)
                    return bool(results) or alive[0] == 0
            def _settled_failed():
                # Snapshot under cond (Pickle seq1776 #3):
                # daemon workers may still append after timeout.
                with cond:
                    return not results and bool(errors)
            _spawned = {"agnes": 0, "cloudflare": 0}
            _orig_spawn = _spawn
            def _spawn_counted(fn, kind):
                _spawned[kind] += 1
                _orig_spawn(fn)
            try:
                t0 = time.monotonic()
                _cf_avail = _CF().available()
                if self.speed_tier == "quality":
                    # Agnes keys at t0; CF delayed hedge only.
                    for _ in range(_race_agnes_n()):
                        _spawn_counted(_agnes_call, "agnes")
                    if not _wait_until(t0 + RACE_CF_HEDGE_AFTER_S):
                        if _cf_avail:
                            _spawn_counted(_cf_call, "cloudflare")
                    elif _cf_avail and _settled_failed():
                        # all Agnes settled failed fast: CF now,
                        # do not wait out the hedge delay
                        _spawn_counted(_cf_call, "cloudflare")
                else:
                    _cf_first = _cf_avail
                    _spawn_counted(
                        _cf_call if _cf_first else _agnes_call,
                        "cloudflare" if _cf_first else "agnes")
                    # Stage 2 at +6s, or immediately if stage 1
                    # settled failed (Pickle seq1771: fast-fail
                    # must not skip the +16s duplicate below).
                    _wait_until(t0 + RACE_AGNES_AFTER_S)
                    if not results:
                        _spawn_counted(
                            _agnes_call if _cf_first else _cf_call,
                            "agnes" if _cf_first else "cloudflare")
                    # Stage 3 Agnes duplicate at +16s -- only if
                    # no 429/5xx stopped hedging (Pickle seq1771:
                    # race path never checked hedge_budget).
                    _wait_until(t0 + RACE_AGNES_DUP_AFTER_S)
                    if not results and not self.hedge_budget.stopped:
                        _spawn_counted(_agnes_call, "agnes")
                _wait_until(t0 + RACE_MAX_WAIT_S)
                with cond:
                    if results:
                        return results[0]
                    if errors:
                        # prefer 429/5xx signal like hedge.py
                        for e in errors:
                            if _is_429(e):
                                raise e
                        raise errors[0]
                raise TimeoutError(f"race slot exceeded {RACE_MAX_WAIT_S}s")
            finally:
                with cond:
                    _errors_snap = list(errors)
                with _sink_lock:
                    ok_diags = [d for _t, ok, d in sorted(_sink) if ok]
                    _diag = (ok_diags[0] if ok_diags else
                             (_sink[-1][2] if _sink else None))
                    if _diag is not None:
                        _diag = dict(_diag)
                        _diag["race_tier"] = self.speed_tier
                        _diag["race_spawned"] = dict(_spawned)
                        _diag["race_429"] = sum(
                            1 for e in _errors_snap if _is_429(e))
                    self._diag_tls.diag = _diag
        if name == "cloudflare":
            prov = _CF()
            try:
                return prov.edit(base, self._prompt(shot))
            finally:
                self._diag_tls.diag = getattr(prov, "last_diag", None)
        if name == "modelscope":
            return _MS(timeout=600).edit(base, self._prompt(shot))
        return _MOCK().edit(base, self._prompt(shot))

    def _run_slot(self, i):
        """Single-flight per slot (Cue seq1367). Returns False at
        once if this slot is already running -- no state,
        quarantine, or tmp file is touched by the loser."""
        if not self._slot_locks[i].acquire(blocking=False):
            return False
        try:
            self._run_slot_locked(i)
            return True
        finally:
            self._slot_locks[i].release()

    def _run_slot_locked(self, i, _auto=0):
        name, shot = self.shots[i]
        slot = self.meta["slots"][i]
        _vlabel, _vsuffix = REDRAW_VARIANTS[slot.get("variant_idx", 0) % len(REDRAW_VARIANTS)]
        slot["variant_label"] = _vlabel
        shot = shot + _vsuffix
        # Start transition is atomic vs gate verdict commits
        # (Cue seq1380): either a gate round commits its verdicts
        # first and this transition then clears them, or this
        # transition lands first and that round's revalidation sees
        # status=running / quarantined file and falls back to
        # incomplete five. No interleaving writes a stale verdict
        # over a running slot.
        with self._commit_lock:
            if getattr(self, "_published", None):
                self._published.discard(i)
            # Redraw must not carry the previous image's verdicts
            # (Pickle seq1334): clear stale fail/gate/override fields
            # before regenerating; _apply_gates re-derives the rest.
            for _k in ("fail_reason", "thumbnail_flag", "gate_override",
                       "gate_fails", "face_gate", "face_gate_detail",
                       "gate_skipped", "provider", "manual_checklist",
                       "manual_checklist_status", "composition",
                       "output_size", "retry_note", "diag",
                       "attempts",
                       "clean_base_needs_review", "_face_pre"):
                slot.pop(_k, None)
            slot["status"] = "running"
            slot["stage"] = "生成中"
            slot["started_at_ms"] = int(time.time() * 1000)
            slot["prompt"] = self._prompt(shot)
            # Quarantine the previous image before regenerating (Cue
            # seq1355): a failed/in-progress redraw must never deliver,
            # gate, or zip the old slotN.jpg as if it were this round's.
            _old = os.path.join(self.dir, f"slot{i + 1}.jpg")
            if os.path.exists(_old):
                os.replace(_old,
                           os.path.join(self.dir, f"slot{i + 1}.prev.jpg"))
            # The five this group verdict judged no longer exists:
            # drop it (and pair flags) now, not when the redraw
            # finishes, so no stale pass shows while running.
            for _s in self.meta["slots"]:
                _s.pop("thumbnail_flag", None)
            self.meta["thumbnail_check"] = {
                "skipped": "incomplete five",
                "valid_slots": [s["slot_id"] for s in self.meta["slots"]
                                if s["status"] in ("done", "needs_review")]}
            self.meta["group_gate_fails"] = []
            self.meta["group_gate_skipped"] = "incomplete five"
            self.meta["gates_status"] = "pending"
        self._persist_meta()
        self.t0 = self.t0 or time.time()  # direct _run_slot safety
        t0 = time.time()
        # .15 speculative clean: snapshot the base this slot
        # actually generates from (clean thread may publish
        # clean_base_img mid-flight; later slots/redraws use it,
        # in-flight slots keep a consistent snapshot + gate base)
        _base_snap = getattr(self, "clean_base_img", None) or self.base
        # Primary = PHOTO_FIVE_PROVIDER choice; then the remaining
        # free engines in preference order (Agnes, Cloudflare,
        # ModelScope last). Explicit mock stays offline: no fallback
        # to a real engine.
        failures = []
        if self.provider_name == "mock":
            chain = ["mock"]
        else:
            # ModelScope excluded from the auto chain (owner
            # 2026-12-25: too slow; a 112-347s fallback is why
            # groups felt stuck). Explicit provider still works.
            chain = [self.provider_name] + [
                n for n in ("agnes", "cloudflare")
                if n != self.provider_name]
            if self._agnes_down.is_set() and "agnes" in chain \
                    and len(chain) > 1:
                chain.remove("agnes")
                failures.append(
                    "agnes skipped (circuit open: connect failure "
                    f"earlier this batch: {self._agnes_down_reason})")
        for pname in chain:
            slot["stage"] = f"生成中({pname})"
            self._diag_tls.diag = None
            try:
                try:
                    img = self._provider_edit(pname, shot, i, base=_base_snap)
                except Exception as e:  # noqa: BLE001
                    slot["stage"] = "限流等待重试"
                    # Agnes 429: one short-backoff retry before
                    # degrading (seq1453/1457 P1). Other engines /
                    # errors fall through to the fallback chain.
                    if pname != "agnes" or not _is_429(e):
                        raise
                    slot["retry_note"] = (
                        f"agnes 429, backoff {AGNES_429_BACKOFF_S}s "
                        "then one retry")
                    time.sleep(AGNES_429_BACKOFF_S)
                    img = self._provider_edit(pname, shot, i, base=_base_snap)
                # Atomic publish: a half-written file must never be
                # served/zipped as a finished slot (Cue seq1355).
                # Unique tmp per attempt (Cue seq1367): even a
                # future lock bypass cannot share a tmp path.
                _tmp = os.path.join(
                    self.dir, f"slot{i + 1}.{uuid.uuid4().hex}.tmp.jpg")
                try:
                    img.save(_tmp, quality=94)
                    os.replace(_tmp, os.path.join(self.dir,
                                                   f"slot{i + 1}.jpg"))
                except Exception:
                    if os.path.exists(_tmp):
                        os.remove(_tmp)
                    raise
                slot["status"] = "done"
                _diag_now = getattr(self._diag_tls, "diag", None) or {}
                slot["provider"] = _diag_now.get("provider") or pname
                # .15: first image timestamp at publish, not
                # after composition/face gates
                with self.lock:
                    if "first_image_ms" not in self.meta:
                        self.meta["first_image_ms"] = int(
                            (time.time() - self.t0) * 1000)
                    _pub = getattr(self, "_published", None)
                    if _pub is None:
                        _pub = self._published = set()
                    _pub.add(i)
                    if len(_pub) == 5 and "total_5_ms" not in self.meta:
                        self.meta["total_5_ms"] = int(
                            (time.time() - self.t0) * 1000)
                if failures:
                    slot["fail_reason"] = (
                        "; ".join(failures) + f"; {pname} fallback")
                    # Top-level label must not keep claiming only the
                    # primary when a fallback produced the image
                    # (Cue seq1336).
                    with self.lock:
                        if pname not in self.meta["fallback_providers"]:
                            self.meta["fallback_providers"].append(pname)
                        self.meta["provider_label"] = (
                            self._provider_label_base + "（实际兜底含 "
                            + "/".join(self.meta["fallback_providers"])
                            + "）")
                break
            except Exception as e:  # noqa: BLE001 - free fallbacks
                failures.append(f"{pname} failed ({e})"[:200])
            finally:
                _d = getattr(self._diag_tls, "diag", None)
                if _d:
                    slot.setdefault("attempts", []).append(_d)
                    slot["diag"] = _d
                    self._diag_tls.diag = None
        else:
            slot["status"] = "failed"
            slot["stage"] = "失败"
            slot["fail_reason"] = "; ".join(failures)
        # error-class auto gate (owner seq1303): gross measurable
        # defects -> needs_review, never silently done; manual
        # checklist recorded for human/dual review.
        if slot["status"] == "done":
            slot["stage"] = "自动闸检查"
            slot["manual_checklist"] = _MANUAL
            slot["manual_checklist_status"] = "pending"
            if not self.gates_enabled:
                # One-click gate skip (Pickle seq1312): true night /
                # fog / vivid-sign scenes must not be false-killed.
                slot["gate_fails"] = []
                slot["gate_skipped"] = "gates disabled by user/env"
                slot["composition"] = {"status": "skipped:gates_disabled"}
            else:
                _metrics = {}
                try:
                    _img = _Image.open(os.path.join(self.dir, f"slot{i + 1}.jpg"))
                    slot["output_size"] = list(_img.size)
                    slot["gate_fails"] = _gate_slot(
                        _img, _base_snap, mode=self.mode,
                        metrics_out=_metrics, shot_name=name,
                        original=getattr(self, "orig", None))
                except Exception as e:  # noqa: BLE001
                    slot["gate_fails"] = [f"gate_error:{e}"]
                # Metrics persist pass or fail (seq1457 P0).
                slot["composition"] = _metrics or {
                    "status": "gate_error"}
                # .15: face gate here, parallel across slot
                # threads; _apply_gates reuses it when the file
                # identity still matches, else recomputes.
                try:
                    _fv, _fd = _face_gate(_img)
                    _st = os.stat(os.path.join(
                        self.dir, f"slot{i + 1}.jpg"))
                    slot["_face_pre"] = {
                        "verdict": _fv, "detail": _fd,
                        "sig": [_st.st_ino, _st.st_mtime_ns,
                                _st.st_size]}
                except Exception:
                    slot.pop("_face_pre", None)
                if slot["gate_fails"]:
                    slot["status"] = "needs_review"
                    # seq1491: bright-green / original-residual
                    # fail -> auto redraw once, no manual click.
                    _auto_fails = [f for f in slot["gate_fails"]
                                   if f.startswith(
                                       ("bright_green_lockback",
                                        "original_person_residual"))]
                    if _auto_fails and _auto < 1:
                        slot["auto_redraw"] = (
                            "auto redraw once: " + ",".join(_auto_fails))
                        self._persist_meta()
                        self._run_slot_locked(i, _auto + 1)
                        return
        # Cue seq1528: unverified clean base demotes this slot
        # (and any finished siblings) -- never a silent done.
        self._propagate_clean_base_review()
        if slot["status"] in ("done", "needs_review"):
            slot["stage"] = "完成" if slot["status"] == "done" else "待复核"
        slot["elapsed_ms"] = int((time.time() - t0) * 1000)
        with self.lock:
            done = [s for s in self.meta["slots"]
                    if s["status"] in ("done", "needs_review")]
            if done and "first_image_ms" not in self.meta:
                self.meta["first_image_ms"] = int((time.time() - self.t0) * 1000)
            if len(done) == 5:
                self.meta["total_5_ms"] = int((time.time() - self.t0) * 1000)
        self._persist_meta()


    def _apply_gates(self):
        # All gates_status transitions inside _gates_lock (Pickle
        # seq1462): setting "running" outside let a concurrent
        # finisher's "complete" be overwritten back to "running".
        try:
            with self._gates_lock:
                self.meta["gates_status"] = "running"
                self.meta.pop("gates_error", None)
                try:
                    self._apply_gates_locked()
                except Exception as e:
                    # Cue seq1463: a gate exception must not leave
                    # gates_status stuck on "running" with no
                    # persist; record it, mark pending, re-raise.
                    self.meta["gates_status"] = "pending"
                    self.meta["gates_error"] = repr(e)
                    raise
                if self.meta.get("gates_status") == "running":
                    # incomplete five: not complete
                    self.meta["gates_status"] = "pending"
                else:
                    self.meta.pop("gates_error", None)
        finally:
            self._persist_meta()

    def _apply_gates_locked(self):
        """Face gate per slot + thumbnail-separation gate over the
        five. Fail/skipped -> needs_review, never silently done.
        Gates are always on (owner seq1508, no switch); the
        gates_enabled=False branch below is unreachable legacy."""
        # Stale thumbnail flags from a previous five must not survive
        # a redraw that now passes (Pickle seq1334).
        for slot in self.meta["slots"]:
            slot.pop("thumbnail_flag", None)
        # Cue seq1528: group round must not leave a done slot
        # standing on an unverified clean base.
        self._propagate_clean_base_review()
        if not self.gates_enabled:
            self.meta["gates_status"] = "complete"
            with self._commit_lock:
                self.meta["thumbnail_check"] = {"skipped": "gates disabled"}
                self.meta["group_gate_fails"] = []
                self.meta.pop("group_gate_skipped", None)
                for slot in self.meta["slots"]:
                    if slot["status"] == "running":
                        continue  # its start transition cleared verdicts
                    slot["face_gate"] = "skipped"
                    slot["face_gate_detail"] = "gates disabled by user/env"
            return
        def face_gate(img):
            return _face_gate(img)
        # Stable five-image snapshot (Cue seq1370): load each valid
        # slot once into memory with its file identity. Face,
        # thumbnail and group gates all judge these in-memory
        # images -- no file is reopened, so another slot's redraw
        # quarantining its jpg mid-gate cannot raise or swap the
        # judged image. Before any verdict is applied, identity +
        # status are rechecked; a slot that started redrawing (or
        # was replaced) since the snapshot makes this round
        # "incomplete five" instead of judging a stale five. That
        # redraw re-applies gates when it finishes.
        def _sig(path):
            try:
                st = os.stat(path)
            except OSError:
                return None
            return (st.st_ino, st.st_mtime_ns, st.st_size)

        snapshot = [None] * 5  # {img, sig} per valid slot
        face_verdicts = [None] * 5  # deferred to the atomic commit
        for i, slot in enumerate(self.meta["slots"]):
            path = os.path.join(self.dir, f"slot{i + 1}.jpg")
            if slot["status"] not in ("done", "needs_review"):
                continue
            sig = _sig(path)
            if sig is None:
                continue
            try:
                with _Image.open(path) as _im:
                    img = _im.convert("RGB")
            except Exception:  # noqa: BLE001 - quarantined mid-gate
                continue
            if _sig(path) != sig or slot["status"] not in (
                    "done", "needs_review"):
                continue
            snapshot[i] = {"img": img, "sig": sig}
            _pre = slot.get("_face_pre") or {}
            if list(_pre.get("sig") or []) == list(sig):
                verdict, detail = _pre["verdict"], _pre["detail"]
            else:
                verdict, detail = face_gate(img)
            if _sig(path) != sig or slot["status"] not in (
                    "done", "needs_review"):
                snapshot[i] = None
                continue
            face_verdicts[i] = (verdict, detail)

        def _fresh_i(i):
            snap = snapshot[i]
            if snap is None:
                return False
            slot = self.meta["slots"][i]
            if slot["status"] not in ("done", "needs_review"):
                return False
            return _sig(os.path.join(
                self.dir, f"slot{i + 1}.jpg")) == snap["sig"]

        def _snapshot_fresh():
            return all(_fresh_i(i) for i in range(5))

        # Commit helpers: callers hold _commit_lock (Cue seq1380), so
        # revalidation and verdict writes are atomic vs a redraw's
        # start transition.
        def _apply_face_verdicts():
            for i, slot in enumerate(self.meta["slots"]):
                if _fresh_i(i) and face_verdicts[i]:
                    verdict, detail = face_verdicts[i]
                    # Item-only slots 2/4 (both modes stagger NO
                    # people): Haar false-fires on stone/sign
                    # texture (spring slot2, seq1395) -- record the
                    # verdict as evidence, never demote on it; a
                    # real added person stays on the manual
                    # checklist. People slots keep the hard gate.
                    # Cue seq1404: exemption covers WEAK Haar
                    # hits only. A STRONG hit (survives
                    # minNeighbors=20, see face_gate) in an
                    # item-only slot means the model likely
                    # inserted a real front face -> needs_review
                    # like a people slot. Residual tradeoff: a
                    # real face too small/soft to survive mn=20
                    # still passes the auto gate here; recorded
                    # detail + manual checklist are the catch.
                    if (i in (1, 3) and verdict != "pass"
                            and not detail.startswith("STRONG")):
                        slot["face_gate"] = "skipped_item_only"
                        slot["face_gate_detail"] = (
                            detail + "; item-only slot, Haar "
                            "false-positive prone, not demoted")
                        continue
                    slot["face_gate"] = verdict
                    slot["face_gate_detail"] = detail
                    if verdict != "pass":
                        slot["status"] = "needs_review"
                elif slot["status"] != "running":
                    slot.pop("face_gate", None)
                    slot.pop("face_gate_detail", None)
                # running: its start transition already cleared these;
                # never write a verdict over it.

        def _incomplete(detail=None):
            # Never keep the previous round's verdict (Cue seq1355).
            _apply_face_verdicts()
            self.meta["thumbnail_check"] = {
                "skipped": "incomplete five",
                "valid_slots": [i + 1 for i in range(5) if _fresh_i(i)]}
            if detail:
                self.meta["thumbnail_check"]["detail"] = detail
            self.meta["group_gate_fails"] = []
            self.meta["group_gate_skipped"] = "incomplete five"

        if not all(snapshot) or not _snapshot_fresh():
            with self._commit_lock:
                _incomplete()
            return
        try:
            pairs = thumbnail_pair_diffs_images(
                [snap["img"] for snap in snapshot])
            group_fails = _gate_group(
                [snap["img"] for snap in snapshot])
        except Exception as e:  # noqa: BLE001
            # Any gate-computation failure on the snapshot is an
            # incomplete five, never a crashed gate round (seq1370).
            with self._commit_lock:
                _incomplete(f"gate computation failed: {e}")
            return
        worst = min(pairs, key=lambda d: d["diff"])
        # Atomic commit (Cue seq1380): revalidate + write under
        # _commit_lock. A redraw starting before this lock lands its
        # transition first and revalidation fails -> incomplete five;
        # a redraw starting after waits, then clears these verdicts.
        # There is no check-then-write window left.
        with self._commit_lock:
            if not _snapshot_fresh():
                _incomplete("slot changed during gate computation")
                return
            if self._gate_commit_hook is not None:
                self._gate_commit_hook()
            _apply_face_verdicts()
            self.meta["thumbnail_check"] = {
                "pairs": pairs, "min_pair": worst,
                "threshold": THUMB_MIN_PAIR_DIFF,
                "pass": worst["diff"] >= THUMB_MIN_PAIR_DIFF}
            if worst["diff"] < THUMB_MIN_PAIR_DIFF:
                for n in worst["pair"]:
                    slot = self.meta["slots"][n - 1]
                    if slot["status"] == "done":
                        slot["status"] = "needs_review"
                    slot["thumbnail_flag"] = (
                        f"pair {worst['pair']} diff {worst['diff']} "
                        f"< {THUMB_MIN_PAIR_DIFF}: five not "
                        "distinguishable at thumbnail size")
            # Only this round's valid snapshot counts -- file existence
            # alone must not resurrect an old image (Cue seq1355).
            self.meta["group_gate_fails"] = group_fails
            self.meta.pop("group_gate_skipped", None)
            self.meta["gates_status"] = "complete"
        self._persist_meta()

    def run_all(self):
        self.t0 = time.time()
        # .15 fastest: warm endpoint probe/TLS pool and run
        # clean SPECULATIVELY in parallel with the five slots.
        # Slots snapshot the original base (prompt already
        # orders original-people removal first; residual gate
        # auto-redraws once, on the clean base if it landed).
        # Person-base group time ~= max(clean, slots) instead
        # of clean + slots. Trade: clean quota may be spent
        # even when slots needed no redraw; clean verdict still
        # propagates needs_review before gates complete.
        threading.Thread(target=_AG.warm_endpoint, daemon=True).start()
        self._slots_started = True
        _clean_th = threading.Thread(
            target=self._clean_original_people, daemon=True)
        _clean_th.start()
        with _TPE(max_workers=5) as ex:
            futs = []
            # No stagger: slots map slot%keys (3 keys -> 2+2+1),
            # per-key semaphore caps concurrency. The old 1.6s
            # stagger added 6.4s before slot5 even started.
            futs = [ex.submit(self._run_slot, i) for i in range(5)]
            for f in futs:
                f.result()
        _clean_th.join(timeout=60)
        self._propagate_clean_base_review()
        self._apply_gates()  # incl. group_gate_fails recompute

    def _bump_variant(self, i):
        slot = self.meta["slots"][i]
        slot["redraw_count"] = slot.get("redraw_count", 0) + 1
        slot["variant_idx"] = slot["redraw_count"] % len(REDRAW_VARIANTS)
        slot["variant_label"] = REDRAW_VARIANTS[slot["variant_idx"]][0]

    def redraw(self, n):
        """Synchronous redraw. False = slot already running
        (rejected, nothing touched); True = ran to completion."""
        if not self._slot_locks[n - 1].acquire(blocking=False):
            return False
        try:
            self._bump_variant(n - 1)
            self.t0 = self.t0 or time.time()
            self._run_slot_locked(n - 1)
            self._apply_gates()
            return True
        finally:
            self._slot_locks[n - 1].release()

    def start_redraw(self, n):
        """Async redraw for the HTTP handler: claim the slot
        synchronously so a double-click gets an immediate
        rejection (409), not a second competing thread
        (Cue seq1367). False = already running."""
        if not self._slot_locks[n - 1].acquire(blocking=False):
            return False

        self._bump_variant(n - 1)
        def _work():
            try:
                self.t0 = self.t0 or time.time()
                self._run_slot_locked(n - 1)
                self._apply_gates()
            finally:
                self._slot_locks[n - 1].release()

        threading.Thread(target=_work, daemon=True).start()
        return True

    def accept(self, n):
        """One-click gate override (Pickle seq1312): user accepts a
        needs_review slot as-is (night/fog/vivid sign false-kill).
        Records the override, never erases the gate evidence."""
        slot = self.meta["slots"][n - 1]
        # Same commit lock: accept must not flip a slot a redraw has
        # just claimed back to done (seq1380 class).
        with self._commit_lock:
            if slot["status"] == "needs_review":
                slot["status"] = "done"
                slot["manual_checklist_status"] = "accepted_by_user"
                slot["gate_override"] = {
                    "accepted_by": "user", "at": time.time(),
                    "gate_fails": slot.get("gate_fails", []),
                    "face_gate": slot.get("face_gate"),
                    "clean_base_needs_review": bool(
                        self.meta.get("clean_base_needs_review")),
                    "thumbnail_flag": slot.get("thumbnail_flag")}
        self._persist_meta()
        return slot

    def cancel(self):
        self.cancel_event.set()

    def zip_bytes(self):
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as z:
            for i in range(1, 6):
                # Only this round's valid slots ship; a leftover file
                # for a failed/running slot must not be packaged
                # (Cue seq1355).
                if self.meta["slots"][i - 1]["status"] not in (
                        "done", "needs_review"):
                    continue
                p = os.path.join(self.dir, f"slot{i}.jpg")
                try:
                    if os.path.exists(p):
                        z.write(p, f"slot{i}.jpg")
                except FileNotFoundError:
                    continue  # quarantined by a concurrent redraw
            z.writestr("meta.json", json.dumps(self.meta, ensure_ascii=False))
        return buf.getvalue()


# --- self-update (.20, 2026-12-26 user: "也不自动检测更新了").
# Root causes found: (1) check ran ONCE at startup -- a long-lived
# exe never rechecked; (2) only raw had the newest version while
# every CDN mirror lagged (.9-.12 vs .19), so when raw was
# unreachable from the user's network the mirrors answered an OLD
# version and the page said "已是最新版" -- detection looked dead;
# (3) update fetch ignored PHOTO_FIVE_PROXY/.env proxy entirely.
# Fixes: relay + public-proxy sources added, parallel query with
# per-source detail shown (never silent), recheck every 10 min +
# manual button, fetch via providers._urlopen (proxy/socks aware),
# and a signed manifest (Ed25519, pubkey embedded) so code from a
# public proxy / mirror cannot be poisoned: version + per-file
# sha256 must match the signature or the set is rejected whole.
UPDATE_BASES = [
    "https://agnes-relay.1006116687.workers.dev/update/",
    "https://gh-proxy.com/https://raw.githubusercontent.com/chenl1145/photo-five/main/",
    "https://cdn.jsdelivr.net/gh/chenl1145/photo-five@main/",
    "https://fastly.jsdelivr.net/gh/chenl1145/photo-five@main/",
    "https://gcore.jsdelivr.net/gh/chenl1145/photo-five@main/",
    "https://cdn.statically.io/gh/chenl1145/photo-five/main/",
    "https://raw.githubusercontent.com/chenl1145/photo-five/main/",
]
UPDATE_FILES = ["app.py", "providers.py", "pipeline.py", "fusion_v3.py",
                "shots_v4.py", "error_rules.py", "hedge.py",
                "lockback.py", "scene_check.py", "README.md", "VERSION"]
UPDATE_STATUS = {"state": "idle", "msg": "更新检查中…", "sources": []}
_UPDATE_LOCK = threading.Lock()
_UPDATE_PUBKEY = bytes.fromhex(
    "14bb4422bd867c14bceda0b9cdfec89e8a6684ee73b052a46f928352aa6bb930")

# --- Ed25519 verify (RFC 8032, pure python, stdlib only) ---
_ED_Q = 2 ** 255 - 19
_ED_L = 2 ** 252 + 27742317777372353535851937790883648493
_ED_D = -121665 * pow(121666, _ED_Q - 2, _ED_Q) % _ED_Q
_ED_I = pow(2, (_ED_Q - 1) // 4, _ED_Q)

def _ed_xrecover(y):
    xx = (y * y - 1) * pow(_ED_D * y * y + 1, _ED_Q - 2, _ED_Q) % _ED_Q
    x = pow(xx, (_ED_Q + 3) // 8, _ED_Q)
    if (x * x - xx) % _ED_Q != 0:
        x = x * _ED_I % _ED_Q
    if x % 2 != 0:
        x = _ED_Q - x
    return x

_ED_BY = 4 * pow(5, _ED_Q - 2, _ED_Q) % _ED_Q
_ED_B = [_ed_xrecover(_ED_BY) % _ED_Q, _ED_BY]

def _ed_add(P, Q):
    x1, y1 = P
    x2, y2 = Q
    t = _ED_D * x1 * x2 * y1 * y2
    return [(x1 * y2 + x2 * y1) * pow(1 + t, _ED_Q - 2, _ED_Q) % _ED_Q,
            (y1 * y2 + x1 * x2) * pow(1 - t, _ED_Q - 2, _ED_Q) % _ED_Q]

def _ed_mul(P, e):
    Q = [0, 1]
    while e:
        if e & 1:
            Q = _ed_add(Q, P)
        P = _ed_add(P, P)
        e >>= 1
    return Q

def _ed_decode_point(s):
    y = int.from_bytes(s, "little") & (2 ** 255 - 1)
    x = _ed_xrecover(y)
    if (x & 1) != (s[31] >> 7):
        x = _ED_Q - x
    if (-x * x + y * y - 1 - _ED_D * x * x * y * y) % _ED_Q != 0:
        raise ValueError("point not on curve")
    return [x, y]

def _ed_verify(sig, msg, pk=_UPDATE_PUBKEY):
    try:
        if len(sig) != 64:
            return False
        import hashlib as _hl
        R = _ed_decode_point(sig[:32])
        A = _ed_decode_point(pk)
        S = int.from_bytes(sig[32:], "little")
        if S >= _ED_L:
            return False
        h = int.from_bytes(
            _hl.sha512(sig[:32] + pk + msg).digest(), "little")
        return _ed_mul(_ED_B, S) == _ed_add(R, _ed_mul(A, h))
    except Exception:
        return False

def _manifest_ok(manifest_bytes, staged, remote):
    """Signed manifest gate: signature over canonical
    {version, files} JSON, version must equal the advertised
    remote, every file sha256 must match. Any mismatch rejects
    the whole set (public-proxy poisoning / mixed versions)."""
    try:
        import hashlib as _hl
        m = json.loads(manifest_bytes.decode("utf-8"))
        payload = json.dumps(
            {"version": m["version"], "files": m["files"]},
            sort_keys=True, separators=(",", ":")).encode()
        if not _ed_verify(bytes.fromhex(m["sig"]), payload):
            return False
        if m["version"] != remote:
            return False
        if set(m["files"]) != set(UPDATE_FILES):
            return False
        return all(_hl.sha256(staged[n]).hexdigest() == m["files"][n]
                   for n in UPDATE_FILES)
    except Exception:
        return False

def _ver_tuple(v):
    out = []
    for x in str(v).strip().split("."):
        try: out.append(int(x))
        except ValueError: out.append(0)
    return tuple(out)

def _fetch(url, timeout=8):
    import urllib.request
    from providers import _urlopen as _proxy_urlopen
    req = urllib.request.Request(url, headers={"User-Agent": "photo-five"})
    with _proxy_urlopen(req, timeout=timeout) as r:
        return r.read()

def _source_label(base):
    return urlparse(base).hostname or base

def _self_update():
    if not _UPDATE_LOCK.acquire(blocking=False):
        return
    try:
        _self_update_locked()
    finally:
        _UPDATE_LOCK.release()

def _self_update_locked():
    try:
        local = open(os.path.join(ROOT, "VERSION")).read().strip()
    except Exception:
        local = "0"
    UPDATE_STATUS.update(state="checking",
                         msg="更新检查中…（当前 " + local + "）")
    # Query every source in parallel and take the newest: mirrors
    # lag, first-hit would miss updates; sequential 7x8s also made
    # a dead network look like "no detection at all".
    results = {}
    def _probe(base):
        try:
            v = _fetch(base + "VERSION?t=" + str(int(time.time())),
                       timeout=8).decode().strip()
            results[base] = v if v else None
        except Exception as e:
            results[base] = e
    ths = [threading.Thread(target=_probe, args=(b,), daemon=True)
           for b in UPDATE_BASES]
    [th.start() for th in ths]
    [th.join(timeout=10) for th in ths]
    detail = []
    remote, base_used = None, None
    for base in UPDATE_BASES:
        v = results.get(base)
        if isinstance(v, str) and v:
            detail.append(_source_label(base) + "=" + v)
            if remote is None or _ver_tuple(v) > _ver_tuple(remote):
                remote, base_used = v, base
        else:
            detail.append(_source_label(base) + "=不通")
    UPDATE_STATUS["sources"] = detail
    if not remote:
        UPDATE_STATUS.update(state="fail",
            msg="更新检查失败：所有更新源都连不上（当前 " + local
                + "；" + "，".join(detail) + "）")
        return
    if _ver_tuple(remote) <= _ver_tuple(local):
        UPDATE_STATUS.update(state="ok",
            msg="已是最新版 " + local + "（源上最高 " + remote + "）")
        return
    UPDATE_STATUS.update(state="downloading",
        msg="发现新版 " + remote + "，下载中…")
    # Whole set from ONE source + signed manifest gate before
    # anything is replaced. A source that cannot serve the full
    # verified set is abandoned as a whole.
    ordered = [base_used] + [b for b in UPDATE_BASES if b != base_used]
    staged = None
    for base in ordered:
        cand = {}
        for name in UPDATE_FILES + ["manifest.json"]:
            try:
                data = _fetch(base + name + "?t=" + str(int(time.time())),
                              timeout=20)
            except Exception:
                data = None
            if not data:
                cand = None
                break
            cand[name] = data
        if cand is None:
            continue
        if cand["VERSION"].decode("utf-8", "replace").strip() != remote:
            continue
        if not _manifest_ok(cand.pop("manifest.json"), cand, remote):
            continue  # unsigned / hash mismatch: reject whole set
        try:
            for name, data in cand.items():
                if name.endswith(".py"):
                    compile(data.decode("utf-8"), name, "exec")
        except Exception:
            continue
        staged = cand
        break
    if not staged:
        UPDATE_STATUS.update(state="fail",
            msg="新版 " + remote + " 下载/校验失败（无单一更新源能整套"
                "下齐并通过签名校验），仍用 " + local)
        return
    _order = [n for n in UPDATE_FILES if n != "VERSION"] + ["VERSION"]
    _backups = {}
    try:
        for name in _order:
            cur = os.path.join(ROOT, name)
            if os.path.exists(cur):
                with open(cur, "rb") as f:
                    _backups[name] = f.read()
        for name in _order:
            tmp = os.path.join(ROOT, name + ".upd")
            with open(tmp, "wb") as f:
                f.write(staged[name])
            os.replace(tmp, os.path.join(ROOT, name))
    except Exception as e:
        for name, data in _backups.items():
            try:
                tmp = os.path.join(ROOT, name + ".upd")
                with open(tmp, "wb") as f:
                    f.write(data)
                os.replace(tmp, os.path.join(ROOT, name))
            except Exception:
                pass
        UPDATE_STATUS.update(state="fail",
            msg="新版 " + remote + " 替换失败已回滚（" + repr(e)
                + "），仍用 " + local)
        return
    UPDATE_STATUS.update(state="done",
        msg="⚠ 新版 " + remote + " 已整套下载完成，必须关掉 exe "
            "再双击重启才生效（当前运行的仍是旧版 " + local + "）")

def _update_loop():
    # Startup check + every 10 min: a long-lived exe must still
    # notice new versions (the .19 complaint).
    while True:
        try:
            _self_update()
        except Exception:
            pass
        time.sleep(600)


# --- local-service request guard (Pickle seq1774 #1, .18) ---
# The service binds 127.0.0.1, but any web page the user opens
# can still POST cross-site to it (text/plain = no preflight).
# /api/proxy rewrites .env PHOTO_FIVE_PROXY, so a silent
# cross-site POST could redirect AGNES_API_KEY + uploaded
# images to an attacker proxy. Guard: Host must be loopback
# (also kills DNS-rebinding reads), Origin absent or same
# loopback origin, Sec-Fetch-Site absent/same-origin/none.
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _host_port_ok(value, server_port):
    """Host/Origin authority: loopback host, port absent or
    equal to the listening port."""
    if not value:
        return False
    try:
        u = urlparse("//" + value.strip())
        host, port = u.hostname, u.port
    except ValueError:
        return False
    if (host or "").lower() not in _LOOPBACK_HOSTS:
        return False
    return port is None or port == server_port


def _local_request_ok(headers, server_port):
    if not _host_port_ok(headers.get("Host", ""), server_port):
        return False
    origin = headers.get("Origin")
    if origin:
        u = urlparse(origin)
        if u.scheme != "http" or not _host_port_ok(u.netloc,
                                                   server_port):
            return False
    sfs = (headers.get("Sec-Fetch-Site") or "").strip().lower()
    if sfs and sfs not in ("same-origin", "none"):
        return False
    return True


def _valid_proxy(proxy):
    """'' (system) / 'none' (direct) / scheme://[user:pass@]host:port
    with port 1-65535, IPv6 literal allowed, no path/query/
    fragment/whitespace (newline would inject extra .env lines).
    Pickle seq1774 #5."""
    if proxy == "" or proxy.lower() == "none":
        return True
    if any(c.isspace() or ord(c) < 0x20 for c in proxy):
        return False
    try:
        u = urlparse(proxy)
        port = u.port
    except ValueError:
        return False
    if u.scheme.lower() not in ("http", "https", "socks5",
                                "socks5h"):
        return False
    if not u.hostname or port is None or not 1 <= port <= 65535:
        return False
    if u.path not in ("", "/") or u.query or u.fragment:
        return False
    return True


def _save_proxy_env(proxy, root=None):
    """Atomically rewrite PHOTO_FIVE_PROXY in .env (Pickle
    seq1774 #2): explicit UTF-8 (Windows GBK default would
    crash on Chinese comments), last line newline-terminated
    before appending (no glued lines), temp file in the same
    directory + os.replace, permissions preserved (0600 new)."""
    envp = os.path.join(root or ROOT, ".env")
    lines = []
    try:
        with open(envp, encoding="utf-8") as fh:
            lines = [ln for ln in fh
                     if not ln.startswith("PHOTO_FIVE_PROXY=")]
    except OSError:
        pass
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    if proxy:
        lines.append(f"PHOTO_FIVE_PROXY={proxy}\n")
    tmp = envp + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        os.chmod(tmp, os.stat(envp).st_mode & 0o777)
    except OSError:
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
    os.replace(tmp, envp)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not _local_request_ok(self.headers,
                                 self.server.server_address[1]):
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path
        if path == "/":
            try:
                _ver = open(os.path.join(ROOT, "VERSION")).read().strip()
            except Exception:
                _ver = "dev"
            body = PAGE.replace("__VERSION__", _ver).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/update":
            return self._json({**UPDATE_STATUS,
                               "proxy": _proxy_display(
                                   _resolve_proxy())})
        if path == "/api/connect-test":
            # Same endpoint config as the race itself (Pickle
            # seq1774 #3): AGNES_RELAY_BASE=none/custom honoured,
            # and a probe that outlives the join deadline is
            # reported as timeout, never silently dropped.
            from providers import (_tls_connect, agnes_bases,
                                   resolve_proxy)
            targets = []
            for base in agnes_bases():
                u = urlparse(base)
                if u.hostname:
                    targets.append((u.hostname, u.port or 443))
            results = [None] * len(targets)
            def _probe(i, h, p):
                t0 = time.monotonic()
                try:
                    sock = _tls_connect(h, p, 5, resolve_proxy(h))
                    sock.close()
                    results[i] = {"host": h, "ok": True,
                                  "ms": int((time.monotonic()-t0)*1000)}
                except Exception as e:
                    results[i] = {"host": h, "ok": False,
                                  "error": str(e)[:120]}
            ths = [threading.Thread(target=_probe, args=(i, h, p),
                                    daemon=True)
                   for i, (h, p) in enumerate(targets)]
            [th.start() for th in ths]
            deadline = time.monotonic() + 6
            for th in ths:
                th.join(max(0.0, deadline - time.monotonic()))
            for i, (h, p) in enumerate(targets):
                if results[i] is None:
                    results[i] = {"host": h, "ok": False,
                                  "error": "timeout"}
            return self._json({"results": results})
        if path == "/api/quota":
            import datetime
            qpath = os.path.join(JOBS_DIR, "quota.json")
            q = {}
            if os.path.exists(qpath):
                try:
                    q = json.load(open(qpath))
                except Exception:
                    q = {}
            today = datetime.date.today().isoformat()
            return self._json({"date": today, "used_today": q.get(today, {}),
                               "note": "free engines only; real cap is "
                                       "account-side (ModelScope 魔粒 / "
                                       "Cloudflare neurons); quota out = stop, "
                                       "never auto-switch to paid"})
        parts = path.strip("/").split("/")
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "jobs":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            if len(parts) == 3:
                return self._json(job.meta)
            if len(parts) == 4 and parts[3] == "download.zip":
                data = job.zip_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition",
                                 "attachment; filename=photo-five.zip")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if len(parts) == 5 and parts[3] == "slots" and parts[4].endswith(".jpg"):
                f = os.path.join(job.dir, "slot" + parts[4])
                # Serve only a valid current-round slot; a failed or
                # in-progress redraw must not show the old image
                # (Cue seq1355).
                try:
                    _n = int(parts[4][:-4])
                    _valid = 1 <= _n <= 5 and job.meta["slots"][_n - 1][
                        "status"] in ("done", "needs_review")
                except (ValueError, IndexError, KeyError):
                    _valid = False
                if not _valid or not os.path.exists(f):
                    return self._json({"error": "not ready"}, 404)
                data = open(f, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        # CSRF/DNS-rebinding guard for every POST (Pickle
        # seq1774 #1): cross-site pages get 403 before any
        # state change; the same-origin UI is unaffected.
        if not _local_request_ok(self.headers,
                                 self.server.server_address[1]):
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path
        parts = path.strip("/").split("/")
        if path == "/api/update-check":
            threading.Thread(target=_self_update, daemon=True).start()
            return self._json({"ok": True, "msg": "更新检查中…"})
        if path == "/api/proxy":
            # application/json only: a cross-site text/plain
            # form post (no preflight) is rejected even before
            # the Origin check above.
            ctype = (self.headers.get("Content-Type") or "")
            if ctype.split(";")[0].strip().lower() != \
                    "application/json":
                return self._json(
                    {"error": "Content-Type must be "
                              "application/json"}, 415)
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                return self._json({"error": "bad Content-Length"},
                                  400)
            if length <= 0 or length > 4096:
                return self._json({"error": "bad length"}, 400)
            try:
                payload = json.loads(self.rfile.read(length))
            except Exception:
                return self._json({"error": "bad json"}, 400)
            if not isinstance(payload, dict) or not isinstance(
                    payload.get("proxy", ""), str):
                return self._json({"error": "bad payload"}, 400)
            proxy = payload.get("proxy", "").strip()
            if not _valid_proxy(proxy):
                return self._json(
                    {"error": "代理格式不对，例 http://127.0.0.1:7890"},
                    400)
            _save_proxy_env(proxy)
            if proxy:
                os.environ["PHOTO_FIVE_PROXY"] = proxy
            else:
                os.environ.pop("PHOTO_FIVE_PROXY", None)
            try:
                from providers import AgnesProvider
                AgnesProvider._endpoint_cache = None
            except Exception:
                pass
            return self._json({"ok": True, "msg":
                               "代理已保存: " + (proxy or "系统代理")
                               + "，点测连通验证"})
        if path == "/api/jobs":
            try:
                length = int(self.headers.get("Content-Length", 0))
            except ValueError:
                return self._json({"error": "bad Content-Length"}, 400)
            if length <= 0 or length > 25 * 1024 * 1024:
                return self._json({"error": "upload size out of range"}, 413)
            raw = self.rfile.read(length)
            if not raw:
                return self._json({"error": "empty upload"}, 400)
            job_id = uuid.uuid4().hex[:12]
            from urllib.parse import parse_qs
            qs = parse_qs(urlparse(self.path).query)
            mode = qs.get("mode", ["locked"])[0]
            tier = qs.get("tier", ["quality"])[0]
            job = FusionJob(job_id, os.path.join(JOBS_DIR, job_id),
                            mode, speed_tier=tier)
            JOBS[job_id] = job
            try:
                job.prepare(raw)
            except Exception as e:
                return self._json({"error": f"prepare failed: {e}"}, 400)
            threading.Thread(target=job.run_all, daemon=True).start()
            return self._json(job.meta, 201)
        if len(parts) == 6 and parts[0] == "api" and parts[3] == "slots" \
                and parts[5] == "redraw":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            try:
                n = int(parts[4])
            except ValueError:
                return self._json({"error": "bad slot"}, 400)
            if not 1 <= n <= 5:
                return self._json({"error": "bad slot"}, 400)
            # Claim synchronously: double-click / second tab on a
            # running slot gets 409, not a competing thread
            # (Cue seq1367).
            if not job.start_redraw(n):
                return self._json(
                    {"ok": False, "slot": n,
                     "error": "slot already running"}, 409)
            return self._json({"ok": True, "slot": n})
        if len(parts) == 6 and parts[0] == "api" and parts[3] == "slots" \
                and parts[5] == "accept":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            try:
                n = int(parts[4])
            except ValueError:
                return self._json({"error": "bad slot"}, 400)
            if not 1 <= n <= 5:
                return self._json({"error": "bad slot"}, 400)
            slot = job.accept(n)
            return self._json({"ok": True, "slot": n,
                               "status": slot["status"]})
        if len(parts) == 4 and parts[0] == "api" and parts[3] == "cancel":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            job.cancel()
            return self._json({"ok": True, "cancelled": True})
        self._json({"error": "not found"}, 404)


def _ensure_cv2_env():
    """Service must run where cv2 exists (seq1457 P0): system
    python3 has no cv2, so composition/face gates would only
    report cv2_unavailable. If cv2 is missing here but the project
    venv has it, re-exec into the venv once."""
    if _cv2_available():
        import cv2
        return f"cv2 {cv2.__version__} ({sys.executable})"
    venv_py = os.path.join(ROOT, ".venv", "bin", "python")
    if (os.path.exists(venv_py)
            and os.path.abspath(sys.executable)
            != os.path.abspath(venv_py)
            and os.environ.get("PHOTO_FIVE_NO_REEXEC") != "1"):
        print(f"cv2 missing in {sys.executable}; re-exec into "
              f"{venv_py}", flush=True)
        os.execv(venv_py, [venv_py, os.path.abspath(__file__)]
                 + sys.argv[1:])
    return ("WARNING cv2 unavailable: composition/face gates will "
            "report inapplicable/skipped -> needs_review")


if __name__ == "__main__":
    _env_note = _ensure_cv2_env()
    if "--check-env" in sys.argv:
        print(_env_note)
        print("provider default:",
              os.environ.get("PHOTO_FIVE_PROVIDER", "agnes"))
        sys.exit(0 if _cv2_available() else 3)
    print(_env_note)
    # Warm the human-seg session in background so the first job
    # does not pay the ~12s model load before generating.
    threading.Thread(
        target=lambda: _human_seg_fraction(
            _Image.new("RGB", (64, 64))), daemon=True).start()
    threading.Thread(target=_update_loop, daemon=True).start()
    os.makedirs(JOBS_DIR, exist_ok=True)
    port = int(os.environ.get("PHOTO_FIVE_PORT", "8765"))
    print(f"photo-five on http://127.0.0.1:{port} "
          f"provider={os.environ.get('PHOTO_FIVE_PROVIDER', 'agnes(default)') }")
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
