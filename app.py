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
import math
import os
import random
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
_QUOTA_LOCK = threading.Lock()


def _bump_quota_file(name):
    """Per-attempt quota accounting (.35): every spawned
    generation attempt and every judge call bumps once, so the
    daily count matches real API spend (3-key race = 3, CF
    hedge = +1, thinking/fast/backup judge routes each +1),
    not one per slot. Best-effort, never raises."""
    try:
        import datetime as _dt
        os.makedirs(JOBS_DIR, exist_ok=True)
        qpath = os.path.join(JOBS_DIR, "quota.json")
        with _QUOTA_LOCK:
            try:
                q = json.load(open(qpath, encoding="utf-8"))
                if not isinstance(q, dict):
                    q = {}
            except Exception:
                q = {}
            today = _dt.date.today().isoformat()
            day = q.setdefault(today, {})
            if not isinstance(day, dict):
                day = q[today] = {}
            try:
                day[name] = int(day.get(name, 0)) + 1
            except Exception:
                day[name] = 1
            tmp = qpath + "." + uuid.uuid4().hex + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(q, fh)
            os.replace(tmp, qpath)
    except Exception as e:
        print(f"photo-five: quota bump failed {e!r}",
              file=sys.stderr)
_PROXY_LOCK = threading.Lock()
_RUNNING_VERSION = None
try:
    _RUNNING_VERSION = open(os.path.join(ROOT, 'VERSION')).read().strip()
except Exception:
    _RUNNING_VERSION = 'dev'

PAGE = """<!doctype html><html lang=zh><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>photo-five · 底图生成五张</title>
<style>body{font-family:system-ui;margin:24px;background:#111;color:#eee}
#drop{border:2px dashed #666;border-radius:12px;padding:36px;text-align:center;cursor:pointer}
#drop.over{border-color:#4da3ff;background:#1a2433}
body.over{outline:3px dashed #4da3ff;outline-offset:-10px}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));gap:14px;margin-top:18px}
.card{background:#1c1c1c;border-radius:10px;padding:10px;min-height:180px}
.card img{width:100%;border-radius:6px}
.st{color:#9ab;font-size:13px}button{margin-top:8px;padding:6px 14px;border-radius:6px;border:0;cursor:pointer}
.card img{cursor:zoom-in}#lb{display:none;position:fixed;inset:0;background:rgba(0,0,0,.92);z-index:9;text-align:center}#lb img{max-width:96vw;max-height:90vh;margin-top:3vh}#lb .cap{color:#ddd;margin-top:8px}
</style>
<h2>photo-five · 上传底图，生成五张 <span class=st>版本 __VERSION__</span> <span class=st id=upd></span> <button id=updCheck>立即检测更新</button> <button id=stopSvc>停止服务</button></h2>
<p class=st>生成图，非实拍。任意类型底图通用。合并模式：锁场景（建筑/招牌/主体/布局认得出、不重构图不发明）+ 五张换机位（左右/远近/高低角度各异）+ 五张天气明显不同且都不同于底图，整图联动重打光；人物按场景生成、东亚长相默认、可模糊、可一群人、无清晰正脸，融合自然不贴片；手机随手一拍的效果为准。</p>
<p>档位：
<label><input type=radio name=tier value=quality checked> 稳质档（默认，Agnes 三 key 齐发优先，Cloudflare 只兜底）</label>
<label><input type=radio name=tier value=fast> 最快档（Cloudflare 先发竞速，快但画质弱）</label></p>
<p class=st>自动闸常开（缩略图/正脸/饱和暗部等）：只提醒标 needs_review，不拦打包下载；觉得误报点「接受此图」或单张重抽。</p>
<p>场景判断：<label><input type=checkbox id=planToggle checked> 先看图判断室内/室外再生成（适合加什么/减什么，不乱加乱减；关掉退回规定五变体）</label></p>
<p id=planInfo style="color:#9d9"></p><p id=cleanWarn style="color:#fc9"></p>
<div id=drop>拖底图到页面任意位置，松手立刻生成五张；或点击选择底图<input type=file id=file accept="image/*" hidden></div>
<p><button id=zip disabled>打包下载五张 (zip)</button> <button id=copyDiag>一键复制诊断</button> <span class=st id=info></span></p>
<p class=st id=proxyInfo></p>
<p class=st>Agnes 连不上时：先点「测连通」看三条路（直连.com/.cn/中转）哪条通；中转是主人自用 Cloudflare Worker（默认进竞速，胜出时 Agnes key 与底图经该 Worker 转发，含此默认值的 exe 不要外传；AGNES_RELAY_BASE=none 可关）。有本地节点填这里（例 http://127.0.0.1:7890 或 socks5://127.0.0.1:1080，留空=系统代理，none=直连）：
<input id=proxyInput type=password size=34 placeholder="代理地址"> <button id=proxySave>保存代理</button> <button id=connTest>测连通</button> <span id=connResult></span></p>
<div class=grid id=grid></div><div id=lb onclick="if(event.target===this)closeLb()"><img id=lbImg><div class=cap id=lbCap></div></div>
<script>
let jobId=null,timer=null,lastFile=null,jobMode=null,baseInfo='',lastJob=null,lbIdx=0,uploadSeq=0,dragDepth=0,internalDrag=false,pollSeq=0,chkSeq=0;const esc=t=>String(t??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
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
window.addEventListener('drop',e=>{e.preventDefault();dragDepth=0;setOver(false);if(internalDrag){internalDrag=false;info.textContent='这是结果图，不用拖回页面；拖新底图进来生成下一组';return;}
 const fs=e.dataTransfer?[...e.dataTransfer.files]:[];
 if(!fs.length&&e.dataTransfer)for(const it of e.dataTransfer.items||[]){const g=it.kind==='file'?it.getAsFile():null;if(g)fs.push(g);}
 const f=fs.find(x=>!x.type||x.type.startsWith('image/'))||fs[0];
 if(f){if(fs.length>1)info.textContent='拖了'+fs.length+'个文件，只取第一张生成';upload(f);}else info.textContent='没识别到图片文件，再拖一次底图进来';});
file.onchange=()=>{const f=file.files[0];file.value='';upload(f);};
document.addEventListener('paste',e=>{if(/INPUT|TEXTAREA/.test((e.target||{}).tagName||''))return;const f=[...(e.clipboardData?e.clipboardData.files:[])].find(x=>x.type.startsWith('image/'));if(f)upload(f);});
async function chkUpd(){const seq=++chkSeq;try{const r=await fetch('/api/update');const d=await r.json().catch(()=>({}));
 if(seq!==chkSeq)return null;
 if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
 document.getElementById('upd').textContent=(d.msg||'')+((d.sources&&d.sources.length)?' ['+d.sources.join('，')+']':'');
 if(d.proxy)document.getElementById('proxyInfo').textContent='网络代理: '+d.proxy+'（PHOTO_FIVE_PROXY 可覆盖，none=直连）';
 if(d.state==='done'&&!window._updAlerted){window._updAlerted=d.msg;alert(d.msg);}
 return d;}catch(e){if(seq===chkSeq)document.getElementById('upd').textContent='更新状态读取失败: '+e.message;return null;}}
chkUpd();setInterval(chkUpd,5000);
document.getElementById('updCheck').onclick=async()=>{const btn=document.getElementById('updCheck'),el=document.getElementById('upd');
 if(btn.disabled)return;btn.disabled=true;const old=btn.textContent;const t0=Date.now();
 el.textContent='更新检测中… 0s（逐源探测，最多约6秒出结果）';
 const tick=setInterval(()=>{btn.textContent='检测中 '+Math.round((Date.now()-t0)/1000)+'s';},500);
 try{const r=await fetch('/api/update-check',{method:'POST'});const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
  if(d.busy)el.textContent=d.msg;
  const cid=d.check_id;const deadline=Date.now()+180000;
  while(Date.now()<deadline){await new Promise(res=>setTimeout(res,600));const s=await chkUpd();
   if(s&&(!cid||s.check_id===cid)&&['ok','fail','done'].includes(s.state))break;
   if(s&&s.state==='downloading')el.textContent=s.msg+'（已 '+Math.round((Date.now()-t0)/1000)+'s）';}
  if(Date.now()>=deadline)el.textContent='更新检测超时（后台仍在进行，状态会自动刷新）';
 }catch(e){el.textContent='更新检测失败: '+e.message+'（点按钮可重试）';}
 finally{clearInterval(tick);btn.disabled=false;btn.textContent=old;chkUpd();}};
async function upload(f){if(!f)return;
 if(f.type&&!f.type.startsWith('image/')){info.textContent='这不是图片文件，拖一张底图进来';return;}
 if(f.size>25*1024*1024){info.textContent='底图超过25MB，先压缩再拖';return;}
 lastFile=f;const seq=++uploadSeq;closeLb();
 if(jobId)fetch('/api/jobs/'+jobId+'/cancel',{method:'POST'}).catch(()=>{});
 // Immediate visible reaction + drop the old round at once, so a
 // second base image never looks ignored and stale polls cannot
 // repaint the previous five over the new round.
 clearInterval(timer);jobId=null;lastJob=null;document.getElementById('zip').disabled=true;
 document.getElementById('cleanWarn').textContent='';document.getElementById('planInfo').textContent='场景判断中…';
 info.textContent='已识别新底图「'+(f.name||'粘贴的图片')+'」，正在生成五张…';
 document.getElementById('grid').innerHTML=[1,2,3,4,5].map(n=>'<div class=card><div class=st>#'+n+' · 生成中…</div></div>').join('');
 window.scrollTo({top:0,behavior:'smooth'});
 try{
  const tier=document.querySelector('input[name=tier]:checked').value;
  const plan=document.getElementById('planToggle').checked?'on':'off';
  const r=await fetch('/api/jobs?tier='+tier+'&plan='+plan,{method:'POST',body:await f.arrayBuffer(),
    headers:{'Content-Type':f.type||'application/octet-stream'}});
  const j=await r.json().catch(()=>({}));
  if(seq!==uploadSeq)return;
  if(!r.ok||!j.job_id)throw new Error(j.error||('HTTP '+r.status));
  jobId=j.job_id;try{localStorage.setItem('pfJobId',jobId);}catch(e){} jobMode='merged'; baseInfo='通道: '+j.provider_label+' · 档位:'+(tier==='fast'?'最快档(CF优先)':'稳质档(Agnes优先)')+' · 模式:合并（锁场景+换机位+换天气） · 底图:'+(f.name||'粘贴的图片'); info.textContent=baseInfo+' · 生成中…';
  render(j); timer=setInterval(poll,2000);poll();
 }catch(err){if(seq===uploadSeq){info.textContent='这张底图没启动成功：'+err.message+'，再拖一次即可';document.getElementById('grid').innerHTML='<div class=card><div class=st>启动失败，再拖一次底图</div></div>';}}}
async function poll(){const id=jobId;if(!id)return;const seq=++pollSeq;
 try{const r=await fetch('/api/jobs/'+id);const j=await r.json().catch(()=>({}));
  if(id!==jobId||seq!==pollSeq)return;
  if(r.status===404){clearInterval(timer);jobId=null;try{localStorage.removeItem('pfJobId');}catch(e){}info.textContent='旧任务已不存在（软件重启过），拖一张底图开始';return;}
  if(!r.ok)throw new Error('HTTP '+r.status+' '+(j.error||''));
  render(j);
  if(j.gates_status==='complete'&&j.slots.every(s=>['done','failed','needs_review','cancelled'].includes(s.status))){clearInterval(timer);
   document.getElementById('info').textContent=baseInfo+' · 首张 '+(j.first_image_ms||'-')+'ms · 五张 '+(j.total_5_ms||'-')+'ms';}
 }catch(e){if(id===jobId&&seq===pollSeq)info.textContent='进度读取失败: '+e.message+'（自动重试中）';}}
function render(j){lastJob=j;const _p=j.plan||{};const _pi=document.getElementById('planInfo');
 if(_p.status==='ok')_pi.textContent='场景判断: '+(_p.env==='indoor'?'室内':_p.env==='outdoor'?'室外':'半室外')+' · '+(_p.scene||'')+' · 光线:'+(_p.light||'')+' · 适合加:'+((_p.add_ok||[]).join('、')||'无')+' · 适合减:'+((_p.remove_ok||[]).join('、')||'原人/杂物')+' · 禁止:'+((_p.forbid||[]).join('、')||'乱改结构')+' · 可站:'+((_p.stand_zones&&_p.stand_zones.length)?_p.stand_zones.map(z=>z.element+(z.floor!==undefined&&z.floor!==1?'·'+(z.floor<=0?'B'+(1-z.floor):z.floor)+'楼':'')+'('+(z.actions||[]).join('/')+')').join('、'):'无可站区·只加物/光线')+(_p.weathers&&_p.weathers.length?' · 天气:'+(_p.base_weather||'?')+'→'+_p.weathers.join('/'):'')+'（'+(_p.model||'')+' '+((_p.ms||0)/1000).toFixed(1)+'s）';
 else if(_p.status==='fallback')_pi.textContent='场景判断未成（'+(_p.note||'超时')+'），已退回规定五变体';
 else if(_p.status==='off')_pi.textContent='场景判断已关，规定五变体';
 else _pi.textContent='场景判断中…';const _n=j.slots.filter(s=>['done','needs_review'].includes(s.status)).length;const _z=document.getElementById('zip');_z.disabled=!_n;_z.textContent='打包下载（已完成 '+_n+'/5）';document.getElementById('cleanWarn').textContent=j.clean_base_needs_review?('底图原人未清净/未验（'+(j.clean_base||'')+'）：五张全部标 needs_review，人工看过再接受；打包不拦。'):'';const g=document.getElementById('grid');g.innerHTML='';
 j.slots.forEach(s=>{const c=document.createElement('div');c.className='card';
  c.innerHTML='<div class=st>#'+esc(s.slot_id)+' '+esc(s.depth_layer)+' · '+esc(s.subject_type)+'/'+esc(s.pose_or_state)+' · '+esc(s.status)+
   (s.status==='running'&&s.started_at_ms?' · <span class=live data-t="'+esc(s.started_at_ms)+'">'+((Date.now()-s.started_at_ms)/1000).toFixed(1)+'s</span> · '+esc(s.stage||'生成中'):(s.elapsed_ms?' · '+(s.elapsed_ms/1000).toFixed(1)+'s':''))+(s.variant_label?' · 变体:'+esc(s.variant_label):'')+
   (s.face_gate?' · 正脸闸:'+esc(s.face_gate):'')+(s.visual_gate?' · 视觉复核:'+esc(s.visual_gate==='unverified'?'未验':s.visual_gate):'')+
   (s.outside_max_diff!==undefined?' · mask外diff:'+esc(s.outside_max_diff):'')+'</div>'+
   (['done','needs_review'].includes(s.status)?'<img title="点击放大" alt="slot'+esc(s.slot_id)+'" onerror="this.remove()" onclick="openLb('+s.slot_id+')" src="/api/jobs/'+encodeURIComponent(jobId)+'/slots/'+s.slot_id+'.jpg?v='+(s.redraw_count||0)+'-'+(s.elapsed_ms||0)+'">':'')+
   (s.gate_fails&&s.gate_fails.length?'<div class=st>闸:'+esc(s.gate_fails.join(','))+'</div>':'')+
  (s.manual_checklist?'<div class=st>人工核对(' + esc(s.manual_checklist_status||'pending') + '):'+esc(s.manual_checklist.join('/'))+'</div>':'')+
   (s.diag?'<div class=st>诊断: '+esc(s.diag.provider||'')+' '+(esc(s.diag.endpoint||''))+' connect='+(s.diag.connect_ms??'-')+'ms gen='+(s.diag.gen_ms??'-')+'ms out='+esc(JSON.stringify(s.diag.out||''))+' proxy='+esc(s.diag.proxy||'')+'</div>':'')+
   (s.thumbnail_flag?'<div class=st>'+esc(s.thumbnail_flag)+'</div>':'')+
   (s.fail_reason?'<div class=st>'+esc(s.fail_reason)+'</div>':'')+
   '<br><button '+(s.status==='running'?'disabled ':'')+'onclick="redraw('+s.slot_id+')">单张重抽</button>'+
   (s.status==='needs_review'?' <button onclick="acceptSlot('+s.slot_id+')">接受此图</button>':'')+
   (s.prev_available?' <button onclick="restoreSlot('+s.slot_id+')">恢复上一张</button>':'');
  g.appendChild(c);});}
document.querySelectorAll('input[name=tier]').forEach(r=>r.onchange=()=>{const t=document.querySelector('input[name=tier]:checked').value;info.textContent='已选档位：'+(t==='fast'?'最快档（CF优先）':'稳质档（Agnes优先）')+'，下次生成生效';});
function lbSlots(){return lastJob?lastJob.slots.filter(s=>['done','needs_review'].includes(s.status)).map(s=>s.slot_id):[]}
function openLb(n){const a=lbSlots();lbIdx=Math.max(0,a.indexOf(n));showLb();}
function showLb(){const a=lbSlots();if(!a.length){closeLb();return;}lbIdx=Math.max(0,Math.min(lbIdx,a.length-1));const n=a[lbIdx];document.getElementById('lbImg').src='/api/jobs/'+jobId+'/slots/'+n+'.jpg?t='+Date.now();document.getElementById('lbCap').textContent='第'+(lbIdx+1)+'张（槽#'+n+'）/ 共'+a.length+'张'+' · ←/→切换 · Esc关闭';document.getElementById('lb').style.display='block';}
function closeLb(){document.getElementById('lb').style.display='none';}
document.addEventListener('keydown',e=>{if(document.getElementById('lb').style.display!=='block')return;const a=lbSlots();if(e.key==='Escape')closeLb();else if(!a.length)return;else if(e.key==='ArrowRight'){lbIdx=(lbIdx+1)%a.length;showLb();}else if(e.key==='ArrowLeft'){lbIdx=(lbIdx-1+a.length)%a.length;showLb();}});
setInterval(()=>document.querySelectorAll('.live').forEach(el=>el.textContent=((Date.now()-+el.dataset.t)/1000).toFixed(1)+'s'),500);
async function redraw(n){const id=jobId;info.textContent='#'+n+' 单张重抽中…';
 try{const r=await fetch('/api/jobs/'+id+'/slots/'+n+'/redraw',{method:'POST'});
  const d=await r.json().catch(()=>({}));
  if(id!==jobId)return;
  if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
  clearInterval(timer);timer=setInterval(poll,2000);poll();
 }catch(e){if(id===jobId)info.textContent='#'+n+' 重抽没启动: '+e.message;}}
async function acceptSlot(n){const id=jobId;info.textContent='#'+n+' 接受处理中…';
 try{const r=await fetch('/api/jobs/'+id+'/slots/'+n+'/accept',{method:'POST'});
  const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
  if(id!==jobId)return;info.textContent='#'+n+' 已接受（'+(d.status||'')+'）';poll();
 }catch(e){if(id===jobId)info.textContent='#'+n+' 接受失败: '+e.message;}}
document.getElementById('zip').onclick=async()=>{if(!jobId){info.textContent='还没有可打包的结果，先拖底图生成';return;}
 info.textContent='打包下载中…';
 try{const r=await fetch('/api/jobs/'+jobId+'/download.zip');
  if(!r.ok){const d=await r.json().catch(()=>({}));throw new Error('HTTP '+r.status+' '+(d.error||''));}
  const b=await r.blob();const a=document.createElement('a');
  a.href=URL.createObjectURL(b);a.download='photo-five.zip';a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),5000);
  info.textContent='打包下载完成（'+Math.round(b.size/1024)+'KB）';
 }catch(e){info.textContent='打包下载失败: '+e.message;}};
document.getElementById('copyDiag').onclick=async()=>{const j=lastJob;let t='photo-five 诊断\\n版本: '+document.querySelector('h2 .st').textContent+'\\n代理: '+document.getElementById('proxyInfo').textContent+'\\n更新: '+document.getElementById('upd').textContent+'\\n';
 if(j){const _pl=j.plan||{};t+='job='+j.job_id+' mode='+j.mode+' base='+JSON.stringify(j.base_size||'')+' clean='+(j.clean_base||'')+' base_weather='+(_pl.base_weather||'-')+' weathers='+JSON.stringify(_pl.weathers||[])+'\\n';
  j.slots.forEach(s=>{const _vc=(s.visual_gate_detail&&s.visual_gate_detail.checks)||{};const _bad=Object.keys(_vc).filter(k=>['fail','uncertain'].includes(_vc[k].result)).map(k=>k+'='+_vc[k].result+':'+(_vc[k].evidence||''));t+='#'+s.slot_id+' '+s.status+' provider='+(s.provider||'-')+' weather='+(s.weather||'-')+' elapsed_ms='+(s.elapsed_ms??'-')+' gate_fails='+JSON.stringify(s.gate_fails||[])+' visual_gate='+(s.visual_gate||'-')+' visual_bad='+JSON.stringify(_bad)+' face_gate='+(s.face_gate||'-')+' visual_ms='+(s.visual_ms??'-')+' base_thumb_diff='+(s.base_thumb_diff??'-')+' diag='+JSON.stringify(s.diag||null)+' attempts='+JSON.stringify(s.attempts||[])+' fail='+(s.fail_reason||'')+'\\n';});}
 try{await navigator.clipboard.writeText(t);info.textContent='诊断已复制，粘贴发回来即可';}
 catch(e){const ta=document.createElement('textarea');ta.value=t;document.body.appendChild(ta);ta.select();let ok=false;try{ok=document.execCommand('copy');}catch(_){}ta.remove();info.textContent=ok?'诊断已复制（兼容模式）':'复制失败，诊断文本：'+t;}};
document.getElementById('proxySave').onclick=async()=>{const btn=document.getElementById('proxySave'),el=document.getElementById('connResult');
 if(btn.disabled)return;btn.disabled=true;el.textContent='保存代理中…';
 try{const v=document.getElementById('proxyInput').value.trim();
  const r=await fetch('/api/proxy',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({proxy:v})});
  const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
  el.textContent=d.msg||'已保存';document.getElementById('proxyInput').value='';chkUpd();
 }catch(e){el.textContent='保存代理失败: '+e.message;}finally{btn.disabled=false;}};
document.getElementById('connTest').onclick=async()=>{const btn=document.getElementById('connTest'),el=document.getElementById('connResult');
 if(btn.disabled)return;btn.disabled=true;const old=btn.textContent;const t0=Date.now();
 el.textContent='测连通中… 0s（三条路并行探，最多约6秒）';
 const tick=setInterval(()=>{btn.textContent='测连通 '+Math.round((Date.now()-t0)/1000)+'s';},500);
 try{const r=await fetch('/api/connect-test',{method:'POST'});const d=await r.json().catch(()=>({}));
  if(!r.ok)throw new Error('HTTP '+r.status+' '+(d.error||''));
  el.textContent=d.results.map(x=>x.host+': '+(x.ok?('通 '+x.ms+'ms'):('不通（'+(x.error||'未知')+'）'))).join(' · ');
 }catch(e){el.textContent='测连通失败: '+e.message;}
 finally{clearInterval(tick);btn.disabled=false;btn.textContent=old;}};
document.getElementById('proxyInput').addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('proxySave').click();});
try{const _saved=localStorage.getItem('pfJobId');if(_saved){jobId=_saved;baseInfo='已恢复上一组';timer=setInterval(poll,2000);poll();}}catch(e){}
document.getElementById('stopSvc').onclick=async()=>{if(!confirm('停止 photo-five 服务？再双击 exe 重启'))return;try{await fetch('/api/stop',{method:'POST'});}catch(e){}document.body.innerHTML='<h2>服务已停止，再双击 exe 重启</h2>';};
async function restoreSlot(n){try{const r=await fetch('/api/jobs/'+jobId+'/slots/'+n+'/restore',{method:'POST'});const d=await r.json().catch(()=>({}));if(!r.ok)throw new Error(d.error||('HTTP '+r.status));info.textContent='#'+n+' 已恢复上一张';poll();}catch(e){info.textContent='恢复失败: '+e.message;}}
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


def _people_count_fails(intended, detr):
    """DETR count vs intended -> gate fail strings (.56,
    Pickle seq1981). Moderate excess keeps the .55 redraw
    path (people_count, in _doomed). An implausibly high
    count (detr=32 on an empty slot, plaza/mountain/night
    v55) is suspected DETR false positives on texture/
    signs -- mark needs_review only (people_count_suspect,
    NOT in _doomed, never redraws on a suspect number).
    intended>0 keeps the +2 slack; detr=0 with people
    intended marks people_missing (needs_review only --
    DETR also misses small/back-view figures, so no redraw
    on a zero either)."""
    if detr is None:
        return []
    if intended > 0 and detr == 0:
        return [f"people_missing:detr=0 intended={intended}"]
    excess = detr - intended
    if detr >= 16 and excess > 10:
        return [f"people_count_suspect:detr={detr} "
                f"intended={intended}"]
    if (intended == 0 and detr >= 1) or \
            (intended > 0 and detr > intended + 2):
        return [f"people_count:detr={detr} "
                f"intended={intended}"]
    return []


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
    ("换姿态", " REDRAW VARIANT: change pose/state/orientation and clothing/object colour versus a typical first attempt, but keep the subject on the SAME existing support surface/zone as planned; never move to another surface, water, or an invented structure; keep the same weather and all locked-scene rules."),
    ("换远近", " REDRAW VARIANT: nearer or farther ALONG THE SAME existing support surface/zone only (mid/far ground, never extreme foreground, never onto water or an invented structure), different pose and colour, keep the same weather and all locked-scene rules."),
    ("换细节", " REDRAW VARIANT: different subject count or object choice that still fits the scene and the SAME planned support surface/zone, different pose/colour, keep the same weather and all locked-scene rules; never invent structures."),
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


def _race_first(fns, max_wait=45.0, delays=None, cancel_event=None):
    """Fire fns concurrently (optional per-fn start delays for
    429-staggering, Pickle seq1794), first success wins
    (.16 clean 3-key race). Losers are daemon threads, abandoned
    (their quota is spent -- explicit trade, free tier).
    All fail -> prefer a 429 error, else first error.
    cancel_event set -> raise TimeoutError promptly instead of
    waiting out max_wait."""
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
    delays = delays or [0.0] * len(fns)
    def _delayed(fn, delay):
        if delay > 0:
            # Stagger: skip firing if a sibling already won or
            # the job was cancelled during the delay (429 relief).
            end = time.monotonic() + delay
            while time.monotonic() < end:
                with cond:
                    if results:
                        alive[0] -= 1
                        cond.notify_all()
                        return
                if cancel_event is not None and cancel_event.is_set():
                    break
                time.sleep(0.05)
            with cond:
                if results:
                    alive[0] -= 1
                    cond.notify_all()
                    return
            if cancel_event is not None and cancel_event.is_set():
                with cond:
                    alive[0] -= 1
                    cond.notify_all()
                return
        _w(fn)
    for fn, delay in zip(fns, delays):
        threading.Thread(target=_delayed, args=(fn, delay),
                         daemon=True).start()
    deadline = time.monotonic() + max_wait
    with cond:
        while not results and alive[0] > 0:
            if cancel_event is not None and cancel_event.is_set():
                break
            left = deadline - time.monotonic()
            if left <= 0:
                break
            cond.wait(min(left, 0.2))
        if results:
            return results[0]
        if errors and alive[0] == 0:
            for e in errors:
                if _is_429(e):
                    raise e
            raise errors[0]
    raise TimeoutError(f"race exceeded {max_wait}s")


# --- scene planner (.23, owner 2026-12-26: indoor bases were being
# forced through the fixed outdoor weather variants and given a
# sky; judge the scene first, add/remove only what fits, five
# shots never cookie-cutter). A vision model looks at the base
# and returns structured judgement + five bespoke slot sentences.
# Runs parallel with clean/DETR; slots wait at most PLAN_WAIT_S,
# timeout/failure falls back to the fixed five variants and never
# blocks generation. Model: Agnes chat vision on the SAME keys /
# .cn-reachable endpoint as image gen.
# .33 free-strongest judge combo (measured 2026-12-26 on 7 hard
# bases): agnes-3.0-flash thinking (budget_tokens=2048) +
# temperature 0.2 + image long side 1280 + max_tokens 8192 +
# stream judged env 7/7 (previous combo 6/7), median 14.7s,
# cap ~21s; the same call WITHOUT the thinking extra is the
# fast variant (~5.6s, no reasoning_content). Design: t0 dual
# .34 owner: thinking ONLY -- fast no longer dual-fires, it
# is a delayed fallback (error -> immediate, hang -> at
# PLAN_FAST_DELAY_S). Thinking valid within
# the 22s window always wins. Fast valid first is HELD, not used
# at once: wait for thinking until the soft deadline (20s from
# t0 -- median is 14.7s so most thinking returns well before
# it; 20s still catches the ~21s tail, verified 2026-12-26
# when a 16s soft cut a slow atrium thinking and the held fast
# judged semi) or fast_arrival+2s if fast arrived after the
# soft deadline, capped at 22s. Typical plan time = thinking
# arrival (~15s, parallel with clean/DETR); the full window is
# only spent when thinking hangs/fails silently.
# Thinking error -> held fast used immediately. Both primaries
# error -> backup fires at once; otherwise the backup only
# fires at +6s if nothing valid yet. agnes-2.5-flash stays as
# that delayed backup ONLY: older generation, retirement risk
# (may be withdrawn / degraded without notice), never primary.
def _env_float(name, default, lo, hi):
    try:
        return max(lo, min(float(os.environ.get(name, default)), hi))
    except Exception:
        return float(default)


PLAN_WAIT_S = _env_float("PHOTO_FIVE_PLAN_WAIT_S", 26, 8, 60)
PLAN_THINK_SOFT_S = _env_float(
    "PHOTO_FIVE_PLAN_THINK_SOFT_S", 21, 4, 58)
# .34 owner: thinking only. Fast is NOT dual-fired; it fires
# only if thinking errored (immediately) or produced nothing
# by this delay (hang), leaving room for its ~5.6s call plus
# the 2s thinking grace inside the 26s window.
PLAN_FAST_DELAY_S = _env_float(
    "PHOTO_FIVE_PLAN_FAST_DELAY_S", 17, 4, 50)
PLAN_MODELS = [m.strip() for m in os.environ.get(
    "PHOTO_FIVE_PLAN_MODELS",
    "agnes-3.0-flash,agnes-2.5-flash").split(",") if m.strip()]
JUDGE_THINK_EXTRA = {"thinking": {"type": "enabled",
                                  "budget_tokens": 2048}}
JUDGE_MAX_SIDE = 1280
JUDGE_MAX_TOKENS = 8192


def _judge_extra(model):
    """Thinking extra only for the measured model; an unknown /
    older model gets a plain call rather than an untested field
    (presence of the thinking key is what switches reasoning
    on -- verified 2026-12-26: no extra = 0 reasoning chars)."""
    if model == "agnes-3.0-flash":
        return dict(JUDGE_THINK_EXTRA)
    return None


def _race_judge(routes, max_wait, soft_wait, cancel_event=None):
    """Preferred-result race for judge calls (.33).

    routes: [{fn, prio, delay, label}] prio 0=thinking
    (preferred), 1=fast, 2=delayed backup. Thinking valid ->
    return at once. Fallback valid first -> held until thinking
    resolves, soft_wait from t0, or fallback+2s (later of the
    two), capped at max_wait. Delayed routes (backup / other
    base) skip firing if any valid result is already held, and
    fire early if every prio<2 route already errored.
    Returns (result, label); raises on all-fail / timeout /
    cancel. Losers are daemon threads, abandoned."""
    t0 = time.monotonic()
    deadline = t0 + max_wait
    soft_deadline = t0 + min(soft_wait, max_wait)
    cond = threading.Condition()
    results = {}   # prio -> (t_arrival, result, label)
    errors = []
    done = set()   # route indexes finished (ok or error)
    # .35 (Pickle seq1837): `primary` was dead -- the early-fire
    # check below recomputed lower routes incl. delayed ones, so
    # a delayed alt-base could still hold the backup. Track
    # started routes: a delayed route only blocks a worse route
    # once it has actually fired.
    started = set()

    def _w(i, fn):
        with cond:
            started.add(i)
        try:
            r = fn()
            with cond:
                results.setdefault(
                    routes[i]["prio"],
                    (time.monotonic(), r, routes[i]["label"]))
        except Exception as e:  # noqa: BLE001
            with cond:
                errors.append(e)
        finally:
            with cond:
                done.add(i)
                cond.notify_all()

    def _delayed(i, fn, delay):
        end = time.monotonic() + delay
        while time.monotonic() < end:
            with cond:
                if results:
                    done.add(i)
                    cond.notify_all()
                    return
                lower = [j for j, r in enumerate(routes)
                         if r["prio"] < routes[i]["prio"]
                         and (not r.get("delay") or j in started)]
                if lower and all(j in done for j in lower):
                    break  # every better route errored: fire now
            if cancel_event is not None and cancel_event.is_set():
                with cond:
                    done.add(i)
                    cond.notify_all()
                return
            time.sleep(0.05)
        with cond:
            if results or (cancel_event is not None
                           and cancel_event.is_set()):
                done.add(i)
                cond.notify_all()
                return
        _w(i, fn)

    for i, r in enumerate(routes):
        target = _delayed if r.get("delay") else _w
        args = (i, r["fn"], r["delay"]) if r.get("delay") \
            else (i, r["fn"])
        threading.Thread(target=target, args=args,
                         daemon=True).start()
    with cond:
        while True:
            if 0 in results:
                return results[0][1], results[0][2]
            if cancel_event is not None and cancel_event.is_set():
                raise TimeoutError("judge race cancelled")
            fallback = results.get(1) or results.get(2)
            thinking_done = any(
                routes[i]["prio"] == 0 and i in done
                for i in range(len(routes)))
            if fallback and thinking_done:
                return fallback[1], fallback[2]
            now = time.monotonic()
            if fallback:
                # Fast before soft deadline: wait to soft.
                # Fast after it (thinking also slow): short
                # 2s grace only, capped at the hard window.
                wait_until = soft_deadline \
                    if fallback[0] <= soft_deadline else min(
                        deadline, fallback[0] + 2.0)
                if now >= wait_until:
                    return fallback[1], fallback[2]
            if len(done) >= len(routes):
                if fallback:
                    return fallback[1], fallback[2]
                for e in errors:
                    if _is_429(e):
                        raise e
                if errors:
                    raise errors[0]
                raise TimeoutError("judge race: no route ran")
            if now >= deadline:
                if fallback:
                    return fallback[1], fallback[2]
                raise TimeoutError(
                    f"judge race exceeded {max_wait}s")
            cond.wait(0.05)
PLAN_FN = None  # injectable for tests: fn(img)->plan dict|None


# .36 owner: people were the same templates every group (lone
# back-view with backpack / adult holding child's hand) and the
# whole frame looked AI. Persona pool sampled per plan/job, five
# slots distinct, those two templates banned as defaults.
# (text, envs, person_count, compatible actions) -- .37 Pickle
# seq1848: pool split indoor/outdoor (no stroller/rider/dog/
# bicycle/skateboard indoors) and filtered by slot count/action
# so a sit slot never gets a walking persona, count=1 never a
# couple, etc.
_PERSONAS = [
    ("an elderly man in a flat cap and loose jacket strolling slowly, hands behind his back", ("outdoor", "semi"), 1, ("walk", "stand")),
    ("a middle-aged woman in a floral blouse carrying a cloth shopping bag, mid-stride", ("indoor", "outdoor", "semi"), 1, ("walk",)),
    ("a university student in a hoodie holding a book, glancing sideways", ("indoor", "outdoor", "semi"), 1, ("stand", "walk")),
    ("a young man in a denim jacket pushing a bicycle beside him", ("outdoor",), 1, ("walk",)),
    ("a woman in a long coat raising her phone to photograph the scene", ("indoor", "outdoor", "semi"), 1, ("stand",)),
    ("an older couple walking arm in arm at an easy pace", ("indoor", "outdoor", "semi"), 2, ("walk", "stand")),
    ("a delivery rider in a helmet resting beside his scooter, checking his phone", ("outdoor",), 1, ("stand",)),
    ("a grandmother with a small shopping trolley pausing to look around", ("indoor", "outdoor", "semi"), 1, ("stand", "walk")),
    ("a man in a work shirt carrying a thermos, walking with a slight stoop", ("indoor", "outdoor", "semi"), 1, ("walk",)),
    ("two friends in casual sportswear chatting as they walk, one gesturing", ("indoor", "outdoor", "semi"), 2, ("walk", "stand")),
    ("a woman in a sun hat walking a small leashed dog", ("outdoor",), 1, ("walk", "stand")),
    ("a teenager in a tracksuit with a skateboard under one arm", ("outdoor", "semi"), 1, ("stand", "walk")),
    ("an office worker in a blazer holding a coffee cup, hurrying past", ("indoor", "outdoor", "semi"), 1, ("walk",)),
    ("a stocky man in a polo shirt fanning himself with a folded newspaper", ("indoor", "outdoor", "semi"), 1, ("stand",)),
    ("a young woman in a knit sweater sitting sideways, legs crossed, looking away", ("indoor", "outdoor", "semi"), 1, ("sit",)),
    ("a retired man in a vest doing slow morning stretches", ("outdoor", "semi"), 1, ("stand",)),
    ("a mother in a cardigan pushing an empty stroller, looking at shopfronts", ("outdoor", "semi"), 1, ("walk", "stand")),
    ("a man in a rain jacket with an umbrella hooked over his wrist", ("outdoor",), 1, ("walk", "stand")),
    ("a woman in a cardigan holding a shopping basket, browsing slowly", ("indoor", "semi"), 1, ("walk", "stand")),
    ("a man in a sweater sitting with a cup, looking sideways", ("indoor", "semi"), 1, ("sit",)),
    ("two colleagues in shirts standing and talking quietly, one holding a folder", ("indoor", "semi"), 2, ("stand",)),
    ("an elderly woman sitting with a cloth bag on her lap", ("indoor", "outdoor", "semi"), 1, ("sit",)),
    ("a young man leaning casually with arms folded, looking away", ("indoor", "outdoor", "semi"), 1, ("lean", "stand")),
    ("a woman in a blouse leaning on one elbow, chin resting on her hand", ("indoor", "semi"), 1, ("lean", "sit")),
]
_PERSONA_POOL = [p[0] for p in _PERSONAS]


def _pick_persona(env, count, action, used):
    """Persona matching env + exact count + action, unused first.
    Indoor ban is hard; action relaxes before env ever does."""
    rng = random.SystemRandom()
    tiers = [
        [p for p in _PERSONAS if env in p[1] and p[2] == count
         and action in p[3]],
        [p for p in _PERSONAS if env in p[1] and p[2] == count],
        [p for p in _PERSONAS if env in p[1]],
    ]
    for tier in tiers:
        if not tier:
            continue
        fresh = [p[0] for p in tier if p[0] not in used]
        # Tier exhausted: reuse inside the tier rather than
        # relaxing count/action (seq1848 conflict returns).
        pick = rng.choice(fresh or [p[0] for p in tier])
        used.add(pick)
        return pick
    generic = {  # env-safe fallback, never outdoor-only props
        "sit": "one ordinary person sitting naturally, looking away",
        "lean": "one ordinary person leaning naturally, looking away",
        "walk": "one ordinary person walking naturally, mid-stride",
    }.get(action, "one ordinary person standing naturally, looking away")
    if count >= 2:
        generic = generic.replace("one ordinary person",
                                  f"{count} ordinary people", 1)
    used.add(generic)
    return generic
# .49 phone-snapshot finish (owner 2026-12-29 seq1911/1912,
# Cue/Pickle seq1913/1914 fused): generation prompt speaks
# phone-ISP, not AI-art. Deep depth of field (phones keep
# almost everything in focus -- creamy bokeh is the giveaway),
# honest exposure (highlights roll off, never blown into
# HDR candy; shadows keep a little real sensor noise instead
# of lifted-clean), no HDR glow / cinematic light / beauty
# smoothing / plastic skin. Lens feel adapts to the scene
# instead of one hard-coded focal length: indoor/close work
# must not get wide-angle distortion, outdoor may carry the
# slight wide feel of a phone main camera.
_ANTI_AI_BASE = (
    " REAL PHONE SNAPSHOT, NOT AI ART: candid unposed moment "
    "as a phone camera's own processing would render it -- "
    "deep depth of field, foreground to background essentially "
    "all in focus, NO creamy bokeh or portrait-mode blur; "
    "honest phone exposure: highlights roll off naturally and "
    "never blow out into HDR candy, shadows stay a little "
    "dark with faint real sensor noise, never lifted clean; "
    "muted true-to-life colours, never oversaturated, no HDR "
    "glow, no cinematic lighting or poster grade, no beauty "
    "filter, no skin smoothing, no plastic/waxy skin, no "
    "over-sharpened edges; natural imperfect framing, slight "
    "phone grain and mild JPEG softness; real fabric wrinkles "
    "and creases, ordinary worn clothing, natural skin "
    "texture with pores, flyaway hair, light and shadow "
    "exactly as a phone camera would record them. "
    # .50 anti-cinematic (owner 2026-12-29 17:30): kill the
    # film look explicitly, name the phone-auto traits that
    # replace it.
    "ABSOLUTELY NO cinematic look: no cinematic colour "
    "grade, no teal-and-orange grade, no anamorphic flare, "
    "no dramatic rim light, no shallow depth of field, no "
    "portrait bokeh, no moody film contrast. Instead the "
    "phone's own auto rendering: flat even auto exposure, "
    "auto white balance with a slight colour cast allowed, "
    "a slight tilt / imperfect horizon is allowed and "
    "natural, ordinary snapshot composition -- NOT poster "
    "composition, subject need not sit dead-centre. "
    "Slightly soft/low-resolution is FINE and preferred "
    "over glossy AI perfection.")
_ANTI_AI_LENS_IN = (
    " Lens feel: normal phone framing for an indoor/close "
    "scene -- NO wide-angle distortion, verticals stay "
    "straight, faces and furniture keep natural proportions.")
_ANTI_AI_LENS_OUT = (
    " Lens feel: a phone main camera outdoors -- a slight "
    "wide-angle feel is natural, but no fisheye bending and "
    "no stretched edges.")
_ANTI_AI_LENS_NEUTRAL = (
    " Lens feel: natural phone lens perspective matching "
    "the scene -- no fisheye bending, no stretched edges, "
    "proportions stay natural.")
# Unknown-env / no-plan fallback uses the neutral lens line:
# carrying both indoor and outdoor wording contradicted the
# scene-adaptive rule (Cue seq1923).
_ANTI_AI = _ANTI_AI_BASE + _ANTI_AI_LENS_NEUTRAL

# .50 phone profiles (owner 2026-12-29 17:31: simulate
# DIFFERENT phones shooting). One visual profile per slot,
# bound to its camera position + weather in the prompt;
# post noise sigma graded per profile (older phone = more
# grain). Visual traits only -- no brand names, no fake
# EXIF/model metadata written anywhere.
_PHONE_PROFILES = [
    ("flagship_clean",
     "PHONE PROFILE flagship: clean sharp detail, accurate "
     "colours, highlights controlled and never blown, "
     "fine natural texture, low visible noise",
     1.0, 4.0),
    ("midrange_warm",
     "PHONE PROFILE midrange: slightly warm colour "
     "temperature, mild detail smearing in flat areas, "
     "gentle sharpening halos on sign edges, ordinary "
     "auto exposure",
     1.6, 5.0),
    ("older_soft",
     "PHONE PROFILE older phone: softer detail, visibly "
     "more sensor noise especially in shadows, narrower "
     "dynamic range (brights clip sooner, shadows go "
     "darker), slight colour dullness",
     3.0, 9.0),
    ("night_mode",
     "PHONE PROFILE strong night mode: shadows lifted "
     "brighter than the eye saw but keeping real grain, "
     "local tone mapping flattening contrast, lights "
     "slightly bloomed, colours a touch cool",
     2.0, 6.0),
    ("vivid_straight_out",
     "PHONE PROFILE vivid straight-out-of-camera: "
     "saturation a notch higher, punchier greens and "
     "blues, still believable -- never candy HDR, skin "
     "and stone stay natural",
     1.2, 4.0),
    ("cool_straight_out",
     "PHONE PROFILE cool straight-out: cooler white balance, "
     "bluish shadows, restrained saturation, crisp edges",
     1.3, 4.0),
    ("oversharpened_midrange",
     "PHONE PROFILE over-sharpened midrange: aggressive edge "
     "sharpening halos, crunchy texture, slight HDR tone "
     "flattening, colours a touch hard",
     1.5, 5.0),
    ("heavy_smear_budget",
     "PHONE PROFILE heavy-smear budget phone: strong noise "
     "reduction smearing fine texture, waxy flat areas, "
     "soft small text, muted colours",
     2.6, 8.0),
    ("hdr_visible",
     "PHONE PROFILE visible HDR: lifted shadows and "
     "compressed highlights with a slight halo around bright "
     "edges, even but a little artificial tonality",
     1.4, 5.0),
    ("night_smear",
     "PHONE PROFILE night smear: long-exposure night look, "
     "smeared moving edges, brightened shadows, colour "
     "noise in dark areas",
     2.4, 7.0),
    ("dull_business",
     "PHONE PROFILE dull business phone: desaturated "
     "conservative colours, flat contrast, plain auto "
     "exposure, no vivid boost at all",
     1.1, 4.0),
    ("ultrawide_stretch",
     "PHONE PROFILE ultrawide: wide field of view, edge "
     "stretching at frame corners, converging verticals, "
     "foreground exaggerated",
     1.3, 4.0),
    ("tele_compression",
     "PHONE PROFILE telephoto compression: flatter "
     "perspective, background elements look closer and "
     "larger behind the subject, narrower field of view",
     1.2, 4.0),
    ("old_flagship",
     "PHONE PROFILE old flagship: good colours and detail "
     "but dated processing, slight magenta cast, highlights "
     "clip a little sooner",
     1.8, 6.0),
    ("budget_purple_fringe",
     "PHONE PROFILE budget phone: visible grain, purple "
     "fringing on high-contrast edges, soft corners, "
     "blotchy colour noise in shadows",
     3.2, 9.0),
    ("beauty_leaning",
     "PHONE PROFILE beauty-leaning: skin and flat surfaces "
     "smoothed, brighter exposure, soft glow on highlights, "
     "colours sweetened a notch",
     1.4, 5.0),
    ("true_tone_natural",
     "PHONE PROFILE true-tone natural: faithful colours, "
     "gentle contrast, minimal processing look, honest "
     "exposure like a careful snapshot",
     1.0, 4.0),
]


def _pick_phone_profiles(seed):
    """Random device shooting params per slot (.51 owner:
    visual device info must be RANDOM, not fixed kinds).
    Each slot independently draws a parameter combination --
    focal feel mostly 23-28mm main, occasionally
    13-16mm ultra-wide or 70-85mm tele, aperture depth, ISO grain (sigma
    continuous), white-balance offset, saturation/contrast
    tendency, sharpen-vs-smear, JPEG tier, dynamic range,
    night-lift -- prompt assembled from params, post sigma
    and JPEG quality driven by params. Seeded by job id:
    same job reproducible, every round different. No brand/
    model EXIF is ever written; _PHONE_PROFILES above is
    only a parameter-range reference, not sampled."""
    import hashlib as _hl
    import random as _rnd
    rng = _rnd.Random(int(_hl.sha256(
        str(seed).encode()).hexdigest()[:12], 16))
    # .54 focal<->viewpoint binding: telephoto 70-85mm only
    # on close slots 2/5, ultra-wide only on wide slots
    # 1/3/4. .55: every job guarantees at least one
    # ultra-wide or tele slot (v54 plaza/mountain/night all
    # drew five main-camera focals, no differentiation).
    _focals = []
    for slot in range(5):
        _fr = rng.random()
        if slot in (1, 4) and _fr > 0.65:
            _focals.append(round(rng.uniform(70, 85), 1))
        elif slot in (0, 2, 3) and _fr < 0.20:
            _focals.append(round(rng.uniform(13, 16), 1))
        else:               # main camera
            _focals.append(round(rng.uniform(23, 28), 1))
    if all(23 <= f <= 28 for f in _focals):
        if rng.random() < 0.5:
            _focals[rng.choice((1, 4))] = round(
                rng.uniform(70, 85), 1)
        else:
            _focals[rng.choice((0, 2, 3))] = round(
                rng.uniform(13, 16), 1)
    out = []
    for slot in range(5):
        focal = _focals[slot]
        aperture = rng.choice(["f/1.6", "f/1.8", "f/2.0",
                               "f/2.2", "f/2.4", "f/2.8"])
        sigma = round(rng.uniform(0.8, 3.2), 2)
        iso = int(50 * (2 ** ((sigma - 0.8) / 0.8)))
        wb = rng.randint(-600, 600)
        sat = rng.randint(-10, 15)
        con = rng.randint(-8, 10)
        sharp = round(rng.uniform(0, 1), 2)
        jpeg_q = rng.randint(84, 93)
        dr = rng.choice(["narrow", "standard", "wide"])
        night = round(rng.uniform(0, 1), 2)
        params = {"focal_mm": focal, "aperture": aperture,
                  "iso": iso, "sigma": sigma,
                  "wb_offset_k": wb, "saturation_pct": sat,
                  "contrast_pct": con, "sharpen": sharp,
                  "jpeg_q": jpeg_q, "dynamic_range": dr,
                  "night_lift": night}
        desc = (
            "PHONE DEVICE (randomised): "
            f"{focal}mm-equivalent lens feel, {aperture} "
            f"depth of field, ISO {iso} grain level, white "
            f"balance shifted {wb:+d}K from neutral, "
            f"saturation {sat:+d}%, contrast {con:+d}%, "
            + ("strong sharpening with visible edge halos"
               if sharp > 0.7 else
               "heavy noise-reduction smearing of fine "
               "texture" if sharp < 0.3 else
               "moderate sharpening, mild smearing")
            + f", {dr} dynamic range, JPEG quality "
            f"{jpeg_q} compression character, night-lift "
            f"{night:.2f} (multi-frame shadow brightening "
            "only in dark scenes)"
            + ("; TELEPHOTO COMPRESSION: narrow field of "
               "view, subject large in frame, background "
               "layers flattened/compressed toward the "
               "subject, no wide-angle stretching"
               if focal >= 70 else
               "; ULTRA-WIDE: broad field of view, strong "
               "foreground/background separation, slight "
               "edge stretching"
               if focal <= 16 else "") + ".")
        out.append({"name": f"random_device_{slot + 1}",
                    "desc": desc, "sigma": sigma,
                    "clip": round(sigma * 3, 1),
                    "jpeg_q": jpeg_q, "params": params})
    return out

def _anti_ai_for(env):
    """Scene-adaptive anti-AI block: indoor gets the
    no-distortion lens wording, outdoor/semi the slight-wide
    wording, unknown env gets the neutral lens line."""
    env = env.strip().lower() if isinstance(env, str) else None
    if env == "indoor":
        return _ANTI_AI_BASE + _ANTI_AI_LENS_IN
    if env in ("outdoor", "semi"):
        return _ANTI_AI_BASE + _ANTI_AI_LENS_OUT
    return _ANTI_AI


# .49 deterministic light phone-finish pipeline, applied
# ONCE at slot publish (the only finished-image save point;
# orig.jpg/clean_base are internal references, untouched).
# Restrained by design: (a) barely-there luma noise so flat
# areas stop looking airbrushed, (b) one JPEG re-encode at
# phone-like quality 89 with 4:2:0 chroma subsampling,
# (c) source metadata preserved as-is (icc_profile / exif /
# comment explicitly passed through at save; nothing added,
# nothing stripped, no fake camera EXIF). No added
# blur, no heavy compression. Kill switch:
# PHOTO_FIVE_PHONE_FINISH=off restores the legacy q94 save.
def _phone_finish_enabled():
    return os.environ.get(
        "PHOTO_FIVE_PHONE_FINISH", "on").strip().lower() \
        not in ("off", "0", "false", "no")


def _phone_finish(img, sigma=1.2, clip=4.0):
    """Return an RGB copy with deterministic micro luma
    noise (sigma ~1.2/255, clipped at +-4). Same input image
    -> same output (seed from a content thumbnail), so A/B
    and redraw comparisons stay reproducible. Falls back to
    a plain RGB copy if numpy is unavailable."""
    out = img.convert("RGB")
    try:
        import zlib as _zlib

        import numpy as _np
        seed = _zlib.crc32(
            out.resize((64, 64), _Image.LANCZOS).tobytes())
        rng = _np.random.default_rng(seed)
        noise = _np.clip(
            rng.normal(0.0, sigma, (out.height, out.width)),
            -clip, clip)
        arr = _np.asarray(out).astype(_np.float32)
        arr += noise[:, :, None]
        out = _Image.fromarray(
            _np.clip(arr, 0, 255).astype(_np.uint8), "RGB")
    except ImportError:
        pass  # numpy unavailable: plain RGB copy
    except Exception as e:
        print(f"photo-five: phone finish failed ({e!r}); "
              "falling back to plain RGB", file=sys.stderr)
    return out


def _exposure_floor(img, mode):
    """Shadow exposure floor (.54, Pickle seq1972): a
    daytime slot must never render night-black shadows.
    Deterministic shadow lift (LUT, dark pixels only) when
    the frame is crushed: daytime strong lift, dusk/night
    mild lift so shadow detail stays readable. Bright
    frames pass through unchanged."""
    out = img.convert("RGB")
    try:
        import numpy as _np
        lum = _np.asarray(out.convert("L"), dtype=float)
        dark_frac = float((lum < 25).mean())
        mean = float(lum.mean())
        if mode == "daytime":
            if mean >= 85 and dark_frac <= 0.08:
                return out
            lift, knee = 0.38, 95.0
        elif mode in ("dusk", "night"):
            if dark_frac <= 0.18:
                return out
            # .55: gamma gain, not additive lift -- black
            # stays black and shadows gain proportionally,
            # so night frames brighten without the grey
            # wash an additive lift painted over them.
            x = _np.arange(256, dtype=float)
            gamma = 0.80 if mode == "night" else 0.85
            lut = 255.0 * (x / 255.0) ** gamma
            lut = _np.clip(lut, 0, 255).astype(_np.uint8)
            arr = _np.asarray(out)
            return _Image.fromarray(lut[arr], "RGB")
        else:
            return out
        x = _np.arange(256, dtype=float)
        lut = x + _np.clip(knee - x, 0, None) * lift
        lut = _np.clip(lut, 0, 255).astype(_np.uint8)
        arr = _np.asarray(out)
        return _Image.fromarray(lut[arr], "RGB")
    except Exception as e:
        print(f"photo-five: exposure floor failed ({e!r})",
              file=sys.stderr)
        return out


def _save_slot_image(img, path, slot_idx=None, profile=None):
    """Single finished-image encode. Pipeline on: micro
    noise + JPEG q89 4:2:0, with source icc_profile / exif /
    comment explicitly passed through (Pillow does not carry
    them by default, and _phone_finish returns a fresh image
    with empty info -- Cue seq1923 / Pickle seq1924). Off:
    legacy save exactly as pre-.49 (true rollback)."""
    if _phone_finish_enabled():
        extra = {k: img.info[k] for k in
                 ("icc_profile", "exif", "comment", "dpi")
                 if img.info.get(k)}
        _phone_finish(
            _exposure_floor(
                img, profile.get("exposure_mode")
                if profile else None),
            sigma=profile["sigma"] if profile else 1.2,
            clip=profile["clip"] if profile else 4.0).save(
            path, "JPEG", quality=(profile.get("jpeg_q", 89)
                               if profile else 89),
            subsampling=2, **extra)
    else:
        img.save(path, "JPEG", quality=94)

# --- .38 merged mode (owner 2026-12-27: locked + multi in ONE
# mode -- lock the scene identity, change camera per slot,
# change weather per slot obviously and never like the base;
# people generated to fit the scene, not random templates;
# added things must not look AI / copied-from-base). Weather
# is assigned deterministically in code from the planner's
# base_weather judgement, never left to the shot sentence.
_BASE_WEATHERS_OUT = ("clear_morning", "midday", "overcast",
                      "golden", "after_rain", "blue_hour",
                      "night", "fog")
_BASE_WEATHERS_IN = ("indoor_bright", "indoor_warm",
                     "indoor_dim", "indoor_cool")
# id -> whole-frame spec (sky/light colour, shadows, ground
# wet/dry, colour temperature all pinned so the change reads
# at thumbnail size). Pool order = contrast order: filtered
# first five always span warm/cool/dark/wet.
_WEATHER_POOL_OUT = [
    ("golden", "GOLDEN HOUR: whole frame warm orange-gold, "
     "orange-pink sunset sky if visible, low warm backlight, "
     "long soft shadows toward camera, warm rim light on "
     "edges/hair, dry ground, colour temperature strongly warm"),
    ("fog", "THICK FOG (.55 semantic lock, all must read at "
     "thumbnail size): visibility clearly short -- distant "
     "buildings/landmarks faded at least half into pale "
     "grey-white mist, background detail visibly softer and "
     "paler than the foreground (fog depth gradient), flat "
     "diffuse shadowless light, desaturated cool grey "
     "palette, damp matte surfaces, NO blue sky, NO hard "
     "sun shadows, NO crisp clear-distance view anywhere; "
     "a merely pale/overcast clear day is NOT fog"),
    ("blue_hour", "BLUE HOUR (.55 semantic lock, all must "
     "read at thumbnail size): dusk twilight AFTER sunset -- "
     "sky (if visible) DEEP blue, never pale noon blue; "
     "overall exposure clearly darker than daytime; scene "
     "lamps/windows/signs ON with warm glow against the "
     "cool blue ambient; only a faint warm band at the "
     "horizon; foliage darkened, NO hard sunlight shadows, "
     "NO bright daylight anywhere, dry ground, phone "
     "night-photo grain; it is DUSK, not full night -- "
     "scene detail stays readable in the blue ambient, "
     "never crushed to night-black (.56: a day base "
     "drawing blue_hour must not be pushed into a night "
     "result the identity gate then fails)"),
    ("clear_morning", "CLEAR MORNING: fresh blue sky with a "
     "few white clouds if visible, crisp diagonal sunlight "
     "from the side, sharp short shadows, clean cool-neutral "
     "daylight, dry bright ground, no orange tint"),
    ("after_rain", "AFTER RAIN: ground/stone/walls visibly wet "
     "with reflections and drips, sky clearing blue-grey, "
     "fresh saturated colours, soft directional light, every "
     "surface wet together, no rain falling"),
    ("night", "NIGHT: dark night sky if visible, scene lit "
     "only by its own lamps/signs/windows with warm pools of "
     "light and deep shadow between, high contrast, cool "
     "dark ambient, dry ground, phone night grain, but "
     "shadow detail still readable -- never crushed to "
     "pure black, practical lights keep the scene legible"),
    ("overcast", "OVERCAST: uniform pale grey clouded sky if "
     "visible, even diffuse shadowless daylight, muted "
     "desaturated colours, neutral-cool temperature, dry "
     "matte ground, no sun patches anywhere"),
    ("midday", "MIDDAY: high harsh overhead sun, short hard "
     "shadows directly under objects, bright washed sky if "
     "visible, neutral-white daylight, strong contrast, dry "
     "pale ground"),
    # .55 day/night identity pools: extra DAY variants so a
    # day base never needs a night slot to reach five, and
    # NIGHT variants so a night base varies within night
    # (rain/fog/clear/warm) instead of turning into day.
    ("day_rain", "DAYTIME RAIN: rain visibly falling in "
     "streaks, grey daylight sky if visible, ground/stone "
     "wet with puddle reflections, droplets on surfaces, "
     "muted cool daylight, no sun patches, no night "
     "darkness -- it is clearly a rainy DAY"),
    ("bright_haze", "BRIGHT HAZE: pale washed-out sky with "
     "the sun a diffused disc, soft faint shadows, warm-"
     "grey bright daylight, distance slightly hazed but "
     "still readable, dry ground, clearly daytime"),
    ("night_rain", "RAINY NIGHT: it stays NIGHT -- dark "
     "sky, scene lit only by its lamps/signs/windows, rain "
     "streaks in the light, ground mirror-wet with neon/"
     "lamp reflections, droplets and drips, cool dark "
     "ambient, phone night grain, shadow detail readable, "
     "never daylight, never crushed pure black"),
    ("night_fog", "FOGGY NIGHT: it stays NIGHT -- dark "
     "fog swallowing the background, lamps/signs glowing "
     "with halos in the mist, visibility short, foreground "
     "clearer than the faded distance, cool dark ambient, "
     "damp surfaces, never daylight, shadow detail "
     "readable"),
    ("night_clear", "CLEAR DEEP NIGHT: it stays NIGHT -- "
     "dark clear sky, crisp lamp/sign light with hard "
     "pools and deep shadow between, dry ground, cool "
     "blue-black ambient, high contrast, phone night "
     "grain, shadow detail readable, never daylight"),
    ("night_warm", "WARM NIGHT: it stays NIGHT -- dark "
     "sky, warm sodium/amber street lighting washing the "
     "whole frame orange-warm, signs/lamps glowing warm, "
     "dry ground, deep soft shadow, phone night grain, "
     "shadow detail readable, never daylight"),
]
_WEATHER_POOL_IN = [
    ("warm_lamp", "WARM LAMP LIGHT: room lit mainly by warm "
     "yellow lamps, cosy amber pools, window daylight weak/"
     "absent, warm colour temperature throughout, soft "
     "shadows"),
    ("cool_overcast_window", "COOL OVERCAST WINDOW LIGHT: "
     "flat grey-blue daylight through existing windows, lamps "
     "off, cool desaturated palette, shadowless even light"),
    ("dim_closing", "DIM CLOSING TIME: most lights low/off, "
     "one or two warm pools left, deep soft shadow in "
     "corners, quiet end-of-day mood, low overall exposure "
     "but detail readable, never crushed pure black"),
    ("golden_window", "GOLDEN WINDOW LIGHT: low warm sunlight "
     "streaming through existing windows, long warm patches "
     "and shadows across floor/furniture, amber rim light, "
     "rest of room in warm shade"),
    ("bright_window", "BRIGHT WINDOW DAYLIGHT: strong clean "
     "daylight flooding through existing windows, bright "
     "airy room, crisp soft shadows, neutral temperature, "
     "lamps off"),
    ("night_lamp", "NIGHT LAMPS: dark outside existing "
     "windows, warm lamp pools inside against dark blue-grey "
     "shadow, high warm/cool contrast, phone night grain, "
     "shadow detail readable, never crushed pure black"),
    ("mixed_lamp_daylight", "MIXED LIGHT: cool window daylight "
     "on one side, warm lamps on the other, visible warm/cool "
     "split across the room, both sources reflected in "
     "surfaces"),
    ("soft_diffuse_ceiling", "SOFT CEILING LIGHT: even "
     "diffuse neutral ceiling light, windows dim/secondary, "
     "flat shadowless illumination, neutral temperature, "
     "calm office-like evenness"),
]
# base_weather -> pool ids too similar to use (same class or
# near class): none of the five may look like the base weather.
_WEATHER_SIMILAR = {
    "clear_morning": {"clear_morning", "midday"},
    "midday": {"midday", "clear_morning"},
    "overcast": {"overcast", "fog", "after_rain"},
    "fog": {"fog", "overcast", "after_rain"},
    "golden": {"golden"},
    "after_rain": {"after_rain", "overcast"},
    # .55: blue_hour is the dusk bridge -- allowed from a
    # night base (blue-hour variant) and night allowed
    # from a blue-hour base; similarity no longer bans the
    # pair, the base_light class gate below does the work.
    "blue_hour": {"blue_hour"},
    "night": {"night"},
    "day_rain": {"day_rain", "after_rain"},
    "bright_haze": {"bright_haze", "overcast"},
    "night_rain": {"night_rain"},
    "night_fog": {"night_fog"},
    "night_clear": {"night_clear"},
    "night_warm": {"night_warm"},
    "indoor_bright": {"bright_window", "cool_overcast_window",
                      "soft_diffuse_ceiling"},
    "indoor_cool": {"cool_overcast_window", "bright_window",
                    "soft_diffuse_ceiling"},
    "indoor_warm": {"warm_lamp", "night_lamp", "golden_window"},
    "indoor_dim": {"dim_closing", "night_lamp"},
}
_WEATHER_SPEC = dict(_WEATHER_POOL_OUT + _WEATHER_POOL_IN)
# No-plan fallback five (env unknown): same contrast order.
# .55: the day fallback carries no night slot; a night base
# whose plan failed uses the night fallback (estimated
# base_light), never the day five.
_FALLBACK_WEATHERS = ["golden", "fog", "blue_hour",
                      "clear_morning", "after_rain"]
_FALLBACK_WEATHERS_NIGHT = ["blue_hour", "night_rain",
                            "night_fog", "night_clear",
                            "night_warm"]
# .55 day/night identity: every outdoor weather belongs to
# a light class; assignment may only draw classes the
# base's own light allows -- a night base stays night
# (blue-hour bridge allowed), a day base never draws
# night, a dusk base moves within dusk/night only.
_WEATHER_LIGHT_CLASS = {
    "clear_morning": "day", "midday": "day",
    "overcast": "day", "fog": "day", "after_rain": "day",
    "day_rain": "day", "bright_haze": "day",
    "golden": "dusk", "blue_hour": "dusk",
    "night": "night", "night_rain": "night",
    "night_fog": "night", "night_clear": "night",
    "night_warm": "night"}
_ALLOWED_LIGHT_CLASSES = {
    "day": {"day", "dusk"},
    "dusk": {"dusk", "night"},
    "night": {"night"}}


def _base_light_of(base_weather, env=None):
    """Light class of the base itself (.55)."""
    if env == "indoor":
        return {"indoor_dim": "night",
                "indoor_warm": "dusk"}.get(base_weather,
                                           "day")
    return _WEATHER_LIGHT_CLASS.get(base_weather, "day")


def _estimate_base_light(img):
    """Pixel estimate for the no-plan fallback (.55): only
    a clearly dark frame counts as night, so a dim indoor
    room is not forced into outdoor night weathers."""
    try:
        import numpy as _np
        arr = _np.asarray(
            img.convert("RGB").resize((128, 128)), dtype=float)
        lum = arr.mean(axis=2)
        sat = arr.max(axis=2) - arr.min(axis=2)
        # Lit night (neon street): dark ambient + saturated
        # artificial light; a merely dark closeup (wet rock)
        # has the darkness without the saturated lights and
        # must not be forced into night weathers.
        lit = float(((lum > 120) & (sat > 80)).mean())
        if float(lum.mean()) < 45 and \
                float((lum < 40).mean()) > 0.5:
            return "night"
        if float(lum.mean()) < 90 and \
                float((lum < 40).mean()) > 0.20 and lit > 0.025:
            return "night"
    except Exception:
        pass
    return "day"


def _assign_weathers(env, base_weather, base_light=None):
    """Five distinct weather ids, none same/near the base
    weather (.38), all inside the base's light identity
    (.55). Deterministic pool order."""
    pool = (_WEATHER_POOL_IN if env == "indoor"
            else _WEATHER_POOL_OUT)
    banned = set(_WEATHER_SIMILAR.get(base_weather,
                                      {base_weather}))
    # symmetric closure (QA178): if X lists base as similar,
    # X is banned for base too (after_rain<->fog)
    banned |= {k for k, v in _WEATHER_SIMILAR.items()
               if base_weather in v}
    if env == "indoor":
        allowed = None
    else:
        if base_light not in _ALLOWED_LIGHT_CLASSES:
            base_light = _base_light_of(base_weather, env)
        classes = _ALLOWED_LIGHT_CLASSES[base_light]
        allowed = {wid for wid, _ in pool
                   if _WEATHER_LIGHT_CLASS.get(wid) in classes}
        if base_light == "night":
            allowed.add("blue_hour")  # blue-hour bridge
    picked = [wid for wid, _ in pool
              if wid not in banned
              and (allowed is None or wid in allowed)][:5]
    if len(picked) < 5:  # cannot happen with current pools
        for wid, _ in pool:
            if wid not in picked and \
                    (allowed is None or wid in allowed):
                picked.append(wid)
            if len(picked) == 5:
                break
    return picked


# Five camera positions (.38 merged, .50 owner 2026-12-29
# 17:30: five OBVIOUSLY different viewpoints). Each slot
# names where the photographer stands, which way the
# subject shifts in frame, and the parallax cue (foreground
# vs background relative shift) -- prompt-only "slight angle"
# barely moved the edit model, so positions are mutually
# exclusive and thumbnail-checkable: far-left / right-45 /
# low-up / past-foreground-left / high-down-close.
_CAMERA_LOCKS = [
    "CAMERA LOCK 1/5 EXTREME FAR WIDE: photographer walked "
    "FAR BACK, at least twice the reference distance, wide "
    "panoramic snapshot; main subject occupies only a SMALL "
    "part of the frame (under a quarter of frame height) "
    "right of centre, environment/street/sky dominate, "
    "foreground ground stretches long toward camera, "
    "viewpoint OBVIOUSLY different from the reference",
    "CAMERA LOCK 2/5 CLOSE RIGHT SIDE: photographer close "
    "in on the RIGHT at about 60 degrees; main subject "
    "LARGE, filling most of frame height, seen in strong "
    "side perspective with visible trapezoid foreshortening, "
    "right flank dominant, front face compressed, subject "
    "left of centre, viewpoint OBVIOUSLY different from "
    "the reference",
    "CAMERA LOCK 3/5 GROUND-LEVEL LOOKING UP: camera on "
    "the ground/pavement close in, tilted UP; ground fills "
    "the bottom HALF of frame, main subject towers into "
    "the top half, strong upward perspective, verticals "
    "lean back, sky visible above, viewpoint OBVIOUSLY "
    "different from the reference",
    "CAMERA LOCK 4/5 FOREGROUND OCCLUSION LEFT: an existing "
    "foreground element (wall/post/plant already in scene) "
    "occupies the LEFT QUARTER of frame, soft and close; "
    "main subject smaller, right of centre behind it, deep "
    "space between foreground and subject, strong parallax, "
    "viewpoint OBVIOUSLY different from the reference",
    "CAMERA LOCK 5/5 HIGH DOWN CLOSE: camera well above "
    "head height close in, looking steeply DOWN; main "
    "subject fills the lower frame edge to edge, ground "
    "plane seen from above across the middle, tops of low "
    "objects visible, background compressed at top, "
    "viewpoint OBVIOUSLY different from the reference",
]
_CAMERA_LOCKS_INDOOR = [
    "CAMERA LOCK 1/5 FAR ENTRANCE: photographer at the "
    "far entrance/corner, wide room view; main subject "
    "SMALLER and right of centre but NEVER lost -- it "
    "still occupies at least a third of frame height and "
    "stays instantly recognisable (.55 subject floor: "
    "indoor far expansion is capped, the room context "
    "frames the subject, never swallows it), floor and "
    "room around it, viewpoint OBVIOUSLY different from "
    "the reference",
    "CAMERA LOCK 2/5 CLOSE RIGHT SIDE: close in from the "
    "RIGHT at about 60 degrees; main subject LARGE filling "
    "frame height, strong side perspective/trapezoid "
    "foreshortening, right flank dominant, left of centre, "
    "viewpoint OBVIOUSLY different from the reference",
    "CAMERA LOCK 3/5 FLOOR-LEVEL LOOKING UP: camera on "
    "floor/low table tilted UP; floor/tabletop fills bottom "
    "HALF, main subject towers into top half, ceiling "
    "visible, viewpoint OBVIOUSLY different from reference",
    "CAMERA LOCK 4/5 FOREGROUND OCCLUSION LEFT: existing "
    "foreground fixture/furniture occupies LEFT QUARTER, "
    "soft and close; main subject right of centre behind "
    "it, deep space, strong parallax, viewpoint OBVIOUSLY "
    "different from the reference",
    "CAMERA LOCK 5/5 HIGH DOWN CLOSE: camera well above "
    "head height close in, steeply DOWN; main subject fills "
    "lower frame, floor plane/tabletops seen from above, "
    "background compressed at top, viewpoint OBVIOUSLY "
    "different from the reference",
]

# .55 closeup/no-environment camera locks: the subject
# fills the frame and there is no surrounding scene to
# expand into, so slots differ by crop angle, light and
# focal feel only -- never by inventing a street, room or
# landscape around the subject.
_CAMERA_LOCKS_CLOSEUP = [
    "CAMERA LOCK 1/5 CLOSEUP WIDER CROP: photographer "
    "steps only slightly back; the main subject still "
    "fills most of the frame (over 60% of frame height), "
    "a narrow margin of the SAME material around it, "
    "viewpoint OBVIOUSLY different from the reference",
    "CAMERA LOCK 2/5 CLOSEUP CLOSE RIGHT SIDE: close in "
    "from the RIGHT at about 60 degrees; main subject "
    "LARGE filling frame height, strong side perspective/"
    "trapezoid foreshortening, detail and texture large, "
    "left of centre, viewpoint OBVIOUSLY different from "
    "the reference",
    "CAMERA LOCK 3/5 CLOSEUP LOW LOOKING UP: camera low "
    "and close, tilted UP at the subject; the subject's "
    "own base/material fills the bottom HALF, subject "
    "towers into the top half, no sky or scenery invented "
    "above it, viewpoint OBVIOUSLY different from the "
    "reference",
    "CAMERA LOCK 4/5 CLOSEUP FOREGROUND OCCLUSION LEFT: "
    "an existing foreground detail of the same subject/"
    "material occupies the LEFT QUARTER, soft and close; "
    "main subject right of centre behind it, shallow "
    "parallax, viewpoint OBVIOUSLY different from the "
    "reference",
    "CAMERA LOCK 5/5 CLOSEUP HIGH DOWN CLOSE: camera "
    "above and close, steeply DOWN at the subject; main "
    "subject fills the lower frame edge to edge, its top "
    "surface seen from above, background is only more of "
    "the same material compressed at top, viewpoint "
    "OBVIOUSLY different from the reference",
]

# .38 real-run fix: prompt-only CAMERA LOCK barely moved the
# framing (image-edit model reproduces the reference frame).
# Deterministic per-slot crop of the generation input forces
# a real viewpoint/framing shift; gates still compare against
# the ORIGINAL base, so the shift counts toward anti-copy diff.
# .51: crop widened further (up to 22% an
# edge, was 8%) matched to each camera lock -- slot2 crops
# left (subject shifts left/closer), slot3 crops top (low
# angle, ground leads), slot4 crops right (subject shifts
# right past foreground), slot5 tightens all round (high
# close). Subject safety: every crop still contains the
# central subject zone x[0.15,0.85] y[0.20,0.85] whole, so
# main subject / sign text is never cut (test_v50 asserts).
# .51 Pickle seq1965: hard crops cut sign text (subject may
# span x[0.02,0.98]); framing only trims ENVIRONMENT edges
# <=8%, direction matched to each lock (slot3 low-up keeps
# the top/sky, trims bottom; never crop into the subject).
_SLOT_FRAMING = [(0.0, 0.0, 1.0, 1.0), (0.08, 0.02, 1.0, 0.98),
                 (0.02, 0.0, 0.98, 0.92), (0.0, 0.02, 0.92, 0.98),
                 (0.03, 0.03, 0.97, 0.94)]


def _frame_base(img, i):
    x0, y0, x1, y1 = _SLOT_FRAMING[i % 5]
    if (x0, y0, x1, y1) == (0.0, 0.0, 1.0, 1.0):
        return img
    w, h = img.size
    crop = img.crop((int(w * x0), int(h * y0),
                     int(w * x1), int(h * y1)))
    return crop.resize((w, h), _Image.LANCZOS)


# .52 viewpoint pre-warp (owner 2026-12-29: five positions,
# BIG span, instantly tellable). v51 prompt-only locks barely
# moved the edit model (only slot4 read as a new position), so
# the generation INPUT is now geometrically pre-transformed to
# simulate the camera move and the model repaints/completes
# the extension zones as the same scene. Quads are the base
# image corners (TL,TR,BR,BL) in normalised canvas coords;
# the whole base (incl. sign text) stays inside every quad --
# nothing is cropped, extension zones are mirror-filled.
_VIEWPOINT_QUADS = [
    # 1 far wide: base ~62% centre-low (.53 up from 55% to
    # keep big-sign glyphs), environment all round
    ((0.19, 0.30), (0.81, 0.30), (0.81, 0.92), (0.19, 0.92)),
    # 2 close right side: large, right side taller (trapezoid)
    ((0.02, 0.12), (0.98, -0.06), (0.98, 1.04), (0.02, 0.92)),
    # 3 ground-level up: narrow top, wide bottom, ground strip
    # (.53 trapezoid moderated: v52 too extreme, extension
    # zones got repainted as flat blue sky, subject floated)
    ((0.13, 0.08), (0.87, 0.08), (1.00, 0.88), (0.00, 0.88)),
    # 4 foreground left: base ~72% shifted right, left zone
    ((0.27, 0.13), (0.99, 0.13), (0.99, 0.90), (0.27, 0.90)),
    # 5 high down close: wide top, narrow bottom, pushed down
    ((-0.02, 0.14), (1.02, 0.14), (0.86, 1.04), (0.14, 1.04)),
]
_EXT_CONT = (
    " Extension zones MUST continue the SAME scene -- "
    "same ground/street/buildings/walls flowing outward "
    "in perspective; NEVER fill them with sky, flat solid "
    "colour or blank emptiness; the trapezoid/border edge "
    "must NOT be visible -- one seamless real photo.")
_WARP_LOCKS = [
    "VIEWPOINT PRE-WARP 1/5: the reference scene sits SMALL "
    "in the centre-low of the frame; the blurred border zone "
    "is NEW environment to complete -- extend the same place "
    "outward (more street/ground/sky/buildings of the same "
    "scene), keep the subject small and far, main text "
    "complete with margin." + _EXT_CONT,
    "VIEWPOINT PRE-WARP 2/5: the scene is LARGE and sheared "
    "in side perspective from the right; repaint it as a "
    "real close right-side viewpoint, right flank dominant, "
    "complete any stretched edges naturally, main text "
    "complete with margin, never cropped." + _EXT_CONT,
    "VIEWPOINT PRE-WARP 3/5: the scene is trapezoid-warped "
    "narrow-top/wide-bottom as from ground level looking up; "
    "the bottom strip is NEW foreground ground/pavement to "
    "complete leading to the subject, sky above, main text "
    "complete with margin." + _EXT_CONT,
    "VIEWPOINT PRE-WARP 4/5: the scene sits right of centre; "
    "the left zone is NEW close foreground -- put an existing "
    "scene element (wall/post/plant/fixture) large and soft "
    "in the left quarter, subject behind it right of centre, "
    "main text complete with margin." + _EXT_CONT,
    "VIEWPOINT PRE-WARP 5/5: the scene is trapezoid-warped "
    "wide-top/narrow-bottom and pushed down as from high "
    "above looking down; complete the ground plane seen from "
    "above, tops of low objects visible, main text complete "
    "with margin, never cropped." + _EXT_CONT,
]


def _perspective_coeffs(dst, src):
    """Coefficients mapping output(dst) -> input(src) for
    PIL PERSPECTIVE transform. dst/src: 4 (x,y) corners."""
    import numpy as _np
    m = []
    for (x, y), (u, v) in zip(dst, src):
        m.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        m.append([0, 0, 0, x, y, 1, -v * x, -v * y])
    a = _np.array(m, dtype=float)
    b = _np.array([c for p in src for c in p], dtype=float)
    return tuple(_np.linalg.solve(a, b))


def _mirror_fill(img, w, h):
    """Extension-zone fill: mirror-tiled, blurred base so the
    model sees same-scene colours/texture to repaint."""
    from PIL import ImageFilter as _IF
    base = img.convert("RGB")
    tile = _Image.new("RGB", (base.width * 2, base.height * 2))
    tile.paste(base, (0, 0))
    tile.paste(base.transpose(_Image.FLIP_LEFT_RIGHT),
               (base.width, 0))
    tile.paste(base.transpose(_Image.FLIP_TOP_BOTTOM),
               (0, base.height))
    tile.paste(base.transpose(_Image.ROTATE_180),
               (base.width, base.height))
    scale = max(w / tile.width, h / tile.height) * 1.05
    tile = tile.resize((max(w, int(tile.width * scale)),
                        max(h, int(tile.height * scale))),
                       _Image.LANCZOS)
    x = (tile.width - w) // 2
    y = (tile.height - h) // 2
    fill = tile.crop((x, y, x + w, y + h))
    return _finish_fill(fill, w, h)

def _finish_fill(fill, w, h):
    from PIL import ImageFilter as _IF
    # .53: directional streak blur + vignette so extension
    # zones read as scene continuation (ground/building
    # tones smeared outward), not blank/sky for the model
    # to repaint flat (v52 slot3 blue-sky sticker look).
    streak_h = fill.resize((max(8, w // 48), h),
                           _Image.BILINEAR).resize(
                               (w, h), _Image.BILINEAR)
    streak_v = fill.resize((w, max(8, h // 48)),
                           _Image.BILINEAR).resize(
                               (w, h), _Image.BILINEAR)
    fill = _Image.blend(fill, streak_h, 0.35)
    fill = _Image.blend(fill, streak_v, 0.35)
    fill = fill.filter(_IF.GaussianBlur(max(6, w // 48)))
    # vignette: darken toward edges (scene falls off,
    # never a bright flat border)
    from PIL import ImageDraw as _ID, ImageEnhance as _IE
    vig = _Image.new("L", (w, h), 0)
    _ID.Draw(vig).ellipse((-w // 8, -h // 8, w + w // 8,
                           h + h // 8), fill=255)
    vig = vig.filter(_IF.GaussianBlur(max(12, w // 10)))
    # .55: 0.72 painted a dark border the model traced
    # as black wedges/frames; 0.86 keeps falloff gentle.
    dark = _IE.Brightness(fill).enhance(0.86)
    return _Image.composite(fill, dark, vig)



def _edge_stretch_fill(warped, quad, w, h):
    """Extension fill by stretching the warped scene's own
    edge pixels outward (clamp sample coords into the quad):
    side zones inherit building/street tones, bottom zone
    ground tones -- never sky mirrored from the top (.53
    slot3 blue-sky sticker root cause)."""
    import numpy as _np
    (tlx, tly), (trx, try_), (brx, bry), (blx, bly) = quad
    ys = _np.arange(h, dtype=float)
    xs = _np.arange(w, dtype=float)
    def _lerp(y, y0, y1, x0, x1):
        t = _np.clip((y - y0) / max(1e-6, y1 - y0), 0, 1)
        return x0 + t * (x1 - x0)
    left = _lerp(ys, tly, bly, tlx, blx)
    right = _lerp(ys, try_, bry, trx, brx)
    top = _lerp(xs, tlx, trx, tly, try_)
    bottom = _lerp(xs, blx, brx, bly, bry)
    sx = _np.clip(xs[None, :], left[:, None], right[:, None])
    sy = _np.clip(ys[:, None], top[None, :], bottom[None, :])
    arr = _np.asarray(warped)
    fill = arr[sy.astype(int), sx.astype(int)]
    return _finish_fill(_Image.fromarray(fill), w, h)


_IDENTITY_QUAD = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0),
                  (0.0, 1.0))


def _quad_for(i, scene_scale="normal", env=None):
    """Viewpoint quad for slot i, scaled by scene type
    (.55). Closeup/no-environment: only 35% of the quad's
    displacement from the full frame -- the extension
    margin stays narrow so the model continues the
    subject's own material instead of inventing a whole
    street/scene around it (v54 stone-basin failure).
    Indoor far slot1: 55% displacement, subject keeps
    >=~75% of frame width/height (subject floor, v54
    tea-room slot1 subject lost in expansion)."""
    q = _VIEWPOINT_QUADS[i % 5]
    if scene_scale == "closeup":
        t = 0.35
    elif env == "indoor" and i % 5 == 0:
        t = 0.55
    else:
        return q
    return tuple(
        (ix + (x - ix) * t, iy + (y - iy) * t)
        for (x, y), (ix, iy) in zip(q, _IDENTITY_QUAD))


def _warp_base(img, i, scene_scale="normal", env=None):
    """Deterministic viewpoint pre-transform of the generation
    input for slot i (.52). Same canvas size; whole base kept
    inside the quad (no text cropped); extension zones are
    mirror-filled for the model to complete as environment.
    .55: quad amplitude follows scene_scale/env (_quad_for)."""
    w, h = img.size
    quad = [(x * w, y * h)
            for x, y in _quad_for(i, scene_scale, env)]
    src = [(0, 0), (w, 0), (w, h), (0, h)]
    coeffs = _perspective_coeffs(quad, src)
    warped = img.convert("RGB").transform(
        (w, h), _Image.PERSPECTIVE, coeffs, _Image.BICUBIC)
    mask = _Image.new("L", (w, h), 255).transform(
        (w, h), _Image.PERSPECTIVE, coeffs, _Image.BILINEAR)
    # .53 feather the quad edge so no hard trapezoid rim
    # survives for the model to trace as a sticker edge
    from PIL import ImageFilter as _IF2
    mask = mask.filter(_IF2.GaussianBlur(max(2, w // 160)))
    canvas = _edge_stretch_fill(warped, quad, w, h)
    canvas.paste(warped, (0, 0), mask)
    return canvas


# .40: per-slot traffic variants (owner: original car kept in
# every shot reads as copy). Outdoor/semi only.
_TRAFFIC_LOCKS = [
    "TRAFFIC LOCK: remove ALL original vehicles; the road/"
    "parking area is empty of cars in this shot",
    "TRAFFIC LOCK: remove the original vehicles; ONE "
    "different everyday car (different colour and model "
    "from any reference vehicle) further away in a "
    "different position, plate unreadable",
    "TRAFFIC LOCK: remove the original vehicles; TWO "
    "different everyday cars in different positions/colours "
    "than the reference, plates unreadable, matte and "
    "slightly dusty like real traffic",
    "TRAFFIC LOCK: remove the original vehicles; no car "
    "near the camera -- only a parked e-bike/bicycle in a "
    "different spot than any reference vehicle, or distant "
    "traffic only",
    "TRAFFIC LOCK: remove the original vehicles; a "
    "different vehicle type than the reference (e.g. "
    "delivery van, taxi or bus) passing/parked in a "
    "different position, plate unreadable, natural motion "
    "or parked look matching the scene",
]

# Merged common (.38): scene identity locked like locked mode
# (recognisable, no recompose/invent), camera moves like multi.
# LOCKED_RULES (9) same-FOV conflicts and is NOT sent; (8)
# no-delete/replace foreground fixed object is kept inline.
_MERGED_COMMON = (
    "MERGED MODE: this is the SAME place as the reference -- "
    "its buildings, signs (text legible, never garbled), main "
    "subject, fixed objects and layout stay recognisable and "
    "in their real relative positions; never recompose, move, "
    "delete or replace-in-place existing structures/objects, "
    "never invent new architecture, signs or scenery from "
    "another place. But the CAMERA MOVES as the CAMERA LOCK "
    "below says (not the reference viewpoint) and the WEATHER "
    "changes as the WEATHER LOCK below says, relighting the "
    "WHOLE frame together -- sky/ambient, facades, ground "
    "wet/dry, vegetation, reflections, shadows and people's "
    "light all match the new weather, no pasted sky, no "
    "leftover tint of the reference weather. Existing fixed "
    "objects visible in the new frame keep their identity "
    "(they may be cropped or out of frame from the new "
    "viewpoint, never swapped for a different object). "
    "Foreground surface type matches the reference: water "
    "stays water to the same edge (never invent beach, "
    "shore, sandbar, bench or posts that are not in the "
    "reference), pavement stays pavement. High viewpoint "
    "over a floor/plaza: people on that floor far below "
    "are SMALL (under 12% of frame height), feet on the "
    "floor plane, never a giant figure floating in "
    "mid-air foreground. "
    "EXCEPTION -- movable things are NOT fixed identity: "
    "vehicles (cars, e-bikes, bicycles, buses, boats/ships "
    "in the foreground), animals and "
    "original people must NOT stay the same in the same "
    "place; traffic follows the TRAFFIC LOCK below when "
    "present (original "
    "vehicles removed or replaced by different everyday "
    "vehicles in different positions/colours, plates "
    "unreadable). "
    "Candid smartphone snapshot taken on the spot: people "
    "truly present, never pasted on, natural contact shadow, "
    "correct perspective scale, clothing detail visible, "
    "slight phone grain, natural snapshot tones, not a "
    "cinematic poster. People default to East Asian "
    "appearance with everyday Chinese casual clothing, face "
    "turned away/bowed/side profile/softly blurred, nobody "
    "looks at the camera, no clear front face. Added people/"
    "items must look like they were really there when the "
    "photo was taken: matte, slightly worn/used, same light, "
    "colour temperature, depth of field and grain as the "
    "scene, edges never glowing or haloed, no plastic/neon/"
    "brand-new-product look, natural skin and fabric texture. "
) + _v3.HARD_RULES + " "
_MERGED_COMMON_INDOOR = (
    "MERGED MODE, INDOOR: this is the SAME room as the "
    "reference -- walls, windows, doors, fixtures, furniture, "
    "signs (text legible, never garbled) and layout stay "
    "recognisable and in their real relative positions; "
    "never recompose, move, delete or replace-in-place "
    "existing furniture/fixtures, never invent new windows, "
    "doors or scenery. NEVER add sky, weather, rain, sunset "
    "or outdoor scenery; only the interior light changes as "
    "the WEATHER LOCK below says, relighting the WHOLE room "
    "consistently (walls, floor, furniture, reflections, "
    "people's light). The CAMERA MOVES within the same room "
    "as the CAMERA LOCK below says. Candid smartphone "
    "snapshot: people truly present, never pasted on, "
    "natural contact shadow on floor/chair, correct "
    "perspective scale, slight phone grain, natural tones. "
    "People East Asian appearance, everyday Chinese casual "
    "clothing, face turned away/bowed/side profile/blurred, "
    "no clear front face. Added people/items must look like "
    "they were really there: matte, slightly worn, same "
    "light/colour temperature/depth of field/grain as the "
    "room, edges never glowing, no plastic/neon/new-product "
    "look, natural skin and fabric texture. "
) + _v3.HARD_RULES + " "

# No-plan fallback five (.38): people/item stagger only --
# camera + weather come from the locks appended per slot, so
# the five differ in viewpoint AND weather even without a
# planner; people stay scene-generic, never random personas.
_MERGED_FALLBACK_SHOTS = [
    ("merged_1_one_person",
     "ONE ordinary person who naturally belongs in this "
     "place (visitor/customer/passer-by as fits), LEFT zone, "
     "mid/far distance, side profile, doing what people "
     "normally do here, on an existing dry solid surface; "
     "if no such surface or people do not fit this scene, "
     "no people and one scene-fitting matte item instead."),
    ("merged_2_item_only",
     "NO people in this shot. One large matte everyday item "
     "that naturally belongs to this scene in the RIGHT "
     "foreground on an existing support, or nothing added "
     "if none fits -- camera and weather change alone "
     "differentiate the shot."),
    ("merged_3_small_group",
     "A small coherent group of 3 people who naturally "
     "belong here together (friends/family/colleagues as "
     "fits the place), CENTER-RIGHT midground, shared "
     "activity, natural spacing, different ages/clothing, "
     "not clones, not posing; if the space is small/private "
     "or no existing support fits a group, ONE person "
     "instead, or no people if people do not fit."),
    ("merged_4_empty",
     "NO people and no added item: the place itself, "
     "original people/clutter removed, existing structures "
     "exactly as they are, differentiated by camera "
     "position and weather alone."),
    ("merged_5_two_people",
     "TWO ordinary people who naturally belong here, "
     "CENTER-LEFT midground, walking/standing together in "
     "side profile with natural spacing and different "
     "clothing, on an existing dry solid surface; if "
     "people do not fit, one scene-fitting matte item "
     "instead."),
]

_PLAN_PROMPT = (
    "You are the scene planner for a photo-variation tool. Look at "
    "this base photo and judge it BEFORE any edit, in this order: "
    "first inventory what EXISTS, then decide where a person could "
    "physically stand/sit using only existing elements, then write "
    "the five shots. Reply ONLY one JSON object, no markdown, keys: "
    '"env": "indoor"|"outdoor"|"semi" (semi = covered porch / '
    "greenhouse / station canopy), "
    '"scene": short Chinese scene name, '
    '"has_road": bool (a road/street/parking area vehicles '
    'could use is visible), "has_vehicles": bool (any '
    'car/e-bike/bicycle/bus visible), '
    '"has_water": bool (open water surface visible), '
    '"narrow_pedestrian": bool (narrow alley/pedestrian '
    'street a car cannot fit through), '
    '"light": short Chinese current light, '
    '"base_weather": the reference photo weather/light class, '
    "EXACTLY one of: outdoor/semi clear_morning|midday|"
    "overcast|golden|after_rain|blue_hour|night|fog; indoor "
    "indoor_bright|indoor_warm|indoor_dim|indoor_cool. Judge "
    "from sky/light/shadows/ground wet-dry actually visible "
    "and MATCH your light text: overcast=grey diffuse light, "
    "no hard shadows (even at noon); midday=bright overhead "
    "sun with hard shadows; clear_morning=bright blue morning "
    "sun; fog=visible mist softening distance; after_rain=wet "
    "reflective ground, no rain falling. "
    '"base_light": "day"|"night"|"dusk" -- the base photo '
    "own light identity: night = dark sky/ambient lit by "
    "lamps/signs/windows; dusk = sunset/blue-hour twilight; "
    "day = everything else (indoor: judge by window light). "
    '"scene_scale": "closeup"|"normal"|"wide" -- closeup = '
    "a subject/detail fills the frame with NO surrounding "
    "environment to expand into (stone basin, teapot on a "
    "table, flower, food, texture; no street/room/landscape "
    "context visible); wide = landscape/plaza/whole building "
    "with broad environment; normal = everything between. "
    '"subject_material": short English phrase naming the '
    "main subject dominant materials/surfaces (e.g. 'wet "
    "grey rock, bamboo leaves and dark basin water', "
    "'wooden tabletop, ceramic teapot and cups'), used to "
    "continue the frame edges in closeup shots. "
    '"elements": up to 10 short Chinese names of EXISTING elements '
    "visible in the photo (ground, bridge, bench, elevator, counter, "
    "water, lotus leaves...), "
    '"stand_zones": up to 4 EXISTING support zones a person can '
    "physically use, each {\"id\":\"z1\",\"element\": Chinese name "
    "copied EXACTLY from elements,\"surface_type\": one of "
    "floor|sidewalk|path|bridge_deck|dock|boat_deck|"
    "platform_existing|steps_existing|bench_seat|chair_seat|"
    "stool_seat|sofa|elevator_cabin|elevator_front|counter_front|"
    "window_side|flat_rock|grass|sand,\"surface\": English phrase "
    "naming that existing surface,\"position\": frame zone like "
    "left-mid/center-far/right-mid,\"actions\": subset of "
    "[stand,sit,lean,walk],\"capacity\":1-4,\"scale\": person "
    "height as percent of frame height like 15-25%,\"floor\": "
    "which storey that surface belongs to (1=ground floor, "
    "2=second floor/mezzanine, 0=basement),\"anchors\": English "
    "scale anchors near that zone, e.g. 'door about 1.25x person "
    "height, railing waist-high, chair seat knee-high'}. "
    "MULTI-LEVEL scenes (atrium, mall, stairwell, split-level): "
    "identify each floor plate and its elevation FIRST. A person "
    "on floor 1 is sized against floor-1 doors/railings/furniture "
    "ONLY -- never as tall as floor-2 decorations, hanging signs "
    "or upper railings, head well below the floor-2 slab edge; a "
    "person on floor 2 stands on the floor-2 plate behind its "
    "railing, feet at that elevation, not floating between "
    "floors. Perspective: farther = smaller, nearer = larger, "
    "consistent with the zone depth. Prefer "
    "affordances of existing elements over open ground: sit on the "
    "existing bench/sofa/bar stool, stand inside the existing "
    "elevator cabin (only if doors open and interior visible) or "
    "wait in front of the closed elevator, walk on the existing "
    "bridge/path/sidewalk, stand by the existing window/counter. "
    "Water, lotus leaves, tabletops, countertops, railings, roofs, "
    "branches, signs, narrow ledges are NEVER stand_zones. If NO "
    "existing surface can support a person (e.g. lotus pond filling "
    "the frame, no bank/bridge/dock visible), stand_zones=[] -- "
    "that is a correct answer, add NO people. "
    '"forbid_zones": up to 4 {\"element\": Chinese from elements,'
    '\"surface\": English phrase,\"reason\": short} surfaces '
    "nobody may stand/sit on (water, lotus leaves, tabletop...), "
    '"add_ok": up to 5 things that would NATURALLY belong here, '
    "Chinese, "
    '"remove_ok": up to 4 things that may be removed -- ONLY '
    "original people, original animals, original vehicles, "
    "clutter/trash; NEVER main subject, buildings, furniture, "
    "fixtures, signs, landscape or any stand_zone element, "
    '"forbid": up to 5 edits that must NOT happen, Chinese, '
    '"placements": EXACTLY 5, one per slot: {\"person\":bool,'
    '\"count\":int,\"zone\": stand_zone id or null,\"action\": '
    "stand|sit|lean|walk|none,\"who\": English description of "
    "WHO the people are (person=true REQUIRED: age range, "
    "clothing, activity -- and they must be people who "
    "naturally belong to THIS scene's function: scenic-spot "
    "visitors, mall shoppers, cafe guests, street passers-by, "
    "diners, colleagues...; NEVER a profession/prop/activity "
    "unrelated to this place, never random passers-by in a "
    "private/small space)}. Person slots MUST reference a "
    "stand_zone and an action that zone allows, count within its "
    "capacity; different person slots use different (zone,action) "
    "when possible, at most 2 person slots if only one zone. "
    '"slots": EXACTLY 5 English shot sentences, 25-60 words, all '
    "clearly different, tailored to THIS scene. Each sentence "
    "names ONLY its people/item, add/remove choice, and for "
    "person slots the existing element + action (e.g. sitting "
    "on the existing bench). Do NOT write weather, light, "
    "time of day or camera position/angle in slot sentences: "
    "weather and camera are assigned by the system per slot "
    "and override anything you write. HARD RULES: (1) A person "
    "may only stand/sit/lean/walk "
    "on an EXISTING visible element listed in stand_zones, feet/"
    "body fully supported with contact shadow, correct perspective "
    "scale, mid/far ground. (2) NEVER invent stairs, a bridge, "
    "platform, deck, doorway, window, road, path, railing, steps "
    "or any architectural structure to create a place to stand -- "
    "beside an elevator with no stairs in the photo, a person "
    "stands in/on the existing elevator or on the existing floor, "
    "never on invented stairs. (3) NEVER place a person on water, "
    "lotus leaves, tabletops, railings, roofs or ledges. "
    "(4) Stagger only if stand_zones is non-empty: slot1 one "
    "person using an existing element, slot2 item-only or empty, "
    "slot3 different people/element, slot4 nothing added, "
    "slot5 person or item in another zone. GROUP: if the scene "
    "suits people and some zone capacity>=3, at least one slot "
    "(slot3 preferred) is a coherent small group of 3-4 people "
    "with a shared activity (friends/family/colleagues as fits "
    "this place); small/private spaces never get a forced "
    "crowd. Stagger counts across person slots (1 / 2 / 3-4 / "
    "0), never the same count everywhere. If stand_zones=[], "
    "ALL five slots person=false, each sentence says NO people "
    "in this shot, differentiate by small items on existing "
    "surfaces only (weather/camera are system-assigned). "
    "(5) People fit env and scene function -- indoor people "
    "are this room's own users (guests/customers/colleagues), "
    "outdoor people belong to this place; NEVER sky/weather/"
    "rain/sunset in slot sentences (system assigns weather). "
    "People East Asian, everyday Chinese clothing, back/side "
    "profile, no clear front face. Add/remove ONLY what fits; "
    "never invent structures, signs, windows or furniture; "
    "sign text and main subject untouched. "
    "(6) PHYSICAL COMMON SENSE, every slot: person height vs "
    "anchors (door ~1.25x person, railing/counter waist-to-chest, "
    "table hip-high, chair seat knee-high; sitting: feet flat on "
    "floor, eye level below standing, thighs horizontal); head "
    "never above own storey ceiling/slab; shadow direction and "
    "softness match the stated light, contact shadow under feet/"
    "seat; occlusion correct (person behind foreground objects "
    "is partly hidden, never pasted over them); reflections only "
    "on water/glass/polished floor, vertically aligned under the "
    "subject; indoor/outdoor color temperature consistent (warm "
    "lamps vs cool daylight through windows); clothing matches "
    "season and setting; people count/density plausible for the "
    "space (no crowd in a tiny room, no lone giant in a plaza). "
    "(7) PEOPLE FIT THIS SCENE: who (in placements) and the "
    "slot sentence describe the SAME people -- age, clothing "
    "and activity of people who naturally belong to this "
    "exact place, varied across slots but never random: no "
    "unrelated professions, props or activities, no crowd "
    "where the space is small/private. A group slot is ONE "
    "coherent group with a shared activity, natural spacing, "
    "different ages/clothing, not clones, not posing. NEVER "
    "default to a lone back-view person with a backpack, and "
    "NEVER default to an adult holding a child's hand; those "
    "two templates are banned unless the scene truly demands "
    "them. "
    "(8) ANTI-AI LOOK: candid phone snapshot, slight grain and "
    "softness, muted colours, real fabric wrinkles, natural "
    "skin, no plastic gloss, no oversaturation, no HDR/beauty "
    "filter; slightly blurry is fine, glossy AI is not.")

# Outdoor-weather words that must never reach an indoor slot
# sentence (planner slip guard; the indoor common block also
# forbids them, this scrubs the sentence itself).
_INDOOR_BAN_RE = re.compile(
    r"(?i)\b(sky|sunset|sunrise|golden hour|blue hour|rain|"
    r"after-rain|wet ground|snow|clouds?|overcast|twilight|"
    r"outdoor|street|garden|forest|mountain|beach)\b")
# remove_ok items naming protected things are dropped, whatever
# the planner said (measured slip: it offered removing the cafe
# counter and the stone dragon itself).
_SLOT_REMOVE_PROTECTED_RE = re.compile(
    r"(?i)\b(remov\w*|delet\w*|taking away)\b[^,.;]*?\b"
    r"(chair|table|counter|plant|furniture|fixture|sign|menu|"
    r"window|door|wall|lamp|dragon|waterfall|bridge|tree|"
    r"railing|steps?)\b[^,.;]*")

_NEG_RE = re.compile(r"(?i)\b(no|not|never|without|avoid)\b")
_DIST_RE = re.compile(
    r"(?i)\b(?:far|away)\s+from\b"
    r"|\b(?:behind|beside|near|next\s+to)\s+(?:the\s+|a\s+)?$")


def _negated_before(s, pos, dist=False):
    """Negation in the same clause before pos (Pickle
    seq1800): 'never standing on the water' is a
    prohibition, not support use. Clause-scoped so an
    earlier clause's 'no' does not exempt a later
    affirmative violation; but/however/yet also reset
    the scope ('no new bridge but add a ramp').
    Distance phrases ('far from/behind the railing')
    exempt only when dist=True, i.e. for mentions of
    existing structure absent from zones; they must not
    exempt invented structure or forbidden support
    (Pickle seq1810: 'beside the new staircase')."""
    start = max(s.rfind(c, 0, pos) for c in ",.;") + 1
    # m.end() is relative to the original slice; anchor on base
    # so two turn words cannot overshoot past a later "no"
    # (Pickle seq1812: "but wait yet no new bridge").
    base = start
    for m in re.finditer(r"(?i)\b(?:but|however|yet)\b",
                         s[base:pos]):
        start = base + m.end()
    seg = s[start:pos]
    if _NEG_RE.search(seg):
        return True
    return bool(dist and _DIST_RE.search(seg))
_BAN_SEQ_RE = re.compile(
    r"(?i)\b(?:sky|sunset|sunrise|golden hour|blue hour|rain|"
    r"after-rain|wet ground|snow|clouds?|overcast|twilight|"
    r"outdoor|street|garden|forest|mountain|beach)"
    r"(?:\s+(?:sky|sunset|sunrise|golden hour|blue hour|rain|"
    r"after-rain|wet ground|snow|clouds?|overcast|twilight|"
    r"outdoor|street|garden|forest|mountain|beach))*\b")
_REMOVABLE_RE = re.compile(
    r"(?i)\b(original\s+)?(people|person|man|woman|men|women|"
    r"animal|dog|cat|vehicle|car|clutter|trash|rubbish)\b")
_PROTECTED_NOUN = (
    r"(?:chair|table|counter|plant|furniture|fixture|sign|menu|"
    r"window|door|wall|lamp|dragon|waterfall|bridge|tree|"
    r"railing|steps?)")


def _scrub_indoor(s):
    """Indoor ban scrub that respects negation (Pickle seq1794):
    'no sky, no rain' is a prohibition, keep it verbatim instead
    of inverting it to 'no interior light'. Hyphenated compounds
    ('street-facing window') become 'outward-facing'. Affirmative
    ban phrases collapse to one 'interior light'."""
    parts = re.split(r"([,;])", s)
    out = []
    for part in parts:
        if part in (",", ";") or not _INDOOR_BAN_RE.search(part):
            out.append(part)
            continue
        m = _INDOOR_BAN_RE.search(part)
        if _NEG_RE.search(part[:m.start()]):
            out.append(part)  # negated ban = instruction to avoid
            continue
        part = re.sub(r"(?i)\b(?:sky|street|outdoor|garden)-",
                      "outward-", part)
        part = _BAN_SEQ_RE.sub("interior light", part)
        out.append(part)
    return "".join(out)


def _scrub_remove(s):
    """Protected-remove scrub that keeps removable targets
    (Pickle seq1794): 'remove original person near the table'
    must keep the person, only the protected noun phrase goes.
    A clause removing ONLY protected things becomes
    'remove clutter only'."""
    parts = re.split(r"([,.;])", s)
    out = []
    for part in parts:
        if part in (",", ".", ";") or not _SLOT_REMOVE_PROTECTED_RE.search(part):
            out.append(part)
            continue
        vm = re.search(r"(?i)\b(remov\w*|delet\w*|taking away)\b",
                       part)
        verb = vm.group(1) if vm else "remove"
        keep = _REMOVABLE_RE.findall(part)
        if not keep:
            out.append(f" {verb} clutter only" if part.startswith(" ")
                       else f"{verb} clutter only")
            continue
        # Drop locative/prep phrases naming protected nouns and
        # bare protected noun phrases; keep the removable target.
        cleaned = re.sub(
            r"(?i)\s+\b(?:near|by|beside|behind|under|on|at|from)"
            r"\s+(?:the\s+|a\s+)?" + _PROTECTED_NOUN + r"\b",
            "", part)
        cleaned = re.sub(
            r"(?i)\b(?:the\s+|a\s+)?" + _PROTECTED_NOUN +
            r"\b\s*(?:and\s+)?", "", cleaned)
        cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
        cleaned = re.sub(r"(?i)\s+and$", "", cleaned)
        out.append((" " + cleaned) if part.startswith(" ") else cleaned)
    return "".join(out)

_REMOVE_BAN = ("柜台", "桌", "椅", "建筑", "招牌", "菜单", "龙",
               "瀑布", "山", "桥", "树", "窗", "门", "墙", "灯",
               "counter", "table", "chair", "building", "sign",
               "dragon", "waterfall", "bridge", "window", "wall")


def _plan_clean_list(v, cap, ban=()):
    out = []
    if isinstance(v, list):
        for x in v:
            s = str(x).strip()[:40]
            if s and not any(b in s.lower() for b in ban):
                out.append(s)
            if len(out) >= cap:
                break
    return out


_STAND_TYPES = {
    "floor", "sidewalk", "path", "bridge_deck", "dock",
    "boat_deck", "platform_existing", "steps_existing",
    "bench_seat", "chair_seat", "stool_seat", "sofa",
    "elevator_cabin", "elevator_front", "counter_front",
    "window_side", "flat_rock", "grass", "sand"}
_STAND_ACTIONS = {"stand", "sit", "lean", "walk"}
# Person placed on a non-support surface (.25 owner: lotus pond
# person standing on the river). Negated mentions are kept.
_PERSON_ON_FORBIDDEN_RE = re.compile(
    r"(?i)\b(?:stand\w*|sit\w*|walk\w*|step\w*|balanc\w*)\b"
    r"[^,.;]*?\b(?:on|in|across|over)\s+(?:the\s+|a\s+)?"
    r"(?:water|river|lake|pond|lotus leaves?|lily pads?|"
    r"railing|tabletop|countertop|roof|branch|ledge|"
    r"windowsill|shelf|car roof)\b")
# Invented architecture to stand on (.25 owner: staircase built
# beside an elevator). Existing structure named in a stand_zone
# is fine; inventing verbs or structure absent from zones is not.
_STRUCT_WORDS = (
    "staircase|stairs|stairway|bridge|platform|deck|doorway|"
    "window|road|path|railing|steps|ramp|walkway|balcony")
_INVENT_STRUCT_RE = re.compile(
    r"(?i)\b(?:add\w*|build\w*|built|new|creat\w*|install\w*|"
    r"construct\w*)\b[^,.;]*?\b(?:" + _STRUCT_WORDS + r")\b")
_PERSON_WORD_RE = re.compile(
    r"(?i)\b(?:person|people|man|woman|men|women|visitor|"
    r"visitors|couple|child|parent|girl|boy|tourist|passerby)\b")
_NEG_PERSON_RE = re.compile(
    r"(?i)\b(?:no|without|remove original|removing original)"
    r"\b[^,.;]*?\b(?:person|people|man|woman|men|women|visitor|"
    r"visitors|couple|child|parent|girl|boy|tourist|passerby)\b")
_FORBID_FIXED = "不新增建筑结构（楼梯/桥/平台/门窗/道路/栏杆/台阶）"
_SAFE_LIGHTS = [
    "Soft morning light, NO people in this shot, main subject "
    "and every existing element untouched, calm and clean.",
    "Bright midday light, NO people in this shot, one small "
    "everyday item resting on an existing surface only.",
    "Warm late-afternoon light, NO people in this shot, "
    "clutter removed, existing structures exactly as-is.",
    "Overcast soft light, NO people in this shot, nothing "
    "added, cleaner frame, main subject untouched.",
    "Dim evening light, NO people in this shot, gentle "
    "atmosphere, no new structures or scenery invented.",
]
_SAFE_LIGHTS_INDOOR = [
    "Soft window daylight, NO people in this shot, interior "
    "exactly as-is, room and layout unchanged.",
    "Warm lamp light, NO people in this shot, one small item "
    "on an existing table surface, room untouched.",
    "Bright morning interior light, NO people in this shot, "
    "clutter removed, furniture and signs untouched.",
    "Dim closing-time lamp warmth, NO people in this shot, "
    "calm empty room, no outdoor scenery invented.",
    "Even neutral interior light, NO people in this shot, "
    "nothing added, existing windows and layout unchanged.",
]


def _clamp_scale(v):
    m = re.findall(r"\d+", str(v or ""))
    if not m:
        return "15-25%"
    lo = max(5, min(int(m[0]), 35))
    hi = max(lo, min(int(m[-1]), 35))
    return f"{lo}-{hi}%"


_SURFACE_BAN = ("water", "river", "lake", "lotus", "pond",
                "stairs", "staircase", "roof", "railing",
                "水面", "河面", "湖面", "荷叶", "莲叶", "楼梯",
                "屋顶", "栏杆")


def _safe_surface(surface, element):
    """Planner free-text surface must not smuggle a forbidden
    support (river water / invented stairs) into the placement
    lock (.34 audit). Fall back to the verified element."""
    txt = " ".join(str(surface or element).split())[:90]
    low = txt.lower()
    if any(b in low for b in _SURFACE_BAN):
        return element
    return txt


_WHO_SCENE_WORDS = (
    (("咖啡", "茶馆", "奶茶"), "cafe guests in everyday "
     "clothes, sitting/standing with drinks as people do here"),
    (("商场", "商店", "超市", "市场", "店铺"), "shoppers in "
     "everyday clothes browsing as people do in this store"),
    (("餐厅", "饭店", "食堂", "小吃"), "diners in everyday "
     "clothes at/near the tables as people do here"),
    (("酒店", "宾馆", "民宿"), "hotel guests in everyday "
     "clothes with small luggage as guests do here"),
    (("办公室", "会议室", "工位"), "colleagues in ordinary "
     "work clothes doing normal office things here"),
    (("学校", "教室", "校园"), "students/teachers in everyday "
     "clothes as people do on this campus"),
    (("景区", "公园", "景点", "广场", "湖", "山", "寺", "桥"),
     "visitors in everyday casual clothes sightseeing/"
     "strolling as people do at this place"),
    (("街道", "马路", "路口", "巷", "街"), "passers-by in "
     "everyday clothes walking as people do on this street"),
    (("车站", "地铁", "站台", "机场"), "travellers in "
     "everyday clothes waiting/walking as people do here"),
)
_WHO_BAN_RE = re.compile(
    r"(?i)backpack|holding (?:a |the )?child'?s hand|"
    r"hand in hand with (?:a |the )?child")


def _who_fallback(env, scene):
    """Scene-generic who (.38): planner who missing/short/
    template -> people who naturally belong here, NEVER a
    random persona from a pool."""
    for words, who in _WHO_SCENE_WORDS:
        if any(w in (scene or "") for w in words):
            return who
    if env == "indoor":
        return ("ordinary customers/guests who naturally belong "
                "in this indoor place, dressed for being here, "
                "doing what people normally do here")
    return ("ordinary visitors/passers-by who naturally belong "
            "at this place, dressed for being here, doing what "
            "people normally do here")


def _clean_who(raw_who, env, scene):
    who = " ".join(str(raw_who or "").split())[:220]
    if len(who) < 20 or len(who.split()) < 4 or \
            _WHO_BAN_RE.search(who):
        return _who_fallback(env, scene)
    return who


def _validate_plan(raw):
    """Structured judgement or None (.25 physical placement).
    Structural damage -> None (race backup may win); a single
    slot's semantic violation is downgraded to a safe no-people
    template, never whole-plan fallback -- fixed variants force
    people in and are worse (owner: person on river surface,
    invented staircase beside elevator)."""
    if not isinstance(raw, dict):
        return None
    env = str(raw.get("env", "")).strip().lower()
    if env not in ("indoor", "outdoor", "semi"):
        return None
    # .38 base_weather: missing/illegal never voids the plan;
    # default by env and mark unknown (assignment still
    # excludes that class + near classes).
    _bw = str(raw.get("base_weather", "")).strip().lower()
    _bw_ok = _bw in (_BASE_WEATHERS_IN if env == "indoor"
                     else _BASE_WEATHERS_OUT)
    base_weather = _bw if _bw_ok else (
        "indoor_bright" if env == "indoor" else "midday")
    base_weather_unknown = not _bw_ok
    # .38 real-run fix: planner wrote light=阴天漫射光 but
    # base_weather=midday, so fog/after_rain (near overcast)
    # were assigned and two slots came out near-copies. The
    # Chinese light text is the more reliable signal: a clear
    # keyword overrides a contradicting enum.
    _light_txt = str(raw.get("light", ""))
    _kw = ((("夜晚", "深夜", "夜色"), "night"),
           (("蓝调", "暮色", "傍晚"), "blue_hour"),
           (("黄昏", "夕阳", "落日"), "golden"),
           (("雨后", "地面湿", "湿地面"), "after_rain"),
           (("雾",), "fog"),
           (("阴天", "漫射", "灰蒙", "阴沉"), "overcast"),
           (("正午", "中午", "烈日"), "midday"),
           (("清晨", "晴朗", "晴天"), "clear_morning")) \
        if env != "indoor" else \
        ((("昏暗", "打烊", "微光"), "indoor_dim"),
         (("暖黄", "暖光", "灯光温"), "indoor_warm"),
         (("冷白", "冷光", "阴天窗"), "indoor_cool"),
         (("明亮", "阳光窗", "日光充足"), "indoor_bright"))
    for _words, _cls in _kw:
        # negation guard (QA178): 晴朗无雾 must not match fog
        def _hit(w):
            _p = _light_txt.find(w)
            while _p >= 0:
                if not any(n in _light_txt[max(0, _p - 3):_p]
                           for n in ("无", "没", "不", "非")):
                    return True
                _p = _light_txt.find(w, _p + 1)
            return False
        if any(_hit(w) for w in _words):
            if _cls != base_weather:
                base_weather = _cls
                base_weather_unknown = False
            break
    # .55 base_light: planner judgement, forced consistent
    # with the (keyword-corrected) base_weather outdoors --
    # a night enum can never carry base_light=day into the
    # weather assignment and turn the scene into daytime.
    _bl = str(raw.get("base_light", "")).strip().lower()
    if env != "indoor":
        base_light = _base_light_of(base_weather, env)
    elif _bl in ("day", "night", "dusk"):
        base_light = _bl
    else:
        base_light = _base_light_of(base_weather, env)
    _ss = str(raw.get("scene_scale", "")).strip().lower()
    scene_scale = _ss if _ss in ("closeup", "normal",
                                 "wide") else None
    subject_material = " ".join(
        str(raw.get("subject_material") or "").split())[:140]
    slots = raw.get("slots")
    if not isinstance(slots, list) or len(slots) != 5:
        return None
    if not isinstance(raw.get("stand_zones"), list) or \
            not isinstance(raw.get("placements"), list) or \
            len(raw.get("placements") or []) != 5:
        return None  # old schema: let backup model win
    elements = _plan_clean_list(raw.get("elements"), 10)
    forbid_zones = []
    for f in (raw.get("forbid_zones") or [])[:4]:
        if isinstance(f, dict) and str(f.get("surface", "")).strip():
            forbid_zones.append({
                "element": str(f.get("element", ""))[:40],
                "surface": " ".join(str(f["surface"]).split())[:80],
                "reason": str(f.get("reason", ""))[:40]})
    forbid_elements = {f["element"] for f in forbid_zones}
    zones = {}
    for z in (raw.get("stand_zones") or [])[:4]:
        if not isinstance(z, dict):
            continue
        element = str(z.get("element", "")).strip()[:40]
        stype = str(z.get("surface_type", "")).strip().lower()
        # Zone must be an EXISTING element, not invented, not a
        # banned surface type, not also a forbid zone.
        if (not element or element not in elements
                or any(b in element.lower() for b in _SURFACE_BAN)
                or stype not in _STAND_TYPES
                or element in forbid_elements
                or "新增" in element or "新建" in element):
            continue
        _acts = z.get("actions") or []
        if isinstance(_acts, str):
            _acts = [_acts]
        actions = [a for a in _acts
                   if a in _STAND_ACTIONS] or ["stand"]
        try:
            capacity = max(1, min(int(z.get("capacity", 1)), 4))
        except Exception:
            capacity = 1
        zid = str(z.get("id") or f"z{len(zones) + 1}")[:12]
        if zid in zones:  # .34: remap must not re-collide
            _n = len(zones) + 1
            while f"z{_n}" in zones:
                _n += 1
            zid = f"z{_n}"
        try:
            _fl = z.get("floor", 1)
            if isinstance(_fl, bool):
                raise ValueError("bool floor")
            floor = max(-2, min(int(_fl), 20))
        except Exception:
            floor = 1
        zones[zid] = {
            "id": zid, "element": element, "surface_type": stype,
            "floor": floor,
            "anchors": " ".join(str(z.get("anchors") or "")
                                .split())[:120],
            "surface": _safe_surface(z.get("surface"), element),
            "position": " ".join(str(z.get("position") or "mid")
                                 .split())[:30],
            "actions": actions, "capacity": capacity,
            "scale": _clamp_scale(z.get("scale"))}
    forbid = []
    for x in [_FORBID_FIXED] + _plan_clean_list(raw.get("forbid"), 6):
        if x not in forbid:
            forbid.append(x)
    forbid = forbid[:6]
    forbid_surfaces = [f["surface"] for f in forbid_zones]
    zone_surfaces = " ".join(z["surface"].lower()
                             for z in zones.values())
    if scene_scale is None:
        # No-environment fallback (.55): nowhere for a
        # person to stand outdoors = treat as closeup, so
        # expansion stays narrow and material-bound rather
        # than inventing surroundings. Indoor keeps normal
        # (room context exists even without a stand zone).
        scene_scale = ("closeup" if not zones
                       and env != "indoor" else "normal")
    if not subject_material:
        subject_material = ", ".join(elements[:4]) or \
            "the subject own material"
    clean_slots, placements, seen_za = [], [], set()
    person_slots = 0
    for i, (s_raw, p_raw) in enumerate(
            zip(slots, raw["placements"])):
        s = " ".join(str(s_raw).split())[:420]
        if len(s) < 30:
            s = (_SAFE_LIGHTS_INDOOR if env == "indoor"
                 else _SAFE_LIGHTS)[i]
        if env == "indoor":
            s = _scrub_indoor(s)
        s = _scrub_remove(s)
        p = p_raw if isinstance(p_raw, dict) else {}
        person = p.get("person") is True
        zone = zones.get(str(p.get("zone") or ""))
        action = str(p.get("action") or "none").lower()
        try:
            count = int(p.get("count", 1 if person else 0))
        except Exception:
            count = 1 if person else 0
        # Invented structure: inventing verb + structure word,
        # unless negated ("no new bridge" is an instruction).
        invented = any(
            not _negated_before(s, mm.start())
            for mm in _INVENT_STRUCT_RE.finditer(s))
        # Structure used as support but absent from zones
        # (e.g. "walking down the stairs", no stairs zone).
        # Match positions, not str.index (Pickle seq1800:
        # index('ramp') hits inside 'cramped'); negation and
        # distance phrases exempt ('far from the railing').
        if not invented and person:
            for w in ("stairs", "staircase", "bridge", "platform",
                      "railing", "ramp", "balcony"):
                if w in zone_surfaces:
                    continue
                if any(not _negated_before(s, mm.start(),
                                           dist=True)
                       for mm in re.finditer(
                           r"(?i)\b" + w + r"\b", s)):
                    invented = True
                    break
        on_forbidden = any(
            not _negated_before(s, mm.start())
            for mm in _PERSON_ON_FORBIDDEN_RE.finditer(s))
        bad = (
            (scene_scale == "closeup" and person)
            or invented
            or on_forbidden
            or (person and zone is None)
            or (person and action not in (zone or {}).get(
                "actions", []))
            or (person and count > (zone or {}).get(
                "capacity", 0))
            or (person and count < 1)
            or (not person and _PERSON_WORD_RE.search(s)
                and not _NEG_PERSON_RE.search(s))
            or (person and len(zones) == 1 and person_slots >= 2)
            or (person and (zone["id"], action) in seen_za
                and len(seen_za) < len(zones))
        )
        if bad:
            s = (_SAFE_LIGHTS_INDOOR if env == "indoor"
                 else _SAFE_LIGHTS)[i]
            person, zone, action, count = False, None, "none", 0
        if person:
            person_slots += 1
            seen_za.add((zone["id"], action))
            if not _PERSON_WORD_RE.search(s):
                s += (f" One person {action}s on {zone['surface']}, "
                      "back or side profile, no clear front face.")
            verb = {"stand": "stands on", "sit": "sits on",
                    "lean": "leans by", "walk": "walks on"}[action]
            lock = (
                f" Placement lock: the person {verb} "
                f"{zone['surface']} on floor {zone.get('floor', 1)} "
                f"({zone['position']}, {zone['scale']} of frame "
                "height"
                + (f"; scale anchors: {zone['anchors']}"
                   if zone.get("anchors") else "")
                + "), head well below that storey's ceiling/"
                "slab, never as tall as upper-floor decorations, "
                "fully supported with contact shadow matching "
                "the light direction, correct occlusion")
            if forbid_surfaces:
                lock += ("; never on " + " or ".join(forbid_surfaces))
            lock += ("; never invent stairs/bridge/platform/"
                     "doorway/window/road/railing/steps to stand on.")
            who = _clean_who(p.get("who"), env,
                             str(raw.get("scene", "")))
            lock += (f" People in this slot (exactly {count} "
                     f"{'person' if count == 1 else 'people'}, "
                     f"no more, no fewer): {who}. HARD COUNT "
                     f"CAP (.55): at most {count} "
                     f"{'person' if count == 1 else 'people'} "
                     "in the ENTIRE frame including far "
                     "background -- no extra tourists, "
                     "passers-by, crowd or silhouettes "
                     "anywhere; every original person/crowd "
                     "from the reference is removed, only "
                     "these remain. East Asian, "
                     "candid unposed posture, face turned "
                     "away/side/bowed, no clear front face; NOT "
                     "a lone back-view backpack template, NOT "
                     "an adult holding a child's hand. Added "
                     "people look really present: matte worn "
                     "clothing, natural skin/fabric, same light/"
                     "colour temperature/depth of field/grain "
                     "as the scene, edges never glowing.")
            if count >= 2:
                lock += (" GROUP COHERENCE: one coherent group "
                         "with a shared activity that fits this "
                         "place, natural spacing between them, "
                         "different ages/builds/clothing (never "
                         "clones), all on the same support zone "
                         "at consistent perspective scale/depth, "
                         "nobody extra added, nobody posing for "
                         "the camera.")
            placements.append({
                "person": True, "count": count, "zone": zone["id"],
                "action": action, "who": who,
                "surface": zone["surface"],
                "position": zone["position"],
                "scale": zone["scale"],
                "floor": zone.get("floor", 1),
                "anchors": zone.get("anchors", "")})
        else:
            lock = (" Placement lock: EMPTY SCENE, ZERO "
                    "people in this shot -- the frame is "
                    "completely empty of people: nobody in "
                    "foreground, midground or far background, "
                    "no distant pedestrians, no tourists, no "
                    "riders, no silhouettes, no faces in "
                    "windows; remove ALL original people/"
                    "crowd from the reference completely, "
                    "every one of them; the place itself is "
                    "the subject")
            if forbid_surfaces:
                lock += ("; never place anything on "
                         + " or ".join(forbid_surfaces))
            lock += ("; never invent stairs/bridge/platform/"
                     "doorway/window/road/railing/steps.")
            placements.append({
                "person": False, "count": 0, "zone": None,
                "action": "none", "who": None, "surface": None,
                "position": None, "scale": None})
        clean_slots.append(
            re.sub(r"(?i)backpack|daypack|rucksack",
                   "shoulder bag", s)
            .replace("背包", "斜挎包") + lock)
    if len(set(clean_slots)) < 5:
        # Duplicate sentences: replace dupes with safe lights
        # variants instead of discarding the whole plan (.34).
        _seen = set()
        for _i, _s in enumerate(clean_slots):
            if _s in _seen:
                _lk = clean_slots[_i].find(" Placement lock")
                clean_slots[_i] = (
                    _SAFE_LIGHTS_INDOOR if env == "indoor"
                    else _SAFE_LIGHTS)[_i] + (
                        clean_slots[_i][_lk:] if _lk >= 0 else "")
            _seen.add(clean_slots[_i])
    return {
        "env": env,
        "base_weather": base_weather,
        "base_weather_unknown": base_weather_unknown,
        "base_light": base_light,
        "scene_scale": scene_scale,
        "subject_material": subject_material,
        "weathers": _assign_weathers(env, base_weather,
                                     base_light),
        "has_road": raw.get("has_road")
        if isinstance(raw.get("has_road"), bool) else None,
        "has_vehicles": raw.get("has_vehicles")
        if isinstance(raw.get("has_vehicles"), bool) else None,
        "has_water": raw.get("has_water")
        if isinstance(raw.get("has_water"), bool) else None,
        "narrow_pedestrian": raw.get("narrow_pedestrian")
        if isinstance(raw.get("narrow_pedestrian"), bool)
        else None,
        "scene": str(raw.get("scene", ""))[:40],
        "light": str(raw.get("light", ""))[:40],
        "elements": elements,
        "stand_zones": list(zones.values()),
        "forbid_zones": forbid_zones,
        "placements": placements,
        "add_ok": [a for a in _plan_clean_list(
            raw.get("add_ok"), 5, ban=_SURFACE_BAN)
            if "背包" not in a
            and "backpack" not in a.lower()
            and "daypack" not in a.lower()],
        "remove_ok": _plan_clean_list(
            raw.get("remove_ok"), 4,
            ban=_REMOVE_BAN + tuple(
                z["element"] for z in zones.values())),
        "forbid": forbid,
        "slots": clean_slots,
    }


def _plan_parse_text(txt):
    txt = (txt or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt)
    try:
        return _validate_plan(json.loads(txt))
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        if m:
            try:
                return _validate_plan(json.loads(m.group(0)))
            except Exception:
                return None
    return None


def _vision_chat(imgs, prompt, model, key, base, timeout,
                 max_tokens=1800, temperature=0.6, max_side=768,
                 extra=None, stream=False):
    """One Agnes chat-vision call, 1..n images. Returns text.
    Shared by planner (.23) and visual review gate (.25).
    .33: extra merges into the payload (thinking switch; core
    fields below win, extra cannot hijack model/messages);
    stream=True parses SSE, concatenating delta.content and
    ignoring reasoning_content, with a plain-JSON fallback if
    an endpoint answers non-SSE despite stream=true."""
    import base64 as _b64
    import urllib.request as _ur
    from providers import _urlopen as _p_urlopen
    content = [{"type": "text", "text": prompt}]
    for img in imgs:
        small = img.convert("RGB").copy()
        small.thumbnail((max_side, max_side))
        buf = _io.BytesIO()
        small.save(buf, "JPEG", quality=80)
        uri = ("data:image/jpeg;base64,"
               + _b64.b64encode(buf.getvalue()).decode())
        content.append({"type": "image_url",
                        "image_url": {"url": uri}})
    payload = dict(extra or {})
    payload.update({
        "model": model, "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": [{"role": "user", "content": content}]})
    if stream:
        payload["stream"] = True
    body = json.dumps(payload).encode()
    headers = {"Authorization": "Bearer " + key,
               "Content-Type": "application/json"}
    if stream:
        headers["Accept"] = "text/event-stream"
    req = _ur.Request(
        base.rstrip("/") + "/chat/completions", data=body,
        headers=headers)
    _bump_quota_file("agnes-judge")
    if not stream:
        with _p_urlopen(req, timeout) as resp:
            d = json.loads(resp.read(2_000_000))
        return d["choices"][0]["message"]["content"]
    parts, plain, total = [], [], 0
    deadline = time.monotonic() + timeout
    with _p_urlopen(req, timeout) as resp:
        for raw in resp:
            total += len(raw)
            if total > 8_000_000:
                raise ValueError("vision stream too large")
            if time.monotonic() > deadline:
                raise TimeoutError("vision stream timeout")
            line = raw.decode("utf-8", "replace").strip()
            if not line or line.startswith(":"):
                continue  # blank / SSE comment heartbeat
            if not line.startswith("data:"):
                # SSE field lines (event:/id:/retry:) are not
                # content; anything else may be a plain-JSON
                # body from an endpoint ignoring stream=true.
                if line.split(":", 1)[0] in ("event", "id",
                                             "retry"):
                    continue
                plain.append(line)
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                d = json.loads(data)
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            if d.get("error"):
                # In-stream error frame (429/quota/auth after
                # HTTP 200): surface it so fallback routes and
                # 429 handling see a real failure, not "no
                # content" after the full window.
                err = d["error"]
                msg = err.get("message") if isinstance(
                    err, dict) else str(err)
                raise ValueError(
                    f"vision stream error: {msg}"[:200])
            choices = d.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                continue
            choice = choices[0]
            delta = choice.get("delta") or {}
            text = delta.get("content")
            if not text:
                text = (choice.get("message") or {}).get(
                    "content")
            if isinstance(text, list):  # content-parts form
                text = "".join(
                    p.get("text", "") for p in text
                    if isinstance(p, dict))
            if text:
                parts.append(text)
            # reasoning_content deliberately ignored (.33)
    if parts:
        return "".join(parts)
    if plain:  # endpoint ignored stream=true, answered JSON
        d = json.loads("".join(plain))
        if isinstance(d, dict) and d.get("error"):
            err = d["error"]
            msg = err.get("message") if isinstance(
                err, dict) else str(err)
            raise ValueError(f"vision error: {msg}"[:200])
        return d["choices"][0]["message"]["content"]
    raise ValueError("vision stream: no content")


def _plan_call(img, model, key, base, timeout, extra=None):
    plan = _plan_parse_text(_vision_chat(
        [img], _PLAN_PROMPT, model, key, base, timeout,
        max_tokens=JUDGE_MAX_TOKENS, temperature=0.2,
        max_side=JUDGE_MAX_SIDE, extra=extra, stream=True))
    if plan is not None:
        plan["model"] = model
        plan["endpoint"] = urlparse(base).hostname
    return plan


# --- visual review gate (.25, owner 2026-12-26: person standing
# on river surface; invented staircase beside elevator). After
# generation, a vision model compares base vs output: support,
# water, scale, indoor sky, invented structure. Hard fail ->
# one auto redraw with a fix sentence; still bad -> needs_review.
# Timeout/error -> unverified, shown in UI, never silent, never
# blocks the group (fail-open by spec, unlike face gate).
# .33: same judge combo as planner (thinking+1280+stream,
# temperature 0) dual-fired with the fast variant; window
# widened 10s -> 22s with a 16s soft deadline. Reviews run
# in-slot parallel with sibling generation (semaphore 3) and
# inside the auto-redraw budget, so the held-fast rule caps
# the typical tail at the soft deadline, not the full window.
REVIEW_WAIT_S = _env_float("PHOTO_FIVE_REVIEW_WAIT_S", 24, 8, 60)
REVIEW_THINK_SOFT_S = _env_float(
    "PHOTO_FIVE_REVIEW_THINK_SOFT_S", 18, 4, 58)
REVIEW_FAST_DELAY_S = _env_float(
    "PHOTO_FIVE_REVIEW_FAST_DELAY_S", 15, 4, 50)
REVIEW_FN = None  # injectable: fn(base, out, ctx)->verdict|None
_REVIEW_SEM = threading.BoundedSemaphore(3)
_REVIEW_CHECKS = ("support", "water", "scale", "indoor_sky",
                  "new_structure", "floor", "ai_look",
                  "weather", "people_fit", "traffic")
# .38 new checks: a verdict missing them (old mock / older
# model habit) degrades those two to uncertain, never voids
# the whole review; the original seven stay required.
_REVIEW_NEW_CHECKS = ("weather", "people_fit", "traffic")
_REVIEW_FIX = {
    "visual_support": "REDRAW FIX: place the subject only on an "
    "existing solid surface from the reference (existing floor, "
    "pavement, path, bench, bridge or elevator), feet/body fully "
    "supported with contact shadow, different zone than before.",
    "visual_water": "REDRAW FIX: nobody on the water surface or "
    "lotus leaves; place the subject on the existing bank, dock, "
    "bridge or path visible in the reference, or add no person.",
    "visual_scale": "REDRAW FIX: subject in mid/far ground at "
    "correct perspective scale versus doors/benches/railings, "
    "never extreme foreground, never giant or tiny.",
    "visual_indoor_sky": "REDRAW FIX: indoor scene, remove any "
    "sky/weather/outdoor scenery; vary only window daylight and "
    "lamp warmth through existing windows.",
    "visual_floor": "REDRAW FIX: correct storey and scale -- "
    "person feet on their own floor plate, height sized against "
    "that floor's doors/railings/furniture (door ~1.25x person), "
    "head below that storey's slab, never as tall as upper-floor "
    "decorations, not floating between floors.",
    "visual_ai_look": "REDRAW FIX: too AI-looking -- remake as "
    "a candid phone snapshot: slight grain/softness, muted "
    "colours, real fabric wrinkles, natural skin, no plastic "
    "gloss, no oversaturation/HDR/beauty filter, believable "
    "shadow; slightly blurry is fine.",
    "visual_weather": "REDRAW FIX: weather/light too similar "
    "to the reference (or target weather not obvious): move "
    "the camera further, push the assigned weather much "
    "harder (sky/light colour, shadows, ground wet/dry, "
    "colour temperature), change subject position zone -- "
    "the result must differ from the reference at thumbnail "
    "size, never look like a copy of it.",
    "visual_people_fit": "REDRAW FIX: people must belong to "
    "this scene's function (its own visitors/customers/"
    "passers-by), exactly the intended count, one coherent "
    "group with shared activity and natural spacing if "
    "several, different ages/clothing, no random unrelated "
    "people, no clones, no posing.",
    "people_count": "REDRAW FIX: WRONG PEOPLE COUNT -- "
    "remove every original person/crowd and every extra "
    "person; the frame must be completely empty of people "
    "if the intended count is 0, or contain exactly the "
    "intended people and nobody else anywhere including "
    "the far background.",
    "dark_edge_wedge": "REDRAW FIX: remove the dark "
    "wedge/border along the frame edge -- the photo fills "
    "the whole frame edge to edge, scene content continues "
    "to every edge, no black triangle, frame or vignette "
    "border.",
    "too_similar_to_base": "REDRAW FIX: too similar to the "
    "reference photo: move the camera position/angle/"
    "distance clearly, push the assigned weather/light much "
    "further from the reference, and put the subject in a "
    "different position zone -- thumbnail-clearly different "
    "from the reference, never a copy of it.",
    "visual_traffic": "REDRAW FIX: the same vehicle(s) as "
    "the reference stayed in the same place/colour -- remove "
    "all original vehicles and follow the TRAFFIC LOCK: "
    "empty road or different everyday vehicles in different "
    "positions/colours, plates unreadable.",
    "visual_new_structure": "REDRAW FIX: do NOT invent stairs, "
    "bridge, platform, door, window, road or railing; use only "
    "structures and surfaces already in the reference (existing "
    "floor, pavement, bench, bridge, elevator), different zone.",
}
_REVIEW_PROMPT = (
    "You are a strict photo-edit inspector. Image 1 is the "
    "REFERENCE base photo. Image 2 is an edited version of it "
    "(mode={mode}: merged=same place/scene identity locked, "
    "but camera viewpoint AND weather/light changed per slot; "
    "locked/multi are legacy names for the same merged mode). "
    "Scene env judged "
    "earlier: {env}. This slot intended: {hint}. Judge ONLY "
    "these checks on image 2, comparing with image 1: "
    "1. support: every added person/item rests on a real surface "
    "with full contact and contact shadow. FAIL if floating, "
    "hovering, straddling a pipe/rim/ledge/railing, or pasted-on. "
    "Using EXISTING elements is CORRECT and must pass: person "
    "inside the existing elevator, sitting on the existing "
    "bench/chair, walking on the existing bridge/path, standing "
    "by the existing window/counter, on existing floor/pavement. "
    "2. water: FAIL if a person/item stands or sits ON a water "
    "surface or lotus leaves with nothing under them. Pass if "
    "swimming/wading, or on an existing boat/dock/bridge/stepping "
    "stones visible in image 1. A reflection is not support. "
    "3. scale: FAIL if a person/item is clearly giant or tiny "
    "versus doors, benches, railings, or extreme foreground "
    "breaking perspective; also FAIL for furniture-proportion "
    "errors (sitting person floating above seat, feet not on "
    "floor, table/chair at wrong body height), shadow direction "
    "contradicting the light, missing contact shadow, wrong "
    "occlusion (pasted over foreground), reflection not aligned "
    "under subject, indoor/outdoor color-temperature clash, "
    "season-wrong clothing, or implausible people density. "
    "High viewpoint over a floor/plaza: FAIL a giant "
    "figure floating mid-air in foreground -- people on "
    "the floor far below must be small with feet on the "
    "floor plane. "
    "4. indoor_sky: only if indoor (env=indoor, or clearly "
    "indoor when unknown): FAIL if sky, sunset, rain, weather "
    "or outdoor scenery was added, or a new window/opening "
    "appeared. Light through EXISTING windows and lamp warmth "
    "pass. Outdoor/semi: result na. "
    "5. new_structure: FAIL if image 2 contains a building "
    "structure absent from image 1: stairs, bridge, platform, "
    "ramp, door, window, road, railing, wall -- even if a person "
    "stands on it plausibly. Example fail: a new staircase built "
    "beside an elevator to stand a person on. Allowed: people, "
    "small movable items, light/weather (outdoor), removal of "
    "original people/clutter. In multi mode, if another "
    "viewpoint could plausibly reveal it, use uncertain. "
    "Also FAIL: invented beach/shore/sandbar/bench/posts "
    "at a water edge where image 1 has open water, or any "
    "foreground surface type changed (water->land). "
    "6. floor: multi-level/atrium/stairwell scenes: FAIL if a "
    "person is on the wrong storey elevation, floating between "
    "floors, head above their storey slab/ceiling, taller than "
    "the door beside them, or as tall as upper-floor decorations/"
    "hanging signs while standing on a lower floor. Single-level "
    "scene: na. "
    "7. ai_look: FAIL if the added people/items or whole frame "
    "look obviously AI-generated: plastic/waxy skin, glossy "
    "over-smooth surfaces, oversaturated colours, HDR glow, "
    "beauty-filter faces, fake painted shadow, or the generic "
    "template look (lone back-view person with backpack, adult "
    "holding a child's hand as a stock pose). Added people/"
    "items specifically: FAIL on plastic/glossy surfaces, "
    "glowing or haloed edges, floating/pasted feel, or "
    "sharpness/grain clearly inconsistent with the background "
    "-- added things must look like they were really there, "
    "matte and slightly worn, same light/colour temperature/"
    "depth of field as the scene. Slight blur, grain and "
    "muted phone-photo softness PASS -- do not fail for low "
    "resolution alone. "
    "8. weather: the hint names this slot's target weather and "
    "the reference base_weather. FAIL if image 2 weather/light "
    "still looks like the reference weather class (or a near "
    "class), or the target weather is not obvious at "
    "thumbnail size (sky/light colour, shadows, ground "
    "wet/dry, colour temperature); indoor: FAIL if the "
    "interior light state is not clearly different from the "
    "reference. DAY/NIGHT IDENTITY (.55): if the hint "
    "base_light=night, FAIL any daylight/sunset/blue-sky "
    "result -- it must stay night (dark sky, lamps/signs "
    "lit); if base_light=day, FAIL any full-night result "
    "(black sky, scene lit only by lamps) -- but dusk "
    "targets (golden/blue_hour) are NOT night and pass "
    "the identity check when they read as dusk (.56: "
    "generation spec and this judge pulled opposite ways "
    "on day-base blue_hour). "
    "Semantic criteria: target fog FAILs if distance is "
    "crisp/clear or blue sky/hard shadows show (fog must "
    "visibly shorten visibility); target blue_hour FAILs "
    "if the sky is pale noon blue, exposure is daytime-"
    "bright, lamps are off, or hard sun shadows show; "
    "it also FAILs if crushed to full-night black with "
    "no readable blue ambient (blue hour is deep-blue "
    "dusk with lights on, detail readable). ALSO "
    "FAIL (copy/distinct): camera viewpoint, "
    "weather AND subject position almost all the same as "
    "image 1, i.e. it looks like the original photo copied "
    "rather than a new shot of the same place. "
    "9. people_fit: FAIL if added people do not belong to "
    "this scene's function (unrelated profession/prop/"
    "activity, random people in a private/small space), or a "
    "group is incoherent/cloned/posing, or clearly more "
    "people than intended in the hint. Count only people: "
    "ignore animals/birds/cats entirely. COUNT IS HARD "
    "(.55): count EVERY person in the whole frame including "
    "tiny distant background figures and leftover original "
    "crowd -- one extra FOREGROUND/midground person FAILs, "
    "and a background crowd beyond the intended count "
    "FAILs too; there is no distant-passer-by exemption. "
    "na ONLY when intended count is 0 AND image 2 has no "
    "people at all; intended 0 with people present = FAIL, "
    "even one tiny distant figure. "
    "10. traffic: FAIL if a vehicle/boat from image 1 (same "
    "colour/model) is still in the same position in image 2 "
    "-- vehicles are movable and must change/disappear "
    "between shots. Different vehicles/positions/colours, "
    "empty road, or no vehicles in image 1: pass/na. "
    "No person/item added: support/water/scale/floor/"
    "people_fit = na; still check 4, 5, 8 and 10. Only clear "
    "violations are fail; if unsure "
    "use uncertain, do not guess. Reply ONLY one JSON object: "
    '{{"env_seen":"indoor|outdoor|semi|unknown","people":0,'
    '"checks":{{"support":{{"result":"pass|fail|na|uncertain",'
    '"confidence":0.0,"evidence":"short Chinese"}},'
    '"water":{{...}},"scale":{{...}},"indoor_sky":{{...}},'
    '"new_structure":{{...}},"floor":{{...}},'
    '"ai_look":{{...}},"weather":{{...}},'
    '"people_fit":{{...}},"traffic":{{...}}}}}}'
)


def _validate_review(raw):
    """Verdict dict or None. Server derives hard fails; model
    self-reported totals are never trusted."""
    if not isinstance(raw, dict):
        return None
    checks = raw.get("checks")
    if not isinstance(checks, dict):
        return None
    out, hard, uncertain = {}, [], []
    for name in _REVIEW_CHECKS:
        c = checks.get(name)
        if not isinstance(c, dict):
            if name in _REVIEW_NEW_CHECKS:
                c = {"result": "uncertain", "confidence": 0,
                     "evidence": "新检缺失，降为不确定"}
            else:
                return None
        result = str(c.get("result", "")).lower()
        if result not in ("pass", "fail", "na", "uncertain"):
            if name in _REVIEW_NEW_CHECKS:
                result = "uncertain"
            else:
                return None
        try:
            conf = float(c.get("confidence", 0))
            if isinstance(c.get("confidence"), bool) or \
                    not math.isfinite(conf):
                conf = 0.0  # inf/nan never high-confidence
            conf = max(0.0, min(conf, 1.0))
        except Exception:
            conf = 0.0
        evidence = str(c.get("evidence", ""))[:60]
        if result == "fail" and (conf < 0.65 or not evidence):
            result = "uncertain"
        out[name] = {"result": result, "confidence": conf,
                     "evidence": evidence}
        if result == "fail":
            hard.append("visual_" + name)
        elif result == "uncertain":
            uncertain.append("visual_uncertain_" + name)
    return {"checks": out, "hard_fails": hard,
            "uncertain": uncertain,
            "env_seen": str(raw.get("env_seen", ""))[:12],
            "people": raw.get("people")}


def _review_parse_text(txt):
    txt = (txt or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt)
    try:
        return _validate_review(json.loads(txt))
    except Exception:
        m = re.search(r"\{.*\}", txt, re.S)
        if m:
            try:
                return _validate_review(json.loads(m.group(0)))
            except Exception:
                return None
    return None


def _plan_scene(img, timeout=None, cancel_event=None):
    """Judge (.34): t0 thinking only; fast (no thinking
    extra, different key) fires only on thinking error or
    hang past PLAN_FAST_DELAY_S, .cn first
    (owner network: .cn通, .com/relay不通, measured
    2026-12-26; relay skipped, it forwards image gen only).
    Thinking valid in-window wins; fast held to the soft
    deadline (see PLAN_WAIT_S design note); agnes-2.5-flash
    delayed backup (+6s, retirement risk, never primary) and
    a .com fast hedge (+10s) fire only if nothing valid yet,
    or at once if both primaries errored. None on any
    failure/timeout -> fixed five variants."""
    if PLAN_FN is not None:
        return _validate_plan(PLAN_FN(img))
    if timeout is None:
        timeout = PLAN_WAIT_S
    prov = _AG(timeout=timeout)
    if not prov.available() or not PLAN_MODELS:
        return None
    bases = [b for b in prov.bases if "workers.dev" not in b]
    bases.sort(key=lambda b: 0 if b.endswith(".cn/v1") else 1)
    if not bases:
        return None
    deadline = time.monotonic() + timeout
    model = PLAN_MODELS[0]
    keys = prov.keys

    def _mk(m, key, base, extra):
        def _fn():
            left = deadline - time.monotonic()
            if left <= 0.5:
                raise TimeoutError("planner timeout")
            plan = _plan_call(img, m, key, base, left,
                              extra=extra)
            if plan is None:
                raise ValueError("plan parse/validate failed")
            return plan
        return _fn

    routes = [
        {"fn": _mk(model, keys[0], bases[0],
                   _judge_extra(model)),
         "prio": 0, "delay": 0.0, "label": "thinking"},
        {"fn": _mk(model, keys[1 % len(keys)], bases[0], None),
         "prio": 1, "delay": PLAN_FAST_DELAY_S
         * timeout / PLAN_WAIT_S if PLAN_WAIT_S else timeout,
         "label": "fast"},
    ]
    if len(PLAN_MODELS) > 1:
        routes.append(
            {"fn": _mk(PLAN_MODELS[1],
                       keys[2 % len(keys)], bases[0], None),
             "prio": 2, "delay": 19.0 * timeout / PLAN_WAIT_S
             if PLAN_WAIT_S else timeout,
             "label": "backup-" + PLAN_MODELS[1]})
    if len(bases) > 1:
        routes.append(
            {"fn": _mk(model, keys[0], bases[1], None),
             "prio": 2, "delay": 19.0 * timeout / PLAN_WAIT_S
             if PLAN_WAIT_S else timeout,
             "label": "fast-alt-base"})
    soft = PLAN_THINK_SOFT_S * timeout / PLAN_WAIT_S \
        if PLAN_WAIT_S else timeout
    try:
        plan, label = _race_judge(
            routes, max_wait=timeout, soft_wait=soft,
            cancel_event=cancel_event)
    except Exception:
        return None
    plan["judge"] = label
    return plan


# Indoor common block: replaces the sky/weather common when the
# planner judged indoor. Baseline rules (composition lock, people
# rules, HARD_RULES) unchanged; only the light vocabulary and the
# no-sky guarantee differ.
_INDOOR_COMMON_LOCKED = (
    "Keep the exact same camera angle, composition and geometry "
    "as the reference image: every existing wall, window, door, "
    "fixture, furniture piece, sign, object and background element "
    "stays in exactly the same place, same shape and proportions; "
    "any visible sign/menu text stays legible and unaltered. This "
    "is an INDOOR scene: NEVER add sky, weather, rain, sunset, "
    "outdoor scenery or new windows; the view through existing "
    "windows stays plausible and secondary. Vary only the "
    "interior light as described below -- window daylight "
    "direction/softness, lamp warmth, time-of-day feel -- and "
    "relight the WHOLE room consistently for it: walls, floor, "
    "furniture, reflections and people's light all match, no "
    "pasted-on layer. Candid smartphone snapshot taken on the "
    "spot: people truly present, never pasted on, natural contact "
    "shadow on floor/chair, correct perspective scale, clothing "
    "detail visible, slight phone-photo grain, natural snapshot "
    "tones, not a cinematic poster. People default to East Asian "
    "appearance with everyday Chinese casual clothing. Every "
    "person's face is turned away, bowed, in side profile or "
    "softly blurred; nobody looks at the camera and no clear "
    "front face is visible. "
)
_INDOOR_COMMON_MULTI = (
    "Use the reference image ONLY to identify this exact indoor "
    "place and its existing walls, windows, fixtures, furniture, "
    "signs and layout; do not invent elements from another place. "
    "Re-render the ENTIRE room as a brand-new candid smartphone "
    "photo taken in this same room from a different camera "
    "position, in different interior light as described. This is "
    "an INDOOR scene: NEVER add sky, weather, rain, sunset or "
    "outdoor scenery; vary window daylight and lamp warmth only. "
    "People East Asian appearance with everyday Chinese casual "
    "clothing, no clearly visible front face (back, side profile, "
    "bowed head or softly blurred), lit by the same room light, "
    "natural contact shadow, correct perspective scale, "
    "phone-photo grain and color. Any sign/menu text visible and "
    "in focus must match the reference exactly, never garbled. "
    "No watermark, no pasted-on look. "
)


_TRAFFIC_KW = ("马路", "街道", "车道", "停车", "汽车", "车辆",
               "公路", "路口", "道路", "人行横道", "交通灯",
               "街口", "road", "street", "car")


def _traffic_keyword_ok(plan):
    """QA180: keyword fallback when has_road/has_vehicles are
    None. Scan scene/elements/add_ok only (remove_ok names
    what to delete), negation prefix must not hit."""
    txt = " ".join([str(plan.get("scene", ""))]
                   + list(plan.get("elements") or [])
                   + list(plan.get("add_ok") or [])).lower()
    for k in _TRAFFIC_KW:
        if k.isascii():
            m = re.search(r"\b" + k + r"\b", txt)
            if not m:
                continue
            p = m.start()
            _prev = txt[max(0, p - 12):p].split()[-2:]
            if any(w in ("no", "not") for w in _prev):
                continue
            return True
        for m in re.finditer(re.escape(k), txt):
            p = m.start()
            if not any(n in txt[max(0, p - 4):p]
                       for n in ("无", "没", "不", "非",
                                 "no ", "not ")):
                return True
    return False


class FusionJob:
    def __init__(self, job_id, workdir, mode="merged", gates_enabled=True,
                 speed_tier="quality", plan_enabled=True):
        # Owner seq1508: gates always on, no switch (page/env/
        # param all ignored); they only flag needs_review and
        # never block zip download (Pickle seq1509).
        self.gates_enabled = True
        self.id = job_id
        self.dir = workdir
        # .38 merged mode only: legacy locked/multi/illegal
        # all map to merged (old pages/tests keep working).
        self.mode = "merged"
        # .16: 稳质档 quality (Agnes 3-key race, CF hedge only)
        # is the default; 最快档 fast (CF-first) is opt-in.
        self.speed_tier = speed_tier if speed_tier in (
            "quality", "fast") else "quality"
        # .23 scene planner (owner 2026-12-26): judge indoor/
        # outdoor + add/remove fit before generating; UI toggle
        # or PHOTO_FIVE_PLAN=off returns to fixed variants.
        self.plan_enabled = bool(plan_enabled) and os.environ.get(
            "PHOTO_FIVE_PLAN", "on").strip().lower() not in (
            "off", "0", "none")
        self._plan = None
        self._phone_picks = _pick_phone_profiles(job_id)
        self._plan_done = threading.Event()
        # Pickle seq1794: once slot wait times out (or job is
        # cancelled) the plan is aborted; a late worker result
        # must be discarded, never written over the fallback the
        # first round actually ran with. _plan_lock serializes
        # worker commit vs timeout abort + meta plan writes.
        self._plan_aborted = False
        self._plan_lock = threading.Lock()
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
        shots = _MERGED_FALLBACK_SHOTS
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
                     "plan": {"status": ("pending" if self.plan_enabled
                                         else "off")},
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
                with open(tmp, "w", encoding="utf-8") as fh:
                    json.dump(snap, fh, ensure_ascii=False)
                os.replace(tmp, os.path.join(self.dir, "meta.json"))
        except Exception as e:  # noqa: BLE001 - must not kill job
            # Not silent (Cue seq1463): surface on stderr; the
            # in-memory meta stays authoritative for the poller.
            print(f"photo-five: meta persist failed job={self.id}: "
                  f"{e!r}", file=sys.stderr)

    def prepare(self, raw):
        from PIL import ImageOps as _ImageOps
        _im = _Image.open(_io.BytesIO(raw))
        if _im.size[0] * _im.size[1] > 40_000_000:
            raise ValueError("底图像素过大（上限4000万像素）")
        _im = _ImageOps.exif_transpose(_im)
        if _im.mode in ("RGBA", "LA", "P"):
            _bg = _Image.new("RGB", _im.size, (255, 255, 255))
            _rgba = _im.convert("RGBA")
            _bg.paste(_rgba, mask=_rgba.split()[-1])
            img = _bg
        else:
            img = _im.convert("RGB")
        img.save(os.path.join(self.dir, "orig.jpg"),
                 quality=88)  # .34: was full-size PNG, slow+disk
        # .35 (Pickle seq1837): drop the pre-.34 orig.png
        # duplicate residue in this job dir (same base photo,
        # full-size PNG left behind by older versions).
        try:
            os.remove(os.path.join(self.dir, "orig.png"))
        except OSError:
            pass
        w, h = img.size
        scale = min(1.0, 1280 / max(w, h))  # .15 fastest: output
        # is 1K-capped and uploads <=1024, a 2400px working base
        # only taxed resize/gate CPU per slot
        self.base = img.resize((max(1, int(w * scale)),
                                    max(1, int(h * scale))),
                               _Image.LANCZOS) if scale < 1 else img
        self.orig = self.base.copy()
        self._base_light_est = _estimate_base_light(self.base)
        self.meta["base_light_est"] = self._base_light_est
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
                self._bump_quota("agnes")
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
                    max_wait=45.0,
                    cancel_event=self.cancel_event).convert("RGB")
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

    def _slot_weather(self, i):
        plan = getattr(self, "_plan", None)
        if plan and plan.get("weathers"):
            return plan["weathers"][i]
        # .55: plan failed on a night base -> night five,
        # never the day fallback that erased night identity.
        if getattr(self, "_base_light_est", "day") == "night":
            return _FALLBACK_WEATHERS_NIGHT[i]
        return _FALLBACK_WEATHERS[i]

    def _intended_people(self, i):
        """Intended people count for slot i (.55 count
        lock/gate): plan placement, else fallback stagger
        1/0/3/0/2."""
        plan = getattr(self, "_plan", None) or {}
        _pl = plan.get("placements") or []
        if i < len(_pl) and isinstance(_pl[i], dict):
            return int(_pl[i].get("count") or 0) \
                if _pl[i].get("person") else 0
        return (1, 0, 3, 0, 2)[i]

    def _weather_camera_locks(self, i):
        """WEATHER LOCK + CAMERA LOCK for slot i (.38): system-
        assigned, appended after the shot sentence so they
        override any light/camera the planner wrote. Redraw
        of the same slot keeps the same weather/camera."""
        plan = getattr(self, "_plan", None)
        env = plan["env"] if plan else None
        wid = self._slot_weather(i)
        spec = _WEATHER_SPEC.get(wid, wid)
        locks = (f" WEATHER LOCK ({wid}): {spec}. This weather "
                 "must look obviously different from the "
                 "reference weather at thumbnail size; override "
                 "any conflicting light description above; "
                 "relight the whole frame for it.")
        if not plan:
            locks += (" If the reference already looks like "
                      "this weather, shift time/hue/wetness "
                      "until thumbnail-clearly different. If "
                      "the reference is indoor/no-sky, "
                      "translate this to the equivalent "
                      "interior light state and never invent "
                      "sky/weather/outdoor scenery.")
        _scale = (plan or {}).get("scene_scale")
        cam = (_CAMERA_LOCKS_CLOSEUP if _scale == "closeup"
               else _CAMERA_LOCKS_INDOOR if env == "indoor"
               else _CAMERA_LOCKS)[i]
        _pick = self._phone_picks[i]
        _desc = _pick['desc']
        if wid in ("clear_morning", "midday", "overcast",
                   "fog", "after_rain", "day_rain",
                   "bright_haze", "indoor_bright",
                   "indoor_cool", "soft_diffuse_ceiling",
                   "bright_window", "cool_overcast_window"):
            _desc = _desc.split(", night-lift")[0] + (
                ", no night-lift in this daylight scene)")
            _pick = dict(_pick, params=dict(
                _pick["params"], night_lift=0.0))
            self._phone_picks[i] = _pick
        locks += (f" {_desc}. This phone "
                  "profile's rendering must be visible "
                  "alongside the weather and viewpoint.")
        # .54 exposure floor (Pickle seq1972): v53 slot4
        # (night weather + ISO63 + fg occlusion) crushed to
        # night-black shadows against day-lit facades.
        _day = wid in ("clear_morning", "midday", "overcast",
                       "fog", "after_rain", "day_rain",
                       "bright_haze", "golden",
                       "bright_window",
                       "cool_overcast_window",
                       "soft_diffuse_ceiling",
                       "mixed_lamp_daylight", "golden_window")
        _mode = ("daytime" if _day else
                 "dusk" if wid in ("blue_hour", "warm_lamp")
                 else "night")
        _pick = dict(self._phone_picks[i],
                     exposure_mode=_mode)
        self._phone_picks[i] = _pick
        if _mode == "daytime":
            locks += (" EXPOSURE FLOOR LOCK: this is a "
                      "DAYTIME slot -- shadows NEVER "
                      "night-black, shadow detail readable, "
                      "sky (if visible) stays daytime "
                      "blue/grey/golden, overall "
                      "exposure like a normal phone daytime "
                      "snapshot; no night darkness anywhere "
                      "unless night weather is assigned.")
        else:
            locks += (" EXPOSURE FLOOR LOCK: even in "
                      "dusk/night light, shadows are never "
                      "crushed to pure black -- shadow "
                      "detail stays readable, practical "
                      "lights keep the scene legible, phone "
                      "night-lift brightens the dark areas.")
        locks += (" TEXT MARGIN LOCK: the main sign/text "
                  "stays FULLY inside the frame with a clear "
                  "margin on every side -- every character "
                  "complete, never cropped by a frame edge, "
                  "never touching the edge; pull back or "
                  "shift the viewpoint rather than cut text.")
        if _scale == "closeup":
            _mat = (plan or {}).get("subject_material") or \
                "the subject own material"
            locks += (
                f" VIEWPOINT PRE-WARP {i + 1}/5 CLOSEUP: "
                "the extension margin is NARROW and must "
                f"continue the SAME material ({_mat}) "
                "flowing outward -- more of the same "
                "surface/texture only; NEVER invent a "
                "building, street, room, sky, landscape, "
                "people, vehicles or any new scene element "
                "around the subject; the subject keeps its "
                "exact shape and fills the frame; slots "
                "differ by crop angle, light and focal "
                "feel only; no trapezoid/border edge "
                "visible -- one seamless real photo.")
        else:
            locks += (f" {_WARP_LOCKS[i]}")
        # .55 hard people-count lock on EVERY slot (plan or
        # fallback): v54 mountain/plaza crowds ignored the
        # placement sentence alone.
        _cnt = self._intended_people(i)
        if _cnt == 0:
            locks += (" PEOPLE COUNT LOCK: ZERO people -- "
                      "the frame is completely empty of "
                      "people; remove ALL original people/"
                      "crowd completely; no tourists, "
                      "passers-by, riders, silhouettes or "
                      "faces anywhere, foreground to far "
                      "background.")
        else:
            locks += (f" PEOPLE COUNT LOCK: exactly "
                      f"{_cnt} "
                      f"{'person' if _cnt == 1 else 'people'}"
                      " in the ENTIRE frame, no more -- "
                      "remove all original people/crowd; "
                      "no extra tourists, passers-by or "
                      "background crowd anywhere.")
        locks += (f" {cam}. Same place, same layout "
                  "recognisable from the new viewpoint; sign "
                  "text readable, never garbled; do not keep "
                  "the reference camera angle.")
        if not plan:
            locks += (" Indoor room: move within the same "
                      "room only, layout unchanged.")
        # .55 day/night identity lock (replaces the old
        # daylight override that turned night bases into
        # day): assignment already draws only same-identity
        # weathers; this lock stops the model drifting
        # across the line anyway.
        _bl = (plan or {}).get("base_light") or (
            _base_light_of(plan.get("base_weather"), env)
            if plan else getattr(self, "_base_light_est",
                                 "day"))
        if env != "indoor" and _bl == "night":
            locks += (" NIGHT IDENTITY LOCK: the reference "
                      "is a NIGHT scene and this shot stays "
                      "at night -- dark sky/ambient, lamps/"
                      "signs/windows lit and glowing, NO "
                      "daylight, NO blue daytime sky, NO "
                      "sunset; vary only the night weather "
                      "above (rain/fog/clear/warm/blue-hour "
                      "twilight). Sign text stays complete "
                      "and legible, secondary signs never "
                      "garbled or invented.")
        elif env != "indoor" and _bl == "day":
            locks += (" DAY IDENTITY LOCK: the reference "
                      "is a DAY scene and this shot stays "
                      "in daylight/dusk -- never full night "
                      "darkness, never a black sky.")
        if env != "indoor" and _scale == "closeup":
            locks += (" TRAFFIC LOCK: closeup with no "
                      "environment -- never add any car, "
                      "van, bus, e-bike, bicycle, boat or "
                      "person; only the subject and its own "
                      "material exist in this frame.")
        elif env != "indoor":
            # QA179: vehicle-adding locks only when the plan
            # saw a road/vehicles (keyword fallback for old
            # plans); no-road scenes (stairs/canal/torii)
            # get removal-only, never an injected car.
            _traffic_ok = False
            if plan:
                if plan.get("has_road") or \
                        plan.get("has_vehicles"):
                    _traffic_ok = True
                elif plan.get("has_road") is None and \
                        plan.get("has_vehicles") is None:
                    _traffic_ok = _traffic_keyword_ok(plan)
            _narrow = bool(plan and (
                plan.get("narrow_pedestrian") or any(
                    w in str(plan.get("scene", ""))
                    for w in ("巷", "步行街", "老街",
                              "alley"))))
            if _traffic_ok and not _narrow:
                locks += (f" {_TRAFFIC_LOCKS[i % len(_TRAFFIC_LOCKS)]}.")
            elif _narrow:
                locks += (" TRAFFIC LOCK: narrow pedestrian "
                          "alley/street -- remove original "
                          "vehicles; NEVER add a car, van or "
                          "bus here, it cannot physically "
                          "fit; at most a parked e-bike/"
                          "bicycle if the reference had one.")
            else:
                locks += (" TRAFFIC LOCK: remove any "
                          "original vehicles; do NOT add any "
                          "car, van, bus, e-bike or bicycle -- "
                          "this scene has no road for them.")
            # .51 Pickle seq1962: boats only where water
            # exists -- a dry narrow alley grew a boat+car.
            _has_water = bool(plan and (
                plan.get("has_water") or any(
                    w in str(e) for e in
                    plan.get("elements", [])
                    for w in ("water", "river", "lake",
                              "pond", "水", "河", "湖", "池"))))
            if _has_water:
                locks += (" Foreground boats/ships are "
                          "movable: remove them or replace "
                          "with a different boat in a "
                          "different position, never the "
                          "same boat in the same place.")
            else:
                locks += (" NO BOAT LOCK: this scene has "
                          "NO water -- never add any boat, "
                          "ship or watercraft anywhere.")
        return locks

    def _prompt(self, shot, slot_idx=None):
        note = _scene.prompt_note(self.meta.get("scene_checklist") or {})
        plan = getattr(self, "_plan", None)
        locks = (self._weather_camera_locks(slot_idx)
                 if isinstance(slot_idx, int)
                 and 0 <= slot_idx < 5 else "")
        if plan:
            common = (_MERGED_COMMON_INDOOR
                      if plan["env"] == "indoor"
                      else _MERGED_COMMON)
            _zones = "; ".join(
                f"{z['element']}({z['surface']}, "
                f"{'/'.join(z['actions'])})"
                for z in plan.get("stand_zones") or [])
            _fz = "; ".join(f["surface"] for f in
                            plan.get("forbid_zones") or [])
            block = (" SCENE PLAN (judged from this base: "
                     f"{plan['env']}, {plan['scene']}, light "
                     f"{plan['light']}): add only what fits "
                     f"({'; '.join(plan['add_ok']) or 'nothing forced'}); "
                     "remove only "
                     f"({'; '.join(plan['remove_ok']) or 'original people/animals/clutter'}); "
                     "never "
                     f"({'; '.join(plan['forbid']) or 'invent structures/signs'}); "
                     "people may ONLY use these existing support "
                     f"zones: {_zones or 'NONE -- add no people at all'}; "
                     f"forbidden surfaces: {_fz or 'water/tabletops/railings/roofs'}; "
                     "never add architectural structures (stairs/"
                     "bridge/platform/doors/windows/roads/railings/"
                     "steps) that are not in the base photo; use "
                     "existing elements (elevator, bench, bridge, "
                     "window, counter) as they are; main subject, "
                     "structure and sign text untouched; do not add "
                     "or remove anything else on a whim.")
            return (common + shot + block + locks
                    + _anti_ai_for(plan.get("env")) + note)
        return (_MERGED_COMMON
                + shot
                + " PHYSICAL PLACEMENT: add a person only if an "
                  "existing dry solid standing/sitting surface is "
                  "visible (existing floor, pavement, path, bench, "
                  "bridge, elevator); otherwise no people, item/"
                  "light only. Never place a person on water, "
                  "lotus leaves, tabletops, railings or roofs, and "
                  "never invent stairs/bridge/platform/doorway/"
                  "window/road/railing/steps to stand on."
                + locks + _ANTI_AI + note)

    def _plan_worker(self):
        t0 = time.monotonic()
        try:
            plan = _plan_scene(self.base,
                               cancel_event=self.cancel_event)
        except Exception:
            plan = None
        ms = int((time.monotonic() - t0) * 1000)
        with self._plan_lock:
            if self._plan_aborted:
                # Late arrival after slot wait gave up: discard.
                # First round ran fixed variants; meta/UI and
                # later redraws must stay consistent with that.
                self._plan_done.set()
                return
            if plan:
                self._plan = plan
                with self.lock:
                    self.meta["plan"] = {
                        "status": "ok", "ms": ms,
                        "model": plan.get("model"),
                        "judge": plan.get("judge"),
                        "endpoint": plan.get("endpoint"),
                        "env": plan["env"], "scene": plan["scene"],
                        "light": plan["light"],
                        "elements": plan["elements"],
                        "add_ok": plan["add_ok"],
                        "remove_ok": plan["remove_ok"],
                        "forbid": plan["forbid"],
                        "stand_zones": plan.get("stand_zones") or [],
                        "forbid_zones": plan.get("forbid_zones") or [],
                        "placements": plan.get("placements") or [],
                        "base_weather": plan.get("base_weather"),
                        "base_light": plan.get("base_light"),
                        "scene_scale": plan.get("scene_scale"),
                        "subject_material": plan.get(
                            "subject_material"),
                        "base_weather_unknown": plan.get(
                            "base_weather_unknown"),
                        "weathers": plan.get("weathers") or [],
                        "slots": plan["slots"]}
                    for i, txt in enumerate(plan["slots"]):
                        self.meta["slots"][i]["plan_shot"] = txt
                        if plan.get("weathers"):
                            self.meta["slots"][i]["weather"] = \
                                plan["weathers"][i]
            else:
                with self.lock:
                    self.meta["plan"] = {
                        "status": "fallback", "ms": ms,
                        "note": "规划超时/失败，退回规定五变体"}
            self._plan_done.set()
        self._persist_meta()

    def _visual_gate(self, i, base_img, out_img, shot_name):
        """(.25) Vision review vs base. Returns verdict dict
        with hard_fails/uncertain, or {'unverified': reason}.
        Single shot, semaphore-capped, deadline-bounded; any
        failure is unverified (shown, not silent, not blocking)."""
        if os.environ.get("PHOTO_FIVE_REVIEW", "on").strip(
        ).lower() in ("off", "0", "none"):
            return {"unverified": "review off by env"}
        plan = getattr(self, "_plan", None) or {}
        ctx = {"env": plan.get("env", "unknown"),
               "mode": self.mode, "slot_id": i + 1,
               "shot_name": shot_name}
        t0 = time.monotonic()
        try:
            if REVIEW_FN is not None:
                verdict = _validate_review(
                    REVIEW_FN(base_img, out_img, ctx))
                if verdict is None:
                    return {"unverified": "review fn invalid"}
                verdict["model"] = "mock"
                verdict["ms"] = int((time.monotonic() - t0) * 1000)
                return verdict
            if self.provider_name == "mock":
                return {"unverified": "mock offline",
                        "skipped_mock": True}
            review_wait = REVIEW_WAIT_S
            prov = _AG(timeout=review_wait)
            if not prov.available() or not PLAN_MODELS:
                return {"unverified": "no agnes key/model"}
            bases = [b for b in prov.bases
                     if "workers.dev" not in b]
            bases.sort(key=lambda b: 0 if b.endswith(".cn/v1")
                       else 1)
            if not bases:
                return {"unverified": "no review endpoint"}
            # Poll cancel while queued (Pickle seq1800): a
            # cancelled job must not wait out the full 10s.
            _sem_deadline = time.monotonic() + review_wait * 2
            while not _REVIEW_SEM.acquire(timeout=0.2):
                if self.cancel_event.is_set():
                    return {"unverified": "review cancelled"}
                if time.monotonic() >= _sem_deadline:
                    return {"unverified": "review queue timeout"}
            try:
                # .34: window starts at semaphore acquire, queue
                # time must not eat the thinking budget (slots
                # 4/5 were systematically unverified).
                left = review_wait
                if left <= 1:
                    return {"unverified": "review budget spent"}
                hint = (plan.get("slots") or [""] * 5)[i][:160] \
                    if plan else shot_name
                _pl = (plan.get("placements") or [{}] * 5)[i] \
                    if plan else {}
                hint += (f" [target_weather="
                         f"{self._slot_weather(i)} "
                         f"base_weather="
                         f"{plan.get('base_weather') if plan else 'unknown'} "
                         f"base_light="
                         f"{plan.get('base_light') if plan else getattr(self, '_base_light_est', 'day')} "
                         f"scene_scale="
                         f"{plan.get('scene_scale') if plan else 'unknown'} "
                         f"intended_people="
                         f"{self._intended_people(i)}]")
                prompt = _REVIEW_PROMPT.format(
                    mode=self.mode, env=ctx["env"], hint=hint)
                deadline = time.monotonic() + left
                # .34 thinking only like planner (temp 0,
                # 1280, stream) + fast on different keys;
                # 2.5-flash delayed backup (+8s, retirement
                # risk) only if nothing valid yet.
                def _mk(model, key, base, extra):
                    def _fn():
                        lft = deadline - time.monotonic()
                        if lft <= 0.5:
                            raise TimeoutError("review timeout")
                        txt = _vision_chat(
                            [base_img, out_img], prompt, model,
                            key, base, lft,
                            max_tokens=JUDGE_MAX_TOKENS,
                            temperature=0,
                            max_side=JUDGE_MAX_SIDE,
                            extra=extra, stream=True)
                        v = _review_parse_text(txt)
                        if v is None:
                            raise ValueError(
                                "review parse failed")
                        v["model"] = model
                        v["endpoint"] = \
                            urlparse(base).hostname
                        return v
                    return _fn
                _m = PLAN_MODELS[0]
                _k = prov.keys
                routes = [
                    {"fn": _mk(_m, _k[i % len(_k)], bases[0],
                               _judge_extra(_m)),
                     "prio": 0, "delay": 0.0,
                     "label": "thinking"},
                    {"fn": _mk(_m, _k[(i + 1) % len(_k)],
                               bases[0], None),
                     "prio": 1,
                     "delay": REVIEW_FAST_DELAY_S * left
                     / REVIEW_WAIT_S if REVIEW_WAIT_S else left,
                     "label": "fast"},
                ]
                if len(PLAN_MODELS) > 1:
                    routes.append(
                        {"fn": _mk(PLAN_MODELS[1],
                                   _k[(i + 2) % len(_k)],
                                   bases[0], None),
                         "prio": 2,
                         "delay": 17.0 * left / REVIEW_WAIT_S
                         if REVIEW_WAIT_S else left,
                         "label": "backup-" + PLAN_MODELS[1]})
                _soft = REVIEW_THINK_SOFT_S * left / REVIEW_WAIT_S \
                    if REVIEW_WAIT_S else left
                verdict, _label = _race_judge(
                    routes, max_wait=left, soft_wait=_soft,
                    cancel_event=self.cancel_event)
                verdict["judge"] = _label
            finally:
                _REVIEW_SEM.release()
            verdict["ms"] = int((time.monotonic() - t0) * 1000)
            return verdict
        except Exception as e:  # noqa: BLE001
            return {"unverified": f"{type(e).__name__}: {e}"[:160],
                    "ms": int((time.monotonic() - t0) * 1000)}

    def _locked_weather(self, shot):
        """Whole-frame weather+people edit; internal locked-band diff."""
        import numpy as _np
        base = self.base
        self._bump_quota("modelscope")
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

    def _agnes_plain(self, shot, slot=0, diag_sink=None, base=None,
                     prompt=None):
        """Agnes whole-frame edit (30.3s measured), no paste-back.

        The old museum sign-region lockback paste was removed
        2026-12-25 (owner seq1207/1211): it hard-pasted a fixed
        trapezoid of the base image, which is exactly the pasted-on
        look the owner ruled out and wrong for other scene types.
        Whole-frame fusion only."""
        prov = _AG(timeout=55)
        try:
            return prov.edit(base if base is not None else self.base,
                             prompt if prompt is not None
                             else self._prompt(shot), slot=slot)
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

    def _bump_quota(self, name):
        _bump_quota_file(name)

    def _provider_edit(self, name, shot, slot=0, base=None):
        # .35: quota bumps per spawned attempt below, not once
        # per slot (race fires up to 3 Agnes + 1 CF).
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
        prompt = self._prompt(
            shot, slot if isinstance(slot, int)
            and 0 <= slot < 5 else None)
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
                        base=base, prompt=prompt)
                    _record(True, _d[-1] if _d else None)
                    return img
                except Exception:
                    _record(False, _d[-1] if _d else None)
                    raise
            def _cf_call():
                prov = _CF()
                try:
                    img = prov.edit(base, prompt)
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
                        if self.cancel_event.is_set():
                            break
                        left = t_abs - time.monotonic()
                        if left <= 0:
                            break
                        cond.wait(min(left, 0.25))
                    return bool(results) or alive[0] == 0
            def _settled_failed():
                # Snapshot under cond (Pickle seq1776 #3):
                # daemon workers may still append after timeout.
                with cond:
                    return not results and bool(errors)
            _spawned = {"agnes": 0, "cloudflare": 0}
            _orig_spawn = _spawn
            def _spawn_counted(fn, kind):
                if self.cancel_event.is_set():
                    return  # .34: cancel stops new spawns
                _spawned[kind] += 1
                self._bump_quota(kind)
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
            self._bump_quota(name)
            prov = _CF()
            try:
                return prov.edit(base, prompt)
            finally:
                self._diag_tls.diag = getattr(prov, "last_diag", None)
        if name == "modelscope":
            self._bump_quota(name)
            return _MS(timeout=600).edit(base, prompt)
        return _MOCK().edit(base, prompt)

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

    def _run_slot_locked(self, i, _auto=0, _fix=""):
        if self.cancel_event.is_set():
            slot = self.meta["slots"][i]
            if slot["status"] not in ("done", "needs_review"):
                slot["status"] = "cancelled"
                slot["stage"] = "已取消"
            return
        name, shot = self.shots[i]
        if getattr(self, "_plan", None):
            shot = self._plan["slots"][i]
            name = name + "+plan"
        slot = self.meta["slots"][i]
        _vlabel, _vsuffix = REDRAW_VARIANTS[slot.get("variant_idx", 0) % len(REDRAW_VARIANTS)]
        slot["variant_label"] = _vlabel
        shot = shot + _vsuffix + _fix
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
                       "clean_base_needs_review", "_face_pre",
                       "visual_gate", "visual_gate_detail",
                       "visual_ms", "base_thumb_diff"):
                slot.pop(_k, None)
            if _auto == 0:
                slot.pop("visual_history", None)
            slot["status"] = "running"
            slot["stage"] = "生成中"
            slot["started_at_ms"] = int(time.time() * 1000)
            slot["weather"] = self._slot_weather(i)
            slot["prompt"] = self._prompt(shot, i)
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
        # Generation input gets the slot viewpoint pre-warp; gates
        # keep _base_snap (original framing) as reference.
        _plan_now = getattr(self, "_plan", None) or {}
        _gen_base = (_base_snap if self.provider_name == "mock"
                     else _warp_base(
                         _base_snap, i,
                         scene_scale=_plan_now.get(
                             "scene_scale", "normal"),
                         env=_plan_now.get("env")))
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
            if self.cancel_event.is_set():
                slot["status"] = "cancelled"
                slot["stage"] = "已取消"
                slot["elapsed_ms"] = int((time.time() - t0) * 1000)
                self._persist_meta()
                return
            slot["stage"] = f"生成中({pname})"
            self._diag_tls.diag = None
            try:
                try:
                    img = self._provider_edit(pname, shot, i, base=_gen_base)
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
                    if self.cancel_event.is_set():
                        raise _ProviderError(
                            "cancelled", retryable=False)
                    img = self._provider_edit(pname, shot, i, base=_gen_base)
                # Atomic publish: a half-written file must never be
                # served/zipped as a finished slot (Cue seq1355).
                # Unique tmp per attempt (Cue seq1367): even a
                # future lock bypass cannot share a tmp path.
                _tmp = os.path.join(
                    self.dir, f"slot{i + 1}.{uuid.uuid4().hex}.tmp.jpg")
                try:
                    _save_slot_image(img, _tmp, slot_idx=i,
                                    profile=self._phone_picks[i])
                    os.replace(_tmp, os.path.join(self.dir,
                                                   f"slot{i + 1}.jpg"))
                except Exception:
                    if os.path.exists(_tmp):
                        os.remove(_tmp)
                    raise
                slot["phone_profile"] = self._phone_picks[i]["name"]
                slot["phone_params"] = self._phone_picks[i]["params"]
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
            slot["prev_available"] = os.path.exists(
                os.path.join(self.dir, f"slot{i + 1}.prev.jpg"))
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
                _img = None
                try:
                    with _Image.open(os.path.join(
                            self.dir, f"slot{i + 1}.jpg")) as _f:
                        _img = _f.convert("RGB")
                    slot["output_size"] = list(_img.size)
                    slot["gate_fails"] = _gate_slot(
                        _img, _base_snap, mode=self.mode,
                        metrics_out=_metrics, shot_name=name,
                        original=getattr(self, "orig", None),
                        expected_long=(768 if slot.get("provider")
                                       == "cloudflare" else 1024),
                        weather=self._slot_weather(i))
                except Exception as e:  # noqa: BLE001
                    slot["gate_fails"] = [f"gate_error:{e}"]
                # Metrics persist pass or fail (seq1457 P0).
                slot["composition"] = _metrics or {
                    "status": "gate_error"}
                # .38 anti-copy gate: output vs base 32x32
                # thumbnail mean-abs-diff. Calibration: slot-
                # pair threshold is 12 (measured obvious group
                # min pair 28.8, subtle group max 4.1); base
                # threshold starts at 10, indoor one notch
                # lower (7, indoor/close-up diffs run small),
                # both env-tunable. Mock returns a base copy
                # by design and is exempt (labelled offline).
                if _img is not None and \
                        self.provider_name != "mock":
                    try:
                        _bd = thumbnail_pair_diffs_images(
                            [_base_snap, _img])[0]["diff"]
                        slot["base_thumb_diff"] = _bd
                        # QA178: crop shift alone must not pass
                        # the gate; content change is measured
                        # against the framed generation input
                        _fd = thumbnail_pair_diffs_images(
                            [_gen_base, _img])[0]["diff"]
                        slot["framed_thumb_diff"] = _fd
                        _pln = getattr(self, "_plan", None) or {}
                        _env = _pln.get("env")
                        _thr = (_env_float(
                            "PHOTO_FIVE_BASE_THUMB_MIN_INDOOR",
                            7, 0, 30) if _env == "indoor"
                            or _pln.get("scene_scale")
                            == "closeup"
                            else _env_float(
                                "PHOTO_FIVE_BASE_THUMB_MIN",
                                10, 0, 30))
                        if _fd < _thr:
                            slot["gate_fails"].append(
                                f"too_similar_to_base:"
                                f"diff={_fd:.1f}")
                    except Exception as e:  # noqa: BLE001
                        slot["base_thumb_error"] = (
                            f"{type(e).__name__}:{e}")
                        slot["gate_fails"].append(
                            f"base_thumb_error:{e}")
                # .15: face gate here, parallel across slot
                # threads; _apply_gates reuses it when the file
                # identity still matches, else recomputes.
                try:
                    if _img is None:
                        raise ValueError("slot image unreadable")
                    _fv, _fd = _face_gate(_img)
                    _st = os.stat(os.path.join(
                        self.dir, f"slot{i + 1}.jpg"))
                    slot["_face_pre"] = {
                        "verdict": _fv, "detail": _fd,
                        "sig": [_st.st_ino, _st.st_mtime_ns,
                                _st.st_size]}
                except Exception:
                    slot.pop("_face_pre", None)
                # .55 deterministic people-count gate: DETR
                # count vs intended, EVERY slot incl. empty
                # ones. Root cause of the v54 plaza leak:
                # visual review was cancelled/unverified and
                # people_fit silently never ran, leaving a
                # crowded empty slot "done". DETR does not
                # depend on the review judge or cancel state.
                _intended = self._intended_people(i)
                slot["intended_people"] = _intended
                _pdetr = None
                if _img is not None and (
                        self.provider_name != "mock"
                        or DETR_FN is not None):
                    _pdetr = _detr_person_count(_img)
                slot["people_detr"] = _pdetr
                # .56: suspect-high / missing-zero counts
                # flag needs_review only; moderate excess
                # keeps the redraw path (see helper).
                slot["gate_fails"].extend(
                    _people_count_fails(_intended, _pdetr))
                # (.25) visual review gate, in-slot parallel.
                # Skip when this image is already doomed to the
                # existing auto redraw (save quota + seconds).
                # .56: exact people_count: only -- the
                # suspect/missing variants must not redraw
                # (startswith("people_count") would catch
                # people_count_suspect too).
                _doomed = [f for f in slot["gate_fails"]
                           if f.startswith(
                               ("bright_green_lockback",
                                "original_person_residual",
                                "too_similar_to_base",
                                "people_count:"))]
                _visual_hard = []
                if _doomed and _auto < 1:
                    slot["visual_gate"] = "skipped_doomed"
                elif _img is None:
                    slot["visual_gate"] = "unverified"
                    slot["visual_gate_detail"] = {
                        "unverified": "slot image unreadable"}
                elif not self.cancel_event.is_set():
                    slot["stage"] = "视觉复核中"
                    self._persist_meta()
                    _verdict = self._visual_gate(
                        i, _base_snap, _img, name)
                    slot["visual_ms"] = _verdict.get("ms")
                    if "unverified" in _verdict:
                        slot["visual_gate"] = (
                            "skipped_mock" if _verdict.get(
                                "skipped_mock") else "unverified")
                        slot["visual_gate_detail"] = {
                            "unverified": _verdict["unverified"]}
                        # Pickle seq1800 must-fix: a prior hard
                        # fail redrawn into an unverified review
                        # must not wash out to silent done.
                        if slot.get("visual_history"):
                            slot["gate_fails"].append(
                                "visual_retry_unverified")
                    else:
                        _visual_hard = _verdict["hard_fails"]
                        slot["visual_gate"] = (
                            "fail" if _visual_hard else
                            "uncertain" if _verdict["uncertain"]
                            else "pass")
                        slot["visual_gate_detail"] = {
                            "checks": _verdict["checks"],
                            "model": _verdict.get("model"),
                            "judge": _verdict.get("judge"),
                            "endpoint": _verdict.get("endpoint")}
                        for _code in (_visual_hard
                                      + _verdict["uncertain"]):
                            if _code not in slot["gate_fails"]:
                                slot["gate_fails"].append(_code)
                else:
                    # .55: cancelled before review -- record
                    # it, never leave visual_gate absent
                    # (v54 plaza slots 1-4) reading as pass.
                    slot["visual_gate"] = "unverified"
                    slot["visual_gate_detail"] = {
                        "unverified": "review cancelled"}
                # .55: an EMPTY slot whose people check
                # could not be verified by either judge or
                # DETR is needs_review, never silent done.
                if (_intended == 0 and _pdetr is None
                        and slot.get("visual_gate")
                        == "unverified"
                        and self.provider_name != "mock"):
                    slot["gate_fails"].append(
                        "people_fit_unverified")
                if slot["gate_fails"]:
                    slot["status"] = "needs_review"
                    # seq1491 + .25: bright-green / residual /
                    # visual hard fail -> auto redraw once.
                    _auto_fails = _doomed + _visual_hard
                    if (_auto_fails and _auto < 1
                            and not self.cancel_event.is_set()):
                        slot["auto_redraw"] = (
                            "auto redraw once: " + ",".join(_auto_fails))
                        slot.setdefault("visual_history", []).append({
                            "gate_fails": list(slot["gate_fails"]),
                            "visual_gate": slot.get("visual_gate"),
                            "visual_gate_detail": slot.get(
                                "visual_gate_detail")})
                        _fix = "".join(
                            " " + _REVIEW_FIX[c.split(":")[0]]
                            for c in _auto_fails
                            if c.split(":")[0] in _REVIEW_FIX)
                        if _visual_hard:
                            self._bump_variant(i)
                        self._persist_meta()
                        self._run_slot_locked(i, _auto + 1,
                                              _fix=_fix)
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
                    _pl = (getattr(self, "_plan", None) or {}
                           ).get("placements") or []
                    _item_only = (
                        not _pl[i].get("person")
                        if i < len(_pl) and isinstance(_pl[i], dict)
                        else i in (1, 3))
                    if (_item_only and verdict == "fail"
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
                if all(sl["status"] in ("done", "failed",
                                         "needs_review", "cancelled")
                       for sl in self.meta["slots"]):
                    self.meta["gates_status"] = "complete"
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
            for _pair in pairs:
                if _pair["diff"] >= THUMB_MIN_PAIR_DIFF:
                    continue
                for n in _pair["pair"]:
                    slot = self.meta["slots"][n - 1]
                    if slot["status"] == "done":
                        slot["status"] = "needs_review"
                    slot["thumbnail_flag"] = (
                        f"pair {_pair['pair']} diff {_pair['diff']} "
                        f"< {THUMB_MIN_PAIR_DIFF}: five not "
                        "distinguishable at thumbnail size")
            # Only this round's valid snapshot counts -- file existence
            # alone must not resurrect an old image (Cue seq1355).
            self.meta["group_gate_fails"] = group_fails
            self.meta.pop("group_gate_skipped", None)
            self.meta["gates_status"] = "complete"
        self._persist_meta()

    def run_all(self):
        try:
            self._run_all_inner()
        except Exception as e:  # noqa: BLE001
            self.meta["error"] = f"run_all failed: {e!r}"
            self.meta["gates_status"] = "complete"
            for sl in self.meta["slots"]:
                if sl["status"] in ("pending", "running"):
                    sl["status"] = "failed"
                    sl["fail_reason"] = self.meta["error"]
            self._persist_meta()

    def _run_all_inner(self):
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
        _clean_th = threading.Thread(
            target=self._clean_original_people, daemon=True)
        _clean_th.start()
        if self.plan_enabled and self.provider_name != "mock":
            threading.Thread(target=self._plan_worker,
                             daemon=True).start()
            # Bounded wait, overlapping clean/DETR above:
            # planner measured 2.5-3.5s; slots start with
            # bespoke shots when it lands, fixed variants when
            # it does not (never blocks generation).
            _wait_end = time.monotonic() + PLAN_WAIT_S + 1
            while not self._plan_done.wait(0.2):
                if (self.cancel_event.is_set()
                        or time.monotonic() >= _wait_end):
                    with self._plan_lock:
                        if not self._plan_done.is_set():
                            self._plan_aborted = True
                            with self.lock:
                                self.meta["plan"] = {
                                    "status": "fallback",
                                    "note": "规划超时/取消，退回规定五变体"}
                            self._plan_done.set()
                    break
        elif self.plan_enabled:
            self.meta["plan"] = {"status": "off",
                                 "note": "mock 离线不规划"}
            self._plan_done.set()
        self._slots_started = True
        with _TPE(max_workers=5) as ex:
            futs = []
            # No stagger: slots map slot%keys (3 keys -> 2+2+1),
            # per-key semaphore caps concurrency. The old 1.6s
            # stagger added 6.4s before slot5 even started.
            futs = [ex.submit(self._run_slot, i) for i in range(5)
                    if not self.cancel_event.is_set()]
            for f in futs:
                f.result()
        _clean_th.join(timeout=180)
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
                    "visual_gate": slot.get("visual_gate"), "thumbnail_flag": slot.get("thumbnail_flag")}
        with self._commit_lock:
            _snap = copy.deepcopy(slot) \
                if slot["status"] == "done" else None
        self._persist_meta()
        return _snap

    def cancel(self):
        self.cancel_event.set()

    def restore_prev(self, n):
        # Check + replace inside the lock (Pickle seq1788 #2): a
        # double-click / concurrent redraw must not race the exists
        # check into a FileNotFoundError 500.
        slot = self.meta["slots"][n - 1]
        prev = os.path.join(self.dir, f"slot{n}.prev.jpg")
        with self._commit_lock:
            if slot["status"] != "failed" or not os.path.exists(prev):
                return None
            try:
                os.replace(prev, os.path.join(self.dir, f"slot{n}.jpg"))
            except FileNotFoundError:
                return None
            slot["status"] = "needs_review"
            slot["stage"] = "待复核"
            slot["prev_available"] = False
            slot["fail_reason"] = "已恢复上一张（重抽失败），人工核对"
        self._persist_meta()
        return slot

    def zip_bytes(self):
        import copy as _copy
        # .35 accept/zip race: snapshot meta AND slot bytes under
        # the commit lock, so a concurrent redraw/accept cannot
        # swap a slot file between the status snapshot and the
        # zip write (new image shipped under old meta).
        _blobs = {}
        with self._commit_lock:
            meta = _copy.deepcopy(self.meta)
            for i in range(1, 6):
                if meta["slots"][i - 1]["status"] in (
                        "done", "needs_review"):
                    try:
                        with open(os.path.join(
                                self.dir, f"slot{i}.jpg"),
                                "rb") as _fh:
                            _blobs[i] = _fh.read()
                    except OSError:
                        pass
        ready = [i for i in range(1, 6)
                 if meta["slots"][i - 1]["status"]
                 in ("done", "needs_review")]
        if not ready:
            raise ValueError("还没有可打包的图（0/5 完成）")
        missing = []
        buf = _io.BytesIO()
        with _zipfile.ZipFile(buf, "w", _zipfile.ZIP_DEFLATED) as z:
            for i in range(1, 6):
                # Only this round's valid slots ship; a leftover file
                # for a failed/running slot must not be packaged
                # (Cue seq1355).
                if meta["slots"][i - 1]["status"] not in (
                        "done", "needs_review"):
                    continue
                if i in _blobs:
                    z.writestr(f"slot{i}.jpg", _blobs[i])
                else:
                    missing.append(i)
            if missing:
                z.writestr("MISSING.txt",
                           "缺图槽位: " + ",".join(map(str, missing)))
            meta["zip_missing_slots"] = missing
            z.writestr("meta.json", json.dumps(
                meta, ensure_ascii=False, default=str))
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
    if y >= _ED_Q:
        raise ValueError("non-canonical y encoding")
    x = _ed_xrecover(y)
    if x == 0 and (s[31] >> 7):
        raise ValueError("negative zero encoding")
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

def _fetch(url, timeout=8, max_bytes=2_000_000):
    import urllib.request
    from providers import _urlopen as _proxy_urlopen
    if not url.startswith("https://"):
        raise ValueError("update source must be https")
    req = urllib.request.Request(url, headers={"User-Agent": "photo-five"})
    with _proxy_urlopen(req, timeout=timeout) as r:
        data = r.read(max_bytes + 1)
    if len(data) > max_bytes:
        raise ValueError(f"response too large >{max_bytes}B")
    return data

def _source_label(base):
    return urlparse(base).hostname or base

def _update_bases():
    """UPDATE_BASES honoring AGNES_RELAY_BASE (Pickle seq1785 #4):
    =none drops the personal Worker update source too; a custom
    relay replaces it (its /update/ route). Env unset = default
    list (tests monkeypatch UPDATE_BASES directly)."""
    relay = os.environ.get("AGNES_RELAY_BASE")
    if relay is None:
        try:
            from providers import _dot_env
            relay = _dot_env().get("AGNES_RELAY_BASE")
        except Exception:
            relay = None
    if relay is None:
        return list(UPDATE_BASES)
    relay = relay.strip()
    rest = [b for b in UPDATE_BASES if "workers.dev" not in b]
    if relay.lower() == "none" or not relay:
        return rest
    _u = urlparse(relay)
    if (_u.scheme != "https" or not _u.hostname or _u.username
            or _u.query or _u.fragment):
        return rest
    return [relay.rstrip("/").removesuffix("/v1") + "/update/"] + rest

def _self_update(check_id=None):
    if not _UPDATE_LOCK.acquire(blocking=False):
        return False
    try:
        if UPDATE_STATUS.get("state") == "done" and check_id == "auto":
            return True  # pending restart: don't overwrite
        _self_update_locked(check_id)
    except Exception as e:  # noqa: BLE001
        UPDATE_STATUS.update(state="fail",
                             msg=f"更新检查异常: {e!r}")
    finally:
        _UPDATE_LOCK.release()
    return True

def _self_update_locked(check_id=None):
    try:
        local = open(os.path.join(ROOT, "VERSION")).read().strip()
    except Exception:
        local = "0"
    check_id = check_id or uuid.uuid4().hex[:8]
    UPDATE_STATUS.update(state="checking", sources=[], check_id=check_id,
                         msg="更新检查中…（当前 " + local + "）")
    bases = _update_bases()
    # Parallel probe, shared deadline (Pickle seq1785 #1): every
    # thread gets only the time left to the common deadline, join
    # also bounded by it -- never 7x serial waits. Results land
    # in UPDATE_STATUS as they arrive (page shows progress).
    results = {}
    probe_deadline = time.monotonic() + 6
    def _probe(base):
        try:
            left = max(0.5, probe_deadline - time.monotonic())
            v = _fetch(base + "VERSION?t=" + str(int(time.time())),
                       timeout=min(5, left),
                       max_bytes=64).decode().strip()
            results[base] = v if re.fullmatch(
                r"\d+(\.\d+){1,5}", v or "") else None
        except Exception as e:
            results[base] = e
        done = []
        for b in bases:
            if b in results:
                v = results[b]
                done.append(_source_label(b) + "="
                            + (v if isinstance(v, str) and v
                               else "不通"))
        if UPDATE_STATUS.get("check_id") != check_id:
            return  # stale probe must not overwrite newer state
        UPDATE_STATUS["sources"] = done
        UPDATE_STATUS["msg"] = (
            "更新检查中…已探 " + str(len(done)) + "/"
            + str(len(bases)) + " 源（当前 " + local + "）")
    ths = [threading.Thread(target=_probe, args=(b,), daemon=True)
           for b in bases]
    [th.start() for th in ths]
    for th in ths:
        th.join(max(0.0, probe_deadline - time.monotonic()))
    detail = []
    advertised = {}
    for base in bases:
        v = results.get(base)
        if isinstance(v, str) and v:
            detail.append(_source_label(base) + "=" + v)
            advertised[base] = v
        elif base in results:
            detail.append(_source_label(base) + "=不通")
        else:
            detail.append(_source_label(base) + "=超时")
    UPDATE_STATUS["sources"] = detail
    if not advertised:
        UPDATE_STATUS.update(state="fail",
            msg="更新检查失败：所有更新源都连不上（当前 " + local
                + "；" + "，".join(detail) + "）")
        return
    # Target version = highest SIGNED manifest that verifies,
    # not highest advertised (Pickle seq1785 #2): a poisoned /
    # broken source advertising 9999.0 must not DoS the legit
    # update. Try candidate versions descending; a candidate is
    # accepted only from a source whose whole set verifies
    # against that candidate, else fall back to next-highest.
    candidates = sorted({v for v in advertised.values()
                         if _ver_tuple(v) > _ver_tuple(local)},
                        key=_ver_tuple, reverse=True)
    if not candidates:
        remote = max(advertised.values(), key=_ver_tuple)
        UPDATE_STATUS.update(state="ok",
            msg="已是最新版 " + local + "（源上最高 " + remote + "）")
        return
    staged, remote = None, None
    dl_deadline = time.monotonic() + 150
    for cand_ver in candidates:
        if staged or time.monotonic() > dl_deadline:
            break
        ordered = [b for b in bases if advertised.get(b) == cand_ver]
        UPDATE_STATUS.update(state="downloading",
            msg="发现新版 " + cand_ver + "，下载校验中…")
        for base in ordered:
            if time.monotonic() > dl_deadline:
                break
            # manifest first (small): verify signature before
            # downloading the whole set from a fake-high source
            try:
                man = _fetch(base + "manifest.json?t="
                             + str(int(time.time())), timeout=10,
                             max_bytes=65536)
                _m = json.loads(man.decode("utf-8"))
                _payload = json.dumps(
                    {"version": _m["version"], "files": _m["files"]},
                    sort_keys=True, separators=(",", ":")).encode()
                if (_m["version"] != cand_ver
                        or not _ed_verify(bytes.fromhex(_m["sig"]),
                                          _payload)):
                    continue
            except Exception:
                continue
            cand = {}
            names = UPDATE_FILES
            for i, name in enumerate(names):
                if time.monotonic() > dl_deadline:
                    cand = None
                    break
                UPDATE_STATUS["msg"] = (
                    "发现新版 " + cand_ver + "，下载中 " + str(i + 1)
                    + "/" + str(len(names)) + "（"
                    + _source_label(base) + "）…")
                try:
                    data = _fetch(base + name + "?t="
                                  + str(int(time.time())),
                                  timeout=min(15, max(
                                      1, dl_deadline
                                      - time.monotonic())))
                except Exception:
                    data = None
                if not data:
                    cand = None
                    break
                cand[name] = data
            if cand is None:
                continue
            if cand["VERSION"].decode("utf-8", "replace").strip() != cand_ver:
                continue
            if not _manifest_ok(man, cand, cand_ver):
                continue
            try:
                for name, data in cand.items():
                    if name.endswith(".py"):
                        compile(data.decode("utf-8"), name, "exec")
            except Exception:
                continue
            staged, remote = cand, cand_ver
            break
    if not staged:
        UPDATE_STATUS.update(state="fail",
            msg="新版下载/校验失败（候选 " + "、".join(candidates)
                + " 均无单一更新源能整套下齐并通过签名校验），仍用 "
                + local)
        return
    _order = [n for n in UPDATE_FILES if n != "VERSION"] + ["VERSION"]
    _backups = {}
    _bak_dir = os.path.join(ROOT, ".upd-backup")
    try:
        # .35: backups on disk too (crash mid-replace leaves a
        # recoverable set, not just in-memory), then smoke-verify
        # the replaced set on disk before declaring done.
        os.makedirs(_bak_dir, exist_ok=True)
        for name in _order:
            cur = os.path.join(ROOT, name)
            if os.path.exists(cur):
                with open(cur, "rb") as f:
                    _backups[name] = f.read()
                with open(os.path.join(_bak_dir, name), "wb") as f:
                    f.write(_backups[name])
        for name in _order:
            tmp = os.path.join(ROOT, name + ".upd")
            with open(tmp, "wb") as f:
                f.write(staged[name])
            os.replace(tmp, os.path.join(ROOT, name))
        import hashlib as _hl2
        for name in _order:
            with open(os.path.join(ROOT, name), "rb") as f:
                _disk = f.read()
            if _hl2.sha256(_disk).digest() != \
                    _hl2.sha256(staged[name]).digest():
                raise IOError(f"update smoke: {name} hash mismatch")
            if name.endswith(".py"):
                compile(_disk.decode("utf-8"), name, "exec")
        if open(os.path.join(ROOT, "VERSION"),
                encoding="utf-8").read().strip() != remote:
            raise IOError("update smoke: VERSION mismatch")
        for name in _order:
            try:
                os.remove(os.path.join(_bak_dir, name))
            except OSError:
                pass
        try:
            os.rmdir(_bak_dir)
        except OSError:
            pass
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
    try:
        with open(os.path.join(ROOT, "manifest.json"), "wb") as fh:
            fh.write(man)
    except Exception:
        pass
    UPDATE_STATUS.update(state="done",
        msg="⚠ 新版 " + remote + " 已整套下载完成，必须关掉 exe "
            "再双击重启才生效（当前运行的仍是旧版 " + local + "）")

def _update_loop():
    # Startup check + every 10 min: a long-lived exe must still
    # notice new versions (the .19 complaint).
    while True:
        try:
            _self_update(check_id="auto")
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
    if "@" in value:
        return False
    try:
        u = urlparse("//" + value.strip())
        host, port = u.hostname, u.port
    except ValueError:
        return False
    if (host or "").lower() not in _LOOPBACK_HOSTS:
        return False
    return (port or 80) == server_port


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
    if u.scheme.lower() not in ("http", "socks5",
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
    directory + os.replace, always 0600 (.env holds keys)."""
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
    tmp = envp + "." + uuid.uuid4().hex + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.writelines(lines)
        fh.flush()
        os.fsync(fh.fileno())
    # .env holds API keys: always 0600, never copy a wider
    # pre-existing mode back (Pickle seq1824).
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    os.replace(tmp, envp)


class Handler(BaseHTTPRequestHandler):
    timeout = 60
    server_version = "photo-five"
    sys_version = ""

    def log_message(self, *a):
        pass

    def handle_error(self, request, client_address):
        pass  # broken pipes etc: never traceback-spam / hang

    def _guarded(self, fn):
        try:
            fn()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as e:  # noqa: BLE001
            try:
                self._json({"error": f"server error: {e!r}"}, 500)
            except Exception:
                pass

    def _json(self, obj, code=200):
        # .34: slot threads mutate meta concurrently; a bare
        # dumps can hit "dictionary changed size" -> retry on a
        # deepcopy snapshot instead of 500ing the poll.
        body = None
        for _try in range(5):
            try:
                body = json.dumps(obj, ensure_ascii=False,
                                  default=str).encode()
                break
            except RuntimeError:
                # deepcopy itself can hit the same concurrent
                # mutation (Pickle seq1837): keep it inside the
                # retry, never let it 500 the poll.
                try:
                    obj = copy.deepcopy(obj)
                except RuntimeError:
                    continue
        if body is None:
            body = json.dumps(
                {"error": "state busy, retry"},
                ensure_ascii=False).encode()
            code = 503
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _connect_test(self):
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

    def do_GET(self):
        self._guarded(self._get)

    def _get(self):
        if not _local_request_ok(self.headers,
                                 self.server.server_address[1]):
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path
        if path == "/healthz":
            return self._json({"app": "photo-five",
                               "version": _RUNNING_VERSION,
                               "pid": os.getpid(),
                               "cv2": _cv2_available()})
        if path == "/":
            _ver = _RUNNING_VERSION
            body = PAGE.replace("__VERSION__", _ver).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/api/update":
            return self._json({**UPDATE_STATUS,
                               "proxy": _proxy_display(
                                   _resolve_proxy())})
        if path == "/api/connect-test":
            return self._connect_test()
        if path == "/api/quota":
            import datetime
            qpath = os.path.join(JOBS_DIR, "quota.json")
            q = {}
            if os.path.exists(qpath):
                try:
                    q = json.load(open(qpath, encoding="utf-8"))
                    if not isinstance(q, dict):
                        raise ValueError("quota not a dict")
                except Exception as e:
                    return self._json(
                        {"error": f"quota.json 损坏: {e!r}"}, 500)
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
                try:
                    data = job.zip_bytes()
                except ValueError as e:
                    return self._json({"error": str(e)}, 409)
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
                try:
                    data = open(f, "rb").read()
                except OSError:
                    return self._json({"error": "not ready"}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        self._guarded(self._post)

    def _post(self):
        # CSRF/DNS-rebinding guard for every POST (Pickle
        # seq1774 #1): cross-site pages get 403 before any
        # state change; the same-origin UI is unaffected.
        if not _local_request_ok(self.headers,
                                 self.server.server_address[1]):
            return self._json({"error": "forbidden"}, 403)
        path = urlparse(self.path).path
        parts = path.strip("/").split("/")
        if path == "/api/update-check":
            # Never silent: if a check/download already holds the
            # lock, say so instead of looking like a dead button.
            if not _UPDATE_LOCK.acquire(blocking=False):
                return self._json(
                    {"ok": True, "busy": True,
                     "check_id": UPDATE_STATUS.get("check_id"),
                     "msg": "已有更新检查/下载进行中："
                            + UPDATE_STATUS.get("msg", "")})
            cid = uuid.uuid4().hex[:8]
            UPDATE_STATUS.update(state="checking", sources=[],
                                 check_id=cid, msg="更新检查中…")
            def _run_owned():
                try:
                    _self_update_locked(cid)
                except Exception as e:  # noqa: BLE001
                    UPDATE_STATUS.update(
                        state="fail", msg=f"更新检查异常: {e!r}")
                finally:
                    _UPDATE_LOCK.release()
            threading.Thread(target=_run_owned, daemon=True).start()
            return self._json({"ok": True, "check_id": cid,
                               "msg": "更新检查中…"})
        if path == "/api/connect-test":
            return self._connect_test()
        if path == "/api/stop":
            self._json({"ok": True, "msg": "服务停止中，关掉页面即可；再双击 exe 重启"})
            threading.Thread(target=lambda: (time.sleep(0.3),
                                             os._exit(0)),
                             daemon=True).start()
            return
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
            if not isinstance(payload, dict) or "proxy" not in payload \
                    or not isinstance(payload.get("proxy"), str):
                return self._json({"error": "bad payload"}, 400)
            proxy = payload.get("proxy", "").strip()
            if not _valid_proxy(proxy):
                return self._json(
                    {"error": "代理格式不对，例 http://127.0.0.1:7890"},
                    400)
            try:
                with _PROXY_LOCK:
                    _save_proxy_env(proxy)
            except Exception as e:
                return self._json(
                    {"error": f"代理保存失败: {e!r}"}, 500)
            if proxy:
                os.environ["PHOTO_FIVE_PROXY"] = proxy
            else:
                os.environ.pop("PHOTO_FIVE_PROXY", None)
            try:
                from providers import AgnesProvider
                AgnesProvider._endpoint_cache = None
            except Exception:
                pass
            try:
                from providers import AgnesProvider as _AP
                _AP._conn_pool.clear()
            except Exception:
                pass
            return self._json({"ok": True, "msg":
                               "代理已保存: "
                               + (_proxy_display(proxy) if proxy
                                  else "系统代理")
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
            mode = qs.get("mode", ["merged"])[0]  # .38: any
            # legacy mode value maps to merged, never rejected
            tier = qs.get("tier", ["quality"])[0]
            plan = qs.get("plan", ["on"])[0]
            if tier not in ("quality", "fast") or plan not in (
                    "on", "off"):
                return self._json(
                    {"error": "tier/plan 不合法"}, 400)
            for _old in list(JOBS.values()):
                _old.cancel_event.set()  # .34 single active job
            job = FusionJob(job_id, os.path.join(JOBS_DIR, job_id),
                            mode, speed_tier=tier,
                            plan_enabled=(plan == "on"))
            JOBS[job_id] = job
            try:
                job.prepare(raw)
            except Exception as e:
                JOBS.pop(job_id, None)
                import shutil as _sh
                _sh.rmtree(job.dir, ignore_errors=True)
                return self._json(
                    {"error": f"底图读取失败: {e}"}, 400)
            threading.Thread(target=job.run_all, daemon=True).start()
            return self._json(job.meta, 201)
        if len(parts) == 6 and parts[:2] == ["api", "jobs"] and parts[3] == "slots" \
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
        if len(parts) == 6 and parts[:2] == ["api", "jobs"] and parts[3] == "slots" \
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
            if slot is None:
                return self._json(
                    {"ok": False, "slot": n,
                     "error": "该槽不是待复核状态，无需接受"}, 409)
            return self._json({"ok": True, "slot": n,
                               "status": slot["status"]})
        if len(parts) == 6 and parts[:2] == ["api", "jobs"] \
                and parts[3] == "slots" and parts[5] == "restore":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            try:
                n = int(parts[4])
            except ValueError:
                return self._json({"error": "bad slot"}, 400)
            slot = job.restore_prev(n) if 1 <= n <= 5 else None
            if slot is None:
                return self._json({"ok": False,
                                   "error": "没有可恢复的上一张"}, 409)
            return self._json({"ok": True, "slot": n,
                               "status": slot["status"]})
        if len(parts) == 4 and parts[:2] == ["api", "jobs"] and parts[3] == "cancel":
            job = JOBS.get(parts[2])
            if not job:
                return self._json({"error": "job not found"}, 404)
            job.cancel()
            return self._json({"ok": True, "cancelling": True,
                               "msg": "已请求取消，已发出的生成请求无法撤回"})
        self._json({"error": "not found"}, 404)


def _ensure_cv2_env():
    """Service must run where cv2 exists (seq1457 P0): system
    python3 has no cv2, so composition/face gates would only
    report cv2_unavailable. If cv2 is missing here but the project
    venv has it, re-exec into the venv once."""
    if _cv2_available():
        import cv2
        return f"cv2 {cv2.__version__} ({sys.executable})"
    venv_py = os.path.join(
        ROOT, ".venv",
        "Scripts" if os.name == "nt" else "bin",
        "python.exe" if os.name == "nt" else "python")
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
    try:
        port = int(os.environ.get("PHOTO_FIVE_PORT", "8765"))
    except ValueError:
        print("PHOTO_FIVE_PORT 不是数字", file=sys.stderr)
        sys.exit(2)
    class _Server(ThreadingHTTPServer):
        allow_reuse_address = False
        daemon_threads = True
    try:
        _srv = _Server(("127.0.0.1", port), Handler)
    except OSError as e:
        print(f"端口 {port} 被占用或无法绑定: {e}；"
              "关掉旧 photo-five 或换 PHOTO_FIVE_PORT",
              file=sys.stderr)
        sys.exit(2)
    print(f"photo-five on http://127.0.0.1:{port} "
          f"provider={os.environ.get('PHOTO_FIVE_PROVIDER', 'agnes(default)') }",
          flush=True)
    _srv.serve_forever()
