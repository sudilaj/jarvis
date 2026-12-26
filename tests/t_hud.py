"""The HUD's live feed, on its own block of memory: nothing reaches the real HUD, no sound is played."""
import sys; sys.path.insert(0,'.')
import tempfile,pathlib,time,io,wave,json
import config; T=pathlib.Path(tempfile.mkdtemp()); config.APPDATA_DIR=T; config.MEMORIES_DIR=T
import numpy as np
import hud_feed as h, winutils
h._TAG+="-test"
bad=[]
def ck(n,ok,got=""):
    if not ok: bad.append(n); print("FAIL",n,got)
seen=[True]; winutils.hud_showing=lambda: seen[0]
def fresh(): h._live.clear(); h._last={}; h._seen["t"]=0; h._write()
tone=lambda f,s=1.0,r=16000,a=.3: a*np.sin(np.arange(int(r*s))*2*np.pi*f/r)
# ---- steps of a turn
fresh(); ck("empty",h.for_page()=={},h.for_page())
h.turn("  what is   the biggest star  ")
with h.step("ai","Gemini"): time.sleep(.02); mid=h.for_page()["turn"]
with h.step("tool","search_web"): pass
t=h.for_page()["turn"]
ck("heard",t["steps"][0]["label"]=="what is the biggest star",t); ck("lit while it runs",mid["steps"][1]["end"]==0); ck("then done",t["steps"][1]["end"]>t["steps"][1]["t"])
ck("plain names",[s["label"] for s in t["steps"][1:]]==["Gemini","Searching the web"],t)
try:
    with h.step("tool","open_app"): raise RuntimeError("x")
except RuntimeError: pass
else: ck("errors go on",False)
ck("failed step",h.for_page()["turn"]["steps"][-1].get("bad") is True)
h.done(); n=len(h.read()["turn"]["steps"])
with h.step("ai","Gemini"): pass
ck("background work isn't a step",len(h.read()["turn"]["steps"])==n)
h._live["turn"]["end"]-=20; h._write(); ck("old turns go away","turn" not in h.for_page())
h.turn("x")
for _ in range(40):
    with h.step("tool","open_app"): pass
ck("at most 24 steps",len(h.read()["turn"]["steps"])==24)
h.turn("my password: hunter2secret"); ck("no secrets in heard","hunter2secret" not in json.dumps(h.read()),h.read())
# ---- both voices
b=h.bands(tone(300,.08).astype(np.float32),16000); lo=int(np.argmax(b)); b2=h.bands(tone(3500,.08).astype(np.float32),16000); ck("low and high",lo<8<int(np.argmax(b2)),(b,b2))
ck("silence is flat",sum(h.bands(np.zeros(1280,np.float32),16000))==0)
fresh(); h.mic((tone(300,.08)*32767).astype(np.int16)); m=h.for_page()["mic"]; ck("your voice",len(m["b"])==16 and m["b"].strip("0"),m)
time.sleep(.65); ck("silent again","mic" not in h.for_page())
seen[0]=False; fresh(); h.mic((tone(300,.08)*32767).astype(np.int16)); h.voice("nothing.mp3"); ck("nothing measured when the HUD is closed",h.read()=={},h.read()); seen[0]=True; h._seen["t"]=0
w=io.BytesIO()
with wave.open(w,"wb") as f: f.setnchannels(1); f.setsampwidth(2); f.setframerate(24000); f.writeframes((np.concatenate([tone(400,1,24000),np.zeros(24000)])*32767).astype(np.int16).tobytes())
p=T/"v.wav"; p.write_bytes(w.getvalue()); h.voice(str(p))
for _ in range(100):
    if h.for_page().get("voice"): break
    time.sleep(.03)
v=h.for_page()["voice"]; k=len(v["env"])//16
ck("length",55<=k<=62,k); ck("loud then quiet",v["env"][160:176].strip("0")!="" and v["env"][16*45:16*46].strip("0")=="",v["env"][:16])
ck("sent once",list(h.for_page(str(v["id"]))["voice"])==["id","t"])
h.voice(str(T/"gone.wav")); p2=T/"bad.mp3"; p2.write_bytes(b"not sound"); h.voice(str(p2)); time.sleep(.3); ck("a broken file changes nothing",h.for_page()["voice"]["id"]==v["id"])
winutils.hud_showing=lambda: 1/0; h._seen["t"]=0
try: h.mic(np.zeros(1280,np.int16)); h.voice(str(p))
except Exception as e: ck("a failing window check never stops the recording",False,e)
winutils.hud_showing=lambda: True
# ---- cards and alerts
fresh(); h.tool_done("search_web",{"query":"sun size"},"The sun is **big** [1] https://x.y"); c=h.for_page()["cards"][0]
ck("card",(c["kind"],c["title"],c["body"])==("web","Sun size","The sun is big"),c)
h.tool_done("open_app",{"n":"x"},"Opened."); h.tool_done("get_weather",{},"Couldn't reach the weather."); ck("only results worth seeing",len(h.for_page()["cards"])==1)
for i in range(5): h.card("web",f"c{i}","b")
ck("three at most",len(h.for_page()["cards"])==3); h.card("web","c4","new"); ck("same title once",[x["title"] for x in h.for_page()["cards"]].count("c4")==1)
for x in h._live["cards"]: x["t"]-=30
h._write(); ck("cards go away","cards" not in h.for_page())
h.alert("timer","Tea",.2); ck("alert",h.for_page()["alert"]["text"]=="Tea"); time.sleep(.25); ck("alert over","alert" not in h.for_page())
# ---- websites he reads: a name, never an address
fresh(); h.source("https://www.Example.com:8080/secret?q=private"); h.source("https://user:pw@news.example.org/x"); h.source("https://www.example.com/again"); h.source(""); r=h.for_page()["sources"]
ck("site names only",[x["name"] for x in r]==["example.com","news.example.org"] and "private" not in json.dumps(h.read()) and "pw" not in json.dumps(h.read()),r); ck("each its own id",len({x["id"] for x in r})==2)
for x in h._live["sources"]: x["t"]-=6
h._write(); ck("old sites go away","sources" not in h.for_page())
import research,web_search,gemini_models
fresh(); _pt,_g=research.page_text,gemini_models.generate; research.page_text=lambda u: "x"*300 if "good" in u else ""
ck("a page he read, and one he couldn't",research._read({"url":"https://good.example/a","snippet":"s"})=="x"*300 and research._read({"url":"https://bad.example/a","snippet":"s"})=="s" and [x["name"] for x in h.for_page()["sources"]]==["good.example"],h.for_page())
_o={k:getattr(web_search,k) for k in ("_duckduckgo","_google_news","_wikipedia","_top_pages","_gemini")}; web_search._duckduckgo=lambda q:["a: b"]; web_search._google_news=lambda q:[]; web_search._wikipedia=lambda q:["c: d"]; web_search._top_pages=lambda q:[]; web_search._gemini=lambda:None; gemini_models.generate=lambda *a,**k: type("R",(),{"text":"Yes."})()
fresh(); web_search._free_answer("test","today"); ck("search: only sites that answered",{x["name"] for x in h.for_page()["sources"]}=={"duckduckgo.com","wikipedia.org"},h.for_page())
research.page_text,gemini_models.generate=_pt,_g; [setattr(web_search,k,v) for k,v in _o.items()]
# ---- "show me my week"
import tools,brain,hud_show,turnctl,games,toolkit,page_api
fresh(); opened=[]; hud_show._open_window=lambda: opened.append(1); toolkit.get_weather=lambda *a: "Sunny in Testville."; _w=page_api.waiting; winutils.hud_showing=lambda: seen[0]; page_api.waiting=lambda: [{"person":"Sam","n":3,"t":1}]
turnctl._state["source"]="wake"; ck("on the HUD",hud_show._line("weather")=="Sunny in Testville." and brain._new_fast("Hey Jarvis, show me the weather please")=="Sunny in Testville."); w=h.for_page()["view"]; ck("panel",w["kind"]=="weather" and opened==[],(w,opened))
for t,k in [("show me my week","plans"),("pull up my calendar","plans"),("can you show me my messages","messages"),("show me what's playing","music"),("bring up the forecast on the HUD","weather"),("show me how my PC is doing","system"),("show me your connections","links"),("show me my recent commands","activity")]:
    brain._new_fast(t); ck("show: "+t,h._live["view"]["kind"]==k,h._live["view"])
n=h._live["view"]["id"]
for t in ["show me a picture of a cat","let me show you how to log in","show me the news about Mars","show me the weather app settings in Windows","bring up Discord"]: ck("not a panel: "+t,not hud_show.fast(t) and h._live["view"]["id"]==n)
ck("hide it",hud_show.fast("close that")=="Closed." and h.for_page()["view"]["kind"]==""); ck("nothing open: not ours",hud_show.fast("close that")=="")
seen[0]=False; h._seen["t"]=0; games.wake_paused=lambda: False; hud_show.show_on_hud("weather"); ck("brings the window up",opened==[1]); games.wake_paused=lambda: True; k0=h._live["view"]["id"]; r=hud_show.show_on_hud("messages"); ck("not in a game",opened==[1] and h._live["view"]["id"]==k0 and "Sam" in r,r)
turnctl._state["source"]="telegram"; games.wake_paused=lambda: False; r=hud_show.show_on_hud("weather"); ck("from the phone: only words",r=="Sunny in Testville." and opened==[1] and h._live["view"]["id"]==k0); ck("unknown","weather" in hud_show.show_on_hud("the moon"))
turnctl._state["source"]=""; page_api.waiting=_w; seen[0]=True; h._seen["t"]=0; ck("offered to the AI when asked",any(f.__name__=="show_on_hud" for f in hud_show.TOOLS) and "show_on_hud" in tools.TOOL_MAP)
h._live["view"]["t"]-=10; h._write(); ck("old panel requests are ignored","view" not in h.for_page())
# ---- the block itself
good=h.read(); m=h._block(); keep=m[0:20]; m[8:20]=b"\x00garbage!!!!"; r=h.read(); ck("half-written: the last good one",r==good,r); m[0:20]=keep
h._live["voice"]={"id":1,"t":time.time(),"step":h.STEP,"env":"f"*(h.SIZE+10)}; h._write(); ck("too long is left out","voice" not in h.read()); ck("online check",h.internet() in (True,False))
# ---- the real hooks: tools, brain, planner, inbox, dashboard
import tools,planner,announce,inbox,dashboard,page_api
fresh(); h.turn("weather")
def get_weather(city: str = "") -> str:
    """x"""
    return "Sunny, 30 degrees."
ck("tools._wrap still answers","Sunny" in tools._wrap(get_weather)(city="Your City")); s=h.for_page(); ck("tool step and card",s["turn"]["steps"][-1]["n"]=="get_weather" and s["cards"][0]["kind"]=="weather",s)
page_api._waiting=lambda:{("w","Sam"):{"person":"Sam","texts":["secret plan"],"missed":2,"t":5}}; ck("radar has no message text",page_api.waiting()==[{"person":"Sam","n":3,"t":5}],page_api.waiting())
ck("battery alert",dashboard.hud_alert({"percent":14,"plugged":False})["kind"] in ("battery","offline")); h.internet=lambda: True
ck("plugged in is fine",dashboard.hud_alert({"percent":14,"plugged":True}) is None); ck("no battery",dashboard.hud_alert({"percent":None}) is None)
h.internet=lambda: False; ck("offline first",dashboard.hud_alert({"percent":14,"plugged":False})["kind"]=="offline")
import planner as _pl; _pl.add("timer","Tea",time.time()+300); _pl.add("event","Viva",time.time()+3*86400)
ck("map",{n["id"] for n in dashboard.hud_map()}=={"ai","web","discord","whatsapp","music","light","phone","screen"})
(T/"persona_fx.json").write_text(json.dumps({"to":"ultron","t":123})); ck("veins since the switch",dashboard.ultron_since(9)==123)
(T/"persona_fx.json").write_text(json.dumps({"to":"jarvis","t":123})); ck("or since the start",abs(dashboard.ultron_since(9)-time.time()+9)<2)
# ---- who is on the graphics card (Stats page)
import stats
home=str(config.BASE_DIR); P={1:(0,"explorer.exe"),2:(1,"pythonw.exe"),3:(2,"pythonw.exe"),4:(3,"msedgewebview2.exe"),5:(1,"msedgewebview2.exe"),6:(1,"python.exe"),7:(1,"ollama.exe"),8:(7,"ollama_llama_server.exe"),9:(3,"valorant-win64-shipping.exe")}
own=stats.own_pids(P,lambda p: home+r"\venv\Scripts\pythonw.exe" if p==2 else r"C:\Python\python.exe"); ck("his own programs",own=={2,3,4,7,8},own)
L="9, C:\\Riot Games\\VALORANT-Win64-Shipping.exe\n5, C:\\x\\msedgewebview2.exe\n4, C:\\x\\msedgewebview2.exe\n11, [Insufficient Permissions]\n"
ck("on the card",stats.on_card(L,own)=={"others":["Valorant","msedgewebview2","another program"],"own":["msedgewebview2"]},stats.on_card(L,own)); ck("nobody",stats.on_card("",own)=={"others":[],"own":[]})
ck("finds itself",__import__("os").getpid() in stats.own_pids(stats._processes()))
# ---- the music's sound: 16 numbers, one listener, closes itself
import music_feel as mf
t=np.arange(2048)/48000; mf._top[:]=.02; low=[mf.level(.4*np.sin(2*np.pi*90*t),48000) for _ in range(3)][-1]; hi=[mf.level(.4*np.sin(2*np.pi*5000*t),48000) for _ in range(3)][-1]
ck("bass and treble land apart",max(range(16),key=lambda i:int(low[i],16))<4 and max(range(16),key=lambda i:int(hi[i],16))>11,(low,hi))
mf._top[:]=.02; ck("silence is flat",mf.level(np.zeros(2048),48000)=="0"*16); mf._top[:]=.0006; q=mf.level(.004*np.sin(2*np.pi*90*t),48000); ck("quiet songs move too","f" in q,q)
started=[]
def pretend():
    started.append(1)
    while time.time()-mf._s["asked"]<.3:
        with mf._lock: mf._s.update(n=mf._s["n"]+1,frame="0123456789abcdef"); mf._lock.notify_all()
        time.sleep(.02)
    with mf._lock: mf._s.update(on=False,frame=""); mf._lock.notify_all()
real,mf._listen=mf._listen,pretend; a=[l for l in mf.frames(.4)]; b=[l for l in mf.frames(.2)]; ck("lines",len(a)>8 and "0123456789abcdef\n" in a,len(a)); ck("one listener",len(started)==1,started); time.sleep(.6); ck("closes itself",not mf._s["on"])
mf._s["error"]=time.time(); ck("no sound device: gives up, no loop",list(mf.frames(1))==[] and len(started)==1); mf._s["error"]=0; mf._listen=real
print("HUD BAD",len(bad),bad)
