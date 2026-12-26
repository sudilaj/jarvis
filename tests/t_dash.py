"""The dashboard's new pages: messages, one-tap buttons, "that was wrong", the weekly recap. Throwaway data, nothing sent or switched."""
import sys; sys.path.insert(0,'.')
import json,pathlib,re,tempfile,threading,time
import config; T=pathlib.Path(tempfile.mkdtemp()); config.MEMORIES_DIR=T
import turnctl,inbox,page_api,home_data,coach,learning,people,discord_store,island,planner,modes
turnctl.SENT_FILE=T/"sent.json"; home_data.BUTTONS=T/"b.json"; home_data.RECAP=T/"r.json"; coach.MEANINGS=T/"m.json"; coach.FIXES=T/"f.json"; config.HISTORY_FILE=T/"h.jsonl"
island.set_state=lambda *a,**k:None
bad=[]
def ck(n,ok,got=""):
    if not ok: bad.append(n); print("FAIL",n,got)
now=time.time(); convos={"whatsapp:Sam":[{"me":False,"text":"hey","t":now-900},{"me":True,"text":"hi","t":now-800}]}
inbox._convos=lambda:convos; inbox._remember=lambda b,t,me=False:convos.setdefault(inbox._key(b),[]).extend({"me":me,"text":x,"t":now} for x in ([t] if isinstance(t,str) else t))
people.load=lambda:[{"name":"Jo","whatsapp":"Jo W"}]; people.by_app=lambda a,c:None; people.find=lambda n:(None,""); discord_store.resolve_contact=lambda n:(n,False)
def b(texts,person="Sam",missed=0): return {"app":"whatsapp","person":person,"chat":person,"texts":texts,"t":now,"missed":missed}
inbox.READY.clear(); inbox.HELD.clear(); inbox._batch.clear()
x=b(["you up?","call me"],missed=1); inbox.HELD[inbox._key(x)]=x; inbox.READY.append(b(["yo"],"Alex"))
# ---- messages
ck("unread",page_api.unread()==4,page_api.unread())
m=page_api.messages(); t={k["key"]:k for k in m["threads"]}
ck("threads",set(t)=={"whatsapp:Sam","whatsapp:Alex"},t); s=t["whatsapp:Sam"]
ck("skipped kept",s["skipped"] and s["new"]==2 and s["missed"]==1 and [i["text"] for i in s["items"]]==["hey","hi","you up?","call me"],s)
ck("saved people",[p["key"] for p in m["people"]]==["whatsapp:Jo W"],m["people"])
page_api.seen("whatsapp:Sam"); ck("opened = read",page_api.unread()==1 and not inbox.HELD and len(inbox.READY)==1,page_api.unread()); ck("still in the thread","call me" in str(convos["whatsapp:Sam"]))
got={"reply":"Sure","gist":"wants a call"}; asked=[]
inbox.understand_messages=lambda b,avoid:(asked.append((b,avoid)),got)[1]
d=page_api.draft("whatsapp:Sam",["No"]); ck("draft",d["ok"] and d["reply"]=="Sure" and asked[0][0]["texts"]==["you up?","call me"] and asked[0][1]==["No"],(d,asked))
got={"reply":"","gist":"asks where you are"}; ck("needs you",not page_api.draft("whatsapp:Sam",[])["ok"]); ck("unknown chat",not page_api.draft("whatsapp:Nobody",[])["ok"])
# ---- sending: only to a chat he knows, never while he's busy, signed only when he wrote it
sent=[]; inbox._send=lambda b,t:(sent.append((b["chat"],t,turnctl.source())),"Sent to "+b["person"]+".")[1]; L=threading.Lock()
r=page_api.send("whatsapp:Sam"," on my way ","",L); ck("your words",r["ok"] and sent[-1]==("Sam","on my way","typed"),sent)
page_api.send("whatsapp:Sam","Sure","Sure",L); ck("his words are signed",sent[-1][1]==turnctl.sign("Sure"),sent[-1]); page_api.send("whatsapp:Sam","Sure thing","Sure",L); ck("changed = yours",sent[-1][1]=="Sure thing",sent[-1])
page_api.send("whatsapp:Jo W","hello","",L); ck("saved person",sent[-1][0]=="Jo W"); n=len(sent)
ck("unknown",not page_api.send("whatsapp:Stranger","hello","",L)["ok"] and not page_api.send("whatsapp:Sam","  ","",L)["ok"] and len(sent)==n)
class Busy:
    def acquire(s,timeout=0): return False
ck("busy",not page_api.send("whatsapp:Sam","x","",Busy())["ok"] and len(sent)==n)
def esc(b,t): raise turnctl.Cancelled()
inbox._send=esc; r=page_api.send("whatsapp:Sam","x","",L); ck("Esc",not r["ok"] and not L.locked() and not turnctl.busy(),r)
inbox._send=lambda b,t:"I couldn't open the chat."; ck("failure is a failure",not page_api.send("whatsapp:Sam","x","",L)["ok"])
# ---- "that was wrong"
rows=[{"id":"1","user":"open this code","ts":now}]; marks=[]; learning.load=lambda:rows; learning._relabel=lambda *a:marks.append(a)
r=page_api.handle({"do":"wrong","heard":"open this code","ts":now,"meant":"open Discord"},L); ck("taught",r["learned"] and marks==[("1","bad","I meant: open Discord")],(r,marks))
ck("same words",coach.meant("Open this code.")=="open Discord",coach.meant("Open this code.")); ck("not similar ones",coach.meant("open this code now")=="")
for heard,meant in (("call it a day","send Sam a message"),("clean up here","delete my downloads"),("good night then","shut down the PC"),("hm","open Discord"),("open Discord","Open Discord!")): ck("not a shortcut: "+heard,bool(coach.add_meaning(heard,meant)) and not coach.meant(heard))
ck("forget",coach.remove_meaning("open this code")["ok"] and coach.meant("open this code")==""); ck("nothing heard",not page_api.wrong("",0,"x")["ok"])
# ---- buttons
home_data.suggestions=lambda:[{"kind":"say","icon":"game","label":"Game: A","text":"open Game on A"},{"kind":"say","icon":"game","label":"Game: B","text":"open Game on B"},{"kind":"light","icon":"light","label":"Light","text":""},{"kind":"focus","icon":"focus","label":"Focus","text":""}]
ck("one of each",[x["label"] for x in home_data.buttons()]==["Game: A","Light","Focus"],home_data.buttons())
r=home_data.save_buttons([{"kind":"say","label":"Lo-fi","text":"play lo-fi","icon":"music"},{"kind":"light","label":"Light","icon":"<b>"}]); ck("saved",r["ok"] and r["buttons"][1]["icon"]=="star" and home_data.buttons()==r["buttons"],r)
ck("refused",not home_data.save_buttons([{"kind":"say","label":"x","text":""}])["ok"] and not home_data.save_buttons([{"kind":"run","label":"x","text":"y"}])["ok"] and not home_data.save_buttons([{"kind":"light","label":"x"}]*13)["ok"] and len(home_data.buttons())==2)
did=[]; import govee_tools; govee_tools.control_govee_light=lambda **k:(did.append(k),"Light is on.")[1]; govee_tools.get_govee_status=lambda *a:"Bulb is off, at 60% brightness."
planner.focus_mode=lambda m:(did.append(m),"Focus.")[1]; modes.focusing=lambda:False
i=home_data.buttons(); r=home_data.run_button(i[0]["id"],lambda t:(did.append(t),{"ok":True,"reply":"Playing."})[1]); ck("runs what you'd say",did==["play lo-fi"] and r=={"ok":True,"message":"Playing."},(did,r))
r=home_data.run_button(i[1]["id"],None); ck("light toggles",did[-1]["power"]=="on" and r["light"]["on"],(did,r)); home_data.run_button(i[1]["id"],None); ck("and back",did[-1]["power"]=="off",did)
home_data.save_buttons(None); home_data.run_button("focus",None); ck("focus",did[-1]==30,did); ck("gone button",not home_data.run_button("nope",None)["ok"])
# ---- the week
H=[{"heard":"open Chrome","ts":now-3600*k-60,"outcome":"done","latency_ms":2000,"brain":"instant","tools":["open_app"]} for k in range(9)]+[{"heard":"yes please","ts":now-50,"outcome":"done","latency_ms":2000,"tools":[]}]*3
H+=[{"heard":"x y","ts":now-8*86400,"outcome":"done","latency_ms":6000,"tools":[]}]*10+[{"heard":"","ts":now,"outcome":"no_speech"}]*5
r=home_data.recap(now,H); ck("recap",(r["count"],r["count_before"],r["speed"],r["speed_before"],r["instant"])==(12,10,2000,6000,9),r); ck("asked most",r["asked"]==[["open Chrome",9]],r["asked"]); ck("seven days",len(r["days"])==7 and sum(x["n"] for x in r["days"])==12,r["days"])
ck("too little says nothing",home_data.recap(now,H[:3])["speed"] is None)
import cloud; seen=[]; cloud.ask_json=lambda p,**k:(seen.append(p),{"best":[0,2,2]})[1]
its=[{"reply":f"line {i}","tools":[]} for i in range(3)]+[{"reply":"SECRET","tools":["read_messages"]}]
r=page_api.funny(its); ck("funny",r["best"]==["line 0","line 2"] and "SECRET" not in seen[0],(r,seen))
# ---- song covers
import io; from PIL import Image,ImageDraw
def cov(back,shape=None,bars=False):
    im=Image.new("RGB",(320,180),(0,0,0)) if bars else Image.new("RGB",(300,300),back); d=ImageDraw.Draw(im); bars and d.rectangle((70,0,249,179),fill=back); shape and d.ellipse((100,60,220,180),fill=shape); o=io.BytesIO(); im.save(o,"PNG"); return o.getvalue()
home_data._use_cover("a|x|y",cov((20,20,24),(40,90,220))); ck("cover",home_data.cover()["src"].startswith("data:image/jpeg;base64,")); i0=home_data.cover()["id"]
home_data._use_cover("a|x|z",cov((210,60,40),bars=True)); ck("black bars are cut off",Image.open(io.BytesIO(__import__("base64").b64decode(home_data.cover()["src"].split(",")[1]))).getpixel((3,128))[0]>180); ck("new song, new id",home_data.cover()["id"]!=i0)
home_data._use_cover("a|bad|z",b"not a picture"); ck("broken cover is survived",home_data.cover()["src"]=="")
pg=pathlib.Path("dashboard_ui/index.html").read_text(encoding="utf-8"); ck("the song never changes the colours",not re.search(r"song\b",pg[pg.index("function themeGoal"):pg.index("function putTheme")]) and "tintTo" not in pg)
ck("hours of the day",len(home_data.recap()["hours"])==24)
# ---- the page itself
h=pathlib.Path("dashboard_ui/index.html").read_text(encoding="utf-8"); ids=re.findall(r'\bid="([\w-]+)"',re.sub(r"<script.*?</script>","",h,flags=re.S))
ck("no id twice",len(ids)==len(set(ids)),sorted({i for i in ids if ids.count(i)>1})); ck("token placeholder","__JARVIS_TOKEN__" in h); ck("no keys in the page",not re.search(r"AIza[\w-]{20}|gsk_\w{20}",h))
for p in ("overview","recap","hud","messages","apps","activity","memories","commands","training","review","lab","settings","updates","logs"): ck("page "+p,f'id="p-{p}"' in h)
print("DASH BAD",len(bad))
