import app, fusion_v3 as v3, shots_v4 as v4, scene_check
from PIL import Image
page=app.PAGE
for n in ["window.addEventListener('drop'","uploadSeq","if(id!==jobId)return","file.value='';file.click()"]:
    assert n in page,n
prompts=[v3.KEEP+s for _,s in v3.SHOTS]+[v4.COMMON+s for _,s in v4.SHOTS]
blob=" ".join(prompts)
for n in ["woman","Parent-child","Two","different species","never on/in water","15-20%","30-35%","22-28%"]:
    assert n.lower() in blob.lower(),n
assert "70% of frame" not in blob and "50% of frame" not in blob
sc=scene_check.analyze(Image.new("RGB",(800,600),(30,80,160)))
assert sc["water_risk"] and sc["change_set"]["vehicles"]
assert len({s["people"] for s in scene_check.SLOT_SPEC})==4
assert len({s["vehicle"] for s in scene_check.SLOT_SPEC})==5
print("seq1578 checks OK")
