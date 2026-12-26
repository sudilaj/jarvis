import sys; sys.path.insert(0,'.')
import tempfile,pathlib,time,config,documents as d,research,cloud,turnctl,schedules as s,json,re
from datetime import datetime as D
T=pathlib.Path(tempfile.mkdtemp()); d.out_dir=lambda:T; d.STATE=T/'st.json'; d.VERSIONS=T/'v'; s.FILE=T/'sch.json'
src="Solar power grew 24% in 2025. Total capacity reached 1,865 GW. China added 277 GW and the US 50 GW. \"Solar is now the cheapest electricity in history\" said the agency. In 1954 Bell Labs built the first cell."
assert d.grounded("grew 24% in 2025",src) and not d.grounded("grew 31% in 2025",src) and d.grounded("3 reasons",src)
c=d.check_slide({"title":"Growth","layout":"chart","labels":["China","US","Mars"],"values":[277,50,999],"points":["Up 24%","Up 80%"]},src); print(c["layout"],c["labels"],c["points"]); assert c["labels"]==["China","US"] and c["points"]==["Up 24%"]
assert d.check_slide({"title":"Q","layout":"quote","quote":"Solar will save every one of us","points":[]},src) is None
deck=[{"title":"Growth","layout":"chart","labels":["China","US"],"values":[277,50]},{"title":"Key numbers","layout":"numbers","numbers":[{"value":"24%","label":"growth"},{"value":"1,865 GW","label":"total"}]},{"title":"Why it grows and grows","layout":"points","points":["Solar power grew 24% in 2025 across the whole world","It is the cheapest electricity in history for most places"]},{"title":"Two sides","layout":"two","left":{"title":"Good","points":["cheap"]},"right":{"title":"Bad","points":["night"]}},{"title":"History","layout":"timeline","events":[{"when":"1954","what":"first cell"},{"when":"2025","what":"24% growth"}]},{"title":"T","layout":"table","rows":[["Country","GW"],["China","277"]]},{"title":"Said","layout":"quote","quote":"Solar is now the cheapest electricity in history","who":"the agency"}]
research.collect=lambda t,deep=False:([({"title":"Agency","url":"https://a.b"},src)],""); research._set=lambda x:None
cloud.ask_json=lambda p,**k:{"title":"Solar","slides":deck}
p,line=d.create("solar power","pptx",7); print(line)
from pptx import Presentation
n=lambda: [d.slide_text(x).split("\n")[0] for x in Presentation(json.loads(d.STATE.read_text())["last"]).slides]
print(n()); assert len(n())==9
print(d.edit_document("remove slide 4"),len(n())); assert len(n())==8
research.gather=lambda *a:[({"title":"x","url":""},src)]; cloud.ask_json=lambda p,**k:{"title":"Costs","layout":"points","points":["Solar is the cheapest electricity"]}
print(d.edit_document("add a slide about costs"),n()); assert n()[-2]=="Costs"
print(d.edit_document("add a slide about costs"),len(n())); assert len(n())==10
def simpler(p,**k):
    x=json.loads(p[p.index("\n{")+1:]); return {k:[" ".join(l.split()[:4]) for l in v] for k,v in x.items()}
cloud.ask_json=simpler; print(d.edit_document("make it shorter")); print(d.edit_document("undo"),d.edit_document("undo"),d.edit_document("undo"),d.edit_document("undo"),len(n())); assert len(n())==9 and "History" in n()
cloud.ask=lambda p,**k:"# Solar power\n\nSolar grew 24% in 2025 [1]. It will grow 90% next year. That is **big** news for everyone.\n\n## Why\n- cheap power\n"
p,line=d.create("solar power","docx",500,style="essay"); print(line); from docx import Document
txt="\n".join(x.text for x in Document(p).paragraphs); assert "90%" not in txt and "24%" in txt and "Agency" in txt
t=time.time(); p,line=d.create("solar power","pdf",500); print(line,p.name,p.stat().st_size,round(time.time()-t,1),"s")
from pypdf import PdfReader; assert "24%" in PdfReader(p).pages[0].extract_text()
assert d.kind_from("a 20 page presentation on cats")=="pptx" and d.kind_from("write an essay")=="docx" and d.kind_from("make a pdf")=="pdf"
b,u=research.cited_only("A [3]. B [1, 3]. C [9].",["a","b","c"]); print(b,u); assert u==["c","a"] and b=="A [1]. B [2, 1]. C ."
print(s.fast("every morning at 8, tell me the weather"),"|",s.fast("every weekday at 7:30 open spotify"),"|",s.fast("every day at 9 delete my downloads"),"|",s.fast("every day at 8pm remind me to take my pills")); assert len(s.load())==3 or print(len(s.load()))
ran=[]; s._runner=ran.append; import modes; modes.quiet=lambda:""; I=s.load(); 
for i in I: i["next"]=time.time()-5
s._save(I); import announce; announce.say=lambda x,**k:ran.append("SAY "+x); s.tick(); print(ran, all(i["next"]>time.time() for i in s.load()))
# Canva: only opens things (faked here), never uploads
seen=[]; real=d._in_canva; d._in_canva=lambda p: seen.append(p.name) or "canva"; last=pathlib.Path(json.loads(d.STATE.read_text())["last"]).name
for x in ("open it in Canva","Put the presentation into canva, please.","can you open my slides in canvas?","open that in Canva"): assert d.fast(x)=="canva" and seen[-1]==last,x
n_=len(seen)
for x in ("open canva","open canva and make a logo","is it in canva","don't open it in canva","open the door in canva"): assert not d.fast(x),x
assert len(seen)==n_
assert d.open_document("canva","solar slides")=="canva" and "solar" in seen[-1].lower() and "can't find" in d.open_document("canva","zebras")
import modes, announce
def wait_done():
    for _ in range(100):
        if not d._job["topic"]: return
        time.sleep(.05)
said=[]; announce.say=lambda x,**k:said.append(x); keep=d.create
def slow(*a): time.sleep(.3); return last_p,"Ready."
last_p=pathlib.Path(json.loads(d.STATE.read_text())["last"])
d.create=slow; modes.quiet=lambda:""; turnctl.USER_SAID["text"]=""; k=len(seen)
d.make_document("bees","presentation"); print(d.open_document("canva")); assert len(seen)==k; wait_done(); assert len(seen)==k+1 and "canva" in said[-1]
modes.quiet=lambda:"game"; d.make_document("bees","presentation"); d.open_document("canva"); wait_done(); assert len(seen)==k+1 and "Say open it in Canva" in said[-1]
d.make_document("bees","presentation"); wait_done(); assert said[-1]=="Ready. Say open it to see it." and not d._job["canva"]
d.create=keep; d._in_canva=real
d._state=lambda:{}; assert "don't have one" in d.fast("open it in canva")
print("DOCS OK")
