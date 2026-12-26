"""Live replies in Discord, against a pretend Discord: nothing is sent, clicked or typed for real."""
import sys; sys.path.insert(0,'.')
import tempfile,pathlib,time,threading
import config; T=pathlib.Path(tempfile.mkdtemp()); config.APPDATA_DIR=T; config.MEMORIES_DIR=T
import turnctl; turnctl.SENT_FILE=T/"sent.json"
import announce,chat_reply,group_chat,winutils,system_tools,uiautomation as auto,agent
import discord_live as d
group_chat.STATE_FILE=T/"g.json"
bad=[]
def ck(n,ok,got=""):
    if not ok: bad.append(n); print("FAIL",n,got)
# ---- reading a message's name
p=d.parse_name
ck("plain",p("Sam , um , 23:36")=={"sender":"Sam","to":"","text":"um"},p("Sam , um , 23:36"))
ck("tag+answer",p("Sam Server Tag: >.< replying to Alex , yes, ok , sure , 11:36 PM")=={"sender":"Sam","to":"Alex","text":"yes, ok , sure"},p("Sam Server Tag: >.< replying to Alex , yes, ok , sure , 11:36 PM"))
ck("edited",p("Sam , hi , 23:36 , edited")["text"]=="hi"); ck("no time",p("Sam , hi there")["text"]=="hi there"); ck("not a message",p("Sam started a call")=={})
# ---- a pretend Discord
said=[]; announce.say=lambda t,**k:said.append(t)
winutils.is_foreground_fullscreen=lambda:False; group_chat._idle_seconds=lambda:99
REAL_FIND=system_tools._find_discord_main_window; system_tools._find_discord_main_window=lambda:{"hwnd":1}
class NoCom:
    def __enter__(s): return s
    def __exit__(s,*a): return False
auto.UIAutomationInitializerInThread=NoCom
class R: top=1000
class Box:
    CachedBoundingRectangle=R
    def SetFocus(s): pass
class World:
    def __init__(w): w.chat="Friends"; w.msgs=[]; w.box=""; w.bar=None; w.isfront=True; w.sent=[]; w.keys=[]; w.reply_works=True; w.wrong=False; w.n=100
    def add(w,who,text,to="",mine=False): w.n+=1; w.msgs.append({"id":w.n,"sender":who,"text":text,"to":to,"mine":mine,"image":None,"key":f"chat-messages-7-{w.n}","yours":mine})
W=World()
class Fake:
    def __init__(s,h): pass
    def newest(s): return W.msgs[-1]["key"] if W.msgs else ""
    def read(s,last=30): return {"chat":W.chat,"channel":"7" if W.chat=="Friends" else "8","messages":[dict(m) for m in W.msgs]}
    def box(s): return Box()
    def typed(s,b): return W.box.strip()
    def reply_bar(s,b): return W.bar
    def front(s): return W.isfront
    def bring(s): W.isfront=True; return True
    def paste(s,t): W.box+=t
    def press_reply(s,m):
        if not W.reply_works: return False
        W.bar="Replying to "+("Nobody Else" if W.wrong else m["sender"])+" ON"; W.to=m; return True
    def key(s,k):
        W.keys.append(k)
        if k=="enter": W.sent.append((W.to["text"] if W.bar else None,W.box)); W.add("Me",W.box.replace("\n"," "),mine=True); W.box=""; W.bar=None
        if k=="escape": W.bar=None
        if k=="delete": W.box=""
Real=d.Screen; d.Screen=Fake
asked=[]
def ai(parts):
    import re
    asked.append(parts[0]); return {"replies":[{"n":int(n),"reply":f"answer to {t}"} for n,t in re.findall(r"^\[(\d+)\] [^:]*: (.*)$",parts[0],re.M)]}
chat_reply._ask_json=ai
d.LOOK,d.QUIET,d.BURST,d.GAP=.05,.15,.6,.05
keys={}; REAL=winutils.user32
class U:
    def __getattr__(s,n): return getattr(REAL,n)
    def GetAsyncKeyState(s,k): return keys.pop(k,0)
    def GetForegroundWindow(s): return 5
winutils.user32=U(); winutils.focus_window=lambda h:None
def wait(f,s=6):
    e=time.time()+s
    while time.time()<e and not f(): time.sleep(.03)
    return f()
def halt(): d.stop(); wait(lambda:not d._state["on"])
# ---- once: each message gets its own reply, the same line only once
W.add("Me","old",mine=True)
for _ in range(5): W.add("Alex","how big is the sun")
W.add("Sam","whats with the -J")
turnctl.begin("telegram",asker=lambda q:False); turnctl.USER_SAID["text"]="read and reply"
r=chat_reply.reply_in_chat(app="discord"); turnctl.end()
ck("phone: once",r.startswith("Sent 2 replies") and not d.running(),r)
ck("each on its own message",[s[0] for s in W.sent]==["how big is the sun","whats with the -J"],W.sent)
ck("signed",W.sent[0][1].startswith("answer to how big is the sun\n-"),W.sent[0]); ck("one request",len(asked)==1)
ck("nothing new",d.start(once=True).startswith("Nobody has said"),d.start(once=True))
ck("other chat",d.start("Zebra").startswith("Zebra isn't open"),d.start("Zebra"))
# ---- live: keeps going
W.sent.clear(); W.add("Sam","one")
turnctl.USER_SAID["text"]="read and reply"; r=chat_reply.reply_in_chat(app="discord"); ck("says how to stop","Backspace" in r and d.running(),r)
ck("first",wait(lambda:len(W.sent)==1),W.sent); W.add("Alex","two"); W.add("Sam","three")
ck("keeps answering",wait(lambda:len(W.sent)==3),W.sent); ck("in order",[s[0] for s in W.sent]==["one","two","three"],W.sent)
ck("asked again",d.start().startswith("I'm already"))
# your own typing, another chat, a game, a voice command: he waits
def holds(name,on,off):
    n=len(W.sent); on(); W.add("Sam",name); time.sleep(.6); ck(name+": waits",len(W.sent)==n,W.sent[n:]); off(); ck(name+": then answers",wait(lambda:len(W.sent)==n+1),W.sent[n:])
def box(t): W.box=t
holds("my own words",lambda:box("hello th"),lambda:box(""))
def chat(c): W.chat=c
holds("elsewhere",lambda:chat("Other"),lambda:chat("Friends"))
holds("a game",lambda:setattr(winutils,"is_foreground_fullscreen",lambda:True),lambda:setattr(winutils,"is_foreground_fullscreen",lambda:False))
d.LOCK=threading.Lock(); holds("talking to him",d.LOCK.acquire,d.LOCK.release); d.LOCK=None
# ---- never the wrong person
n=len(W.sent); W.wrong=True; W.add("Sam","who"); wait(lambda:len(W.sent)>n); W.wrong=False
ck("wrong bar: closed, name in front",W.sent[n][0] is None and W.sent[n][1].startswith("Sam: "),W.sent[n:])
n=len(W.sent); W.reply_works=False; W.add("Sam","hm"); wait(lambda:len(W.sent)>n); W.reply_works=True; ck("no button: name in front",W.sent[n][1].startswith("Sam: "),W.sent[n:])
# ---- Backspace
def press(k,*more): keys.update({k:0x8001,**{m:0x8000 for m in more}}); time.sleep(.15)
press(0x08,0x12); ck("Alt+Backspace isn't a stop",d.running())
press(0x41); press(0x08); ck("fixing a typo isn't a stop",d.running())
turnctl.OWN_BACK["t"]=time.time(); time.sleep(2.0); turnctl.OWN_BACK["t"]=time.time(); press(0x08); ck("his own isn't a stop",d.running())
time.sleep(.6); said.clear(); press(0x08); ck("yours stops him",wait(lambda:not d.running())); ck("and he says so",wait(lambda:said and said[0].startswith("Stopped. I sent")),said)
n=len(W.sent); W.add("Sam","still there?"); time.sleep(.5); ck("stopped is stopped",len(W.sent)==n)
# ---- stopped with a reply in the box: it comes out again
W.add("Sam","slow one"); real=Fake.paste
def paste(s,t): W.box+=t; d.stop()
Fake.paste=paste; n=len(W.sent); d.start(); wait(lambda:not d.running()); Fake.paste=real; ck("cleaned up",W.box=="" and W.bar is None and len(W.sent)==n,(W.box,W.bar))
# ---- quota
def out(parts): raise chat_reply.QuotaError("Used up")
chat_reply._ask_json=out; said.clear(); W.add("Sam","q"); d.start(); wait(lambda:not d.running()); ck("quota",wait(lambda:said and said[0].startswith("Used up")),said); chat_reply._ask_json=ai
# ---- the voice commands
import brain
calls=[]; old=dict(brain.TOOL_MAP)
brain.TOOL_MAP["reply_in_chat"]=lambda **k:calls.append(k) or "ok"; brain.TOOL_MAP["stop_group_chat"]=lambda **k:calls.append("stop") or "ok"
def say(t): calls.clear(); brain._read_reply(t); return calls[0] if calls else None
ck("what they're talking about",(say("Read my screen and reply to what they're talking about.") or {}).get("chat")=="",calls)
ck("a name stays",(say("Read and reply to Sam") or {}).get("chat")=="Sam",calls)
for t in ("Stop replying.","Okay, you can stop replying now","stop reading and replying to everyone"): ck(t,say(t)=="stop",calls)
for t in ("stop the timer","don't stop replying","stop replying to Sam and call me"): ck(t,say(t)!="stop",calls)
brain.TOOL_MAP.update(old)
# ---- "stay active" means the chat you're looking at, not an old WhatsApp one
group_chat.save({**group_chat.DEFAULT,"chat":"Old Group","app":"whatsapp"}); chat_reply.screen_app=lambda:("discord",1)
r=group_chat.start_group_chat(app="discord"); ck("stay active: this chat","Friends" in r and not group_chat.load()["active"],r)
r=group_chat.stop_group_chat(); ck("stop by voice","Friends" in r,r); wait(lambda:not d.running())
# ---- the real reader, on the old Discord's layout and on the app that replaced it (Dec 2026)
class Rc:
    def __init__(s,t,b,l=400,r=2000): s.top,s.bottom,s.left,s.right=t,b,l,r
class El:
    def __init__(s,kind,name="",id="",cls="",kids=(),at=(0,30)): s.CachedControlType,s.CachedName,s.CachedAutomationId,s.CachedClassName,s.kids=kind,name,id,cls,list(kids); s.CachedBoundingRectangle=s.CurrentBoundingRectangle=Rc(*at)
def under(e): return [x for k in e.kids for x in (k,*under(k))]
class Tree(Real):
    def __init__(s,root): s.root=root; s.names=set(); s.uia=type("U",(),{"CreatePropertyCondition":lambda *a:a[2]})(); s.hwnd=1
    def _all(s,el,kind=None,scope=4): return [x for x in (el.kids if scope==2 else under(el)) if not kind or x.CachedControlType==kind]
    def _root(s):
        s.root.FindFirst=lambda scope,name:next((x for x in under(s.root) if x.CachedName==name),None); return s.root
B,E,L,T_,G,I=d._BUTTON,d._EDIT,d._LIST,d._TEXT,d._GROUP,50007
def panel(*names): return El(G,"User status and settings",kids=[El(B,"Manage profile and status",kids=[El(T_,n) for n in names]),El(B,"Mute"),El(T_,"not a name")])
def old(n,name,edit=False): return El(I,id=f"chat-messages-7-{n}",kids=[El(G,name,cls="message_x"),*([El(B,"Edit")] if edit else [])])
def now(n,name): return El(I,name,kids=[El(G,name,id=f"chat-messages-7-{n}",kids=[El(T_,"x"),El(G,"x",id=f"message-content-{n}")])])
for label,rows,me in (("old",[old(1,"Sam , hi , 23:36"),old(2,"Nick , mine , 23:37",True),old(3,"Me , too , 23:38")],panel("Me","me_1")),
                      ("new",[now(1,"Sam , hi , 24/12/2026 03:05"),El(I,"Sam started a call",kids=[El(G,"Sam started a call",id="chat-messages-7-9")]),now(2,"me_1 Server Tag: X! , mine , Yesterday at 23:37"),now(3,"Me , too , 23:38")],panel("Me","Idle","me_1"))):
    s=Tree(El(G,kids=[me,El(L,"Messages in Friends",kids=rows)])); r=s.read()
    ck(label+" read",(r.get("chat"),r.get("channel"),[(m["text"],m["mine"]) for m in r.get("messages",[])])==("Friends","7",[("hi",False),("mine",True),("too",True)]),r); ck(label+" newest",s.newest()=="chat-messages-7-3",s.newest())
ck("a status isn't your name",s._me(s._root())=={"me","me_1"},s._me(s._root()))
ck("time stays out of the text",p("Sam , see you at 10:30 , 24/12/2026 03:05")["text"]=="see you at 10:30",p("Sam , see you at 10:30 , 24/12/2026 03:05"))
s=Tree(El(G,kids=[El(L,"Messages in F",kids=[now(1,"Sam , 1 attachment , 03:05")])])); ck("a file",s.read()["messages"][0]["text"]=="[a file]")
box=El(E,"Message @sam",at=(1431,1515)); s=Tree(El(G,kids=[El(T_,"Alex",at=(1392,1420)),El(T_,"Replying to Sam",at=(1405,1444)),box])); ck("bar: only its own name",s.reply_bar(box)=="Replying to Sam",s.reply_bar(box))
s=Tree(El(G,kids=[El(T_,"Replying to ",at=(1390,1410)),El(T_,"Sam",at=(1391,1410)),box])); ck("bar: old wording","Sam" in s.reply_bar(box),s.reply_bar(box))
ck("no bar",Tree(El(G,kids=[box])).reply_bar(box) is None)
W.reply_works=True; keep=Fake.press_reply; Fake.press_reply=lambda s,m:"yours"; W.sent.clear(); ck("never answers yourself","own message" in d.send(Fake(1),{"sender":"Nick","text":"x","id":1,"key":"k"},"hey","Friends") and not W.sent); Fake.press_reply=keep
# ---- finding Discord's window whatever its class, starting the current version, and "Sent" only when it left the box
wins={5:("Discord Overlay",(1900,1000)),6:("Discord",(300,300)),7:("Friends - Discord",(1900,1000))}
import ctypes
class U2:
    def EnumWindows(s,cb,l): [cb(h,0) for h in wins]
    def GetWindowThreadProcessId(s,h,p): return 1
    def IsWindowVisible(s,h): return 1
sv=(winutils.window_title,winutils.window_class,winutils.process_exe,system_tools._user32,system_tools._size)
winutils.window_title=lambda h:wins[h][0]; winutils.window_class=lambda h:"Zed::Window"; winutils.process_exe=lambda p:"discord.exe"; system_tools._user32=lambda:U2(); system_tools._size=lambda h:wins[h][1]
f=REAL_FIND(); ck("the new window",f and f["hwnd"]==7,f)
winutils.window_title,winutils.window_class,winutils.process_exe,system_tools._user32,system_tools._size=sv
ran=[]; P,X=system_tools.subprocess.Popen,system_tools.os.path.exists; system_tools.subprocess.Popen=lambda a,**k:ran.append(a); system_tools.os.path.exists=lambda f:True; system_tools._wake_discord(); system_tools.subprocess.Popen,system_tools.os.path.exists=P,X
ck("starts the current version",ran and ran[0][0].endswith(r"Discord\Discord.exe") and len(ran[0])==1,ran)
class V:
    def __init__(s,*v): s.v=list(v)
    def GetValuePattern(s): return type("P",(),{"Value":s.v.pop(0) if len(s.v)>1 else s.v[0]})()
bh=system_tools._box_holds; ck("reached the box",bh(V("","Boo"),"Boo",True,1) is True); ck("left the box",bh(V("Boo",""),"Boo",False,1) is True); ck("still there",bh(V("Boo"),"Boo",False,.2) is False); ck("can't tell",bh(object(),"Boo",False,.2) is None)
print("REPLY BAD",len(bad))
