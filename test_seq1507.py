import os, tempfile
os.environ['PHOTO_FIVE_PROVIDER']='mock'
import app
for k in ['id=lb','openLb','Escape','ArrowRight','ArrowLeft','按新模式重跑整组','baseInfo','class=live']:
    assert k in app.PAGE, k
assert "textContent+=' · 首张" not in app.PAGE
from PIL import Image
import io
buf=io.BytesIO(); Image.new('RGB',(320,240),(80,120,160)).save(buf,'PNG')
job=app.FusionJob('t1507', tempfile.mkdtemp(), 'locked')
job.prepare(buf.getvalue()); job._run_slot(0)
s=job.meta['slots'][0]; p0=s['prompt']
assert s['variant_label']=='原版' and s['stage'] in ('完成','待复核') and s['started_at_ms']
assert job.redraw(1); s=job.meta['slots'][0]
assert s['redraw_count']==1 and s['variant_label']=='换姿态' and 'REDRAW VARIANT' in s['prompt'] and s['prompt']!=p0
assert job.redraw(1); assert job.meta['slots'][0]['variant_label']=='换远近'
print('test_seq1507 ALL PASS')
