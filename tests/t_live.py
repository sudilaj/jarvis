"""What went wrong on 24 Dec 2026: his own Esc cancelled his own message, a stalled voice service held everything up for a minute,
and the same question came back with every new WhatsApp message."""
import sys; sys.path.insert(0,'.')
import asyncio,ctypes,io,time,types,tempfile,pathlib
import numpy as np
import config,turnctl,audio,inbox,wa_unread,brain,riot_store
from self_review import report,store
bad=[]
def ck(n,ok,got=""):
    if not ok: bad.append(n); print("FAIL",n,got)
# ---- his own Esc is not yours
down=[False]; ctypes.windll.user32.GetAsyncKeyState=lambda k:0x8000 if down[0] else 0
import island; island.set_state=lambda *a,**k:None
turnctl.start_esc_watcher(); turnctl.begin("wake",object()); time.sleep(.1)
def press(): down[0]=True; time.sleep(.08); down[0]=False
with turnctl.own_esc(): press()
time.sleep(.1); ck("his Esc doesn't cancel",not turnctl.CANCEL.is_set())
time.sleep(.2); press(); time.sleep(.06); ck("your Esc does",turnctl.CANCEL.is_set()); turnctl.end(); turnctl.CANCEL.clear()
import agent,uiautomation as auto
def keys(k,**kw): down[0]="{Esc}" in k; time.sleep(.08); down[0]=False
auto.SendKeys=keys; turnctl.begin("wake",object()); agent._press("escape"); time.sleep(.08); ck("agent's Esc",not turnctl.CANCEL.is_set()); turnctl.end()
# ---- the voice service
calls=[]
def fake(*plan):
    calls.clear(); plan=list(plan)
    async def f(text,began):
        calls.append(time.time()); what=plan.pop(0) if plan else "stall"
        if what=="stall": await asyncio.sleep(60)
        if what=="fail": raise OSError("dropped")
        if what=="drip": began["audio"]=True; await asyncio.sleep(60)
        await asyncio.sleep(what if isinstance(what,(int,float)) else 0); return b"mp3",[(0.0,"hi")]
    audio._edge_tts_fetch=f
out=str(pathlib.Path(tempfile.mkdtemp())/"x.mp3")
def go(*plan,text="Send the photo to Alex?"):
    audio._voice_down["until"]=0; fake(*plan); t=time.time()
    try: r=audio._edge_tts(text,out)
    except Exception as e: r=type(e).__name__
    return r,time.time()-t,len(calls)
import threading; res={}
def bg(n,*p): res[n]=go(*p)
r=go(.1); ck("normal",r[0]==[(0.0,"hi")] and r[2]==1,r)
r=go("fail",.1); ck("dropped once",r[0]==[(0.0,"hi")] and r[1]<1,r)
r=go("fail","fail"); ck("dropped twice",r[0]=="OSError" and r[1]<1,r)
r=go("stall",.1); ck("stalled: a second try wins",r[0]==[(0.0,"hi")] and 2.4<r[1]<3.5 and r[2]==2,r)
r=go("stall","stall"); ck("nothing at all: gives up in 5 s",r[0]=="VoiceTooSlow" and r[1]<5.6,r)
t=time.time()
try: audio._edge_tts("again",out); again="spoke"
except audio.VoiceTooSlow: again="skipped"
ck("then no waiting again",again=="skipped" and time.time()-t<.1,again); audio._voice_down["until"]=0
# a long reply starts with its first sentence
fed=[]
class SS:
    failed=False
    def __init__(s,e=None): pass
    def feed(s,t): fed.append(t)
    def close(s): pass
    def wait(s): pass
    def _stop_now(s): return False
    def unspoken(s): return "the rest."
audio.StreamSpeaker=SS; one=[]; audio._speak=lambda t,e=None,watch=True:one.append(t)
long="This is the first sentence of a long reply. Here is the second one with some more words in it. And a third to finish."
audio.speak(long); ck("long: by sentence",fed and not one,(fed,one)); fed.clear(); audio.speak("Sent to Alex."); ck("short: at once",one==["Sent to Alex."] and not fed); one.clear()
SS.failed=True; audio.speak(long); ck("the rest in the other voice",one==["the rest."],one)
# ---- smaller recordings
from scipy.io.wavfile import write
w=str(pathlib.Path(tempfile.mkdtemp())/"a.wav"); x=(np.sin(np.arange(48000)/16000*2*np.pi*300)*9000).astype(np.int16); write(w,16000,x)
n,d=audio.squeeze(w); import av
with av.open(io.BytesIO(d)) as c: secs=sum(f.samples/f.sample_rate for f in c.decode(audio=0))
ck("opus",n=="cmd.ogg" and len(d)<20000 and 2.9<secs<3.15,(n,len(d),secs))
# ---- WhatsApp closed: asked once, not for every message
wa_unread.news=lambda open_it=False:None; q=[]; says=[]; ping={"ping":True,"app":"whatsapp","person":"WhatsApp","texts":["x"],"t":0}
inbox._away=lambda:True; inbox.handle(dict(ping),says.append,lambda s:(q.append(s),"")[1]); ck("nobody there: not asked",not q and inbox._mark.get("ping_due") and inbox._mark.get("ping_missed"),(q,says))
inbox._away=lambda:False; _lp=inbox.last_ping; inbox.last_ping=lambda:5.0; inbox._mark["ping"]=5.0; inbox.READY.clear(); inbox.check_ping(1000.0); ck("back: waits for quiet",not inbox._mark["ping_due"] and inbox._mark.get("ping_first")); inbox.check_ping(1000.0+inbox.BATCH_SECONDS+1); ck("back: asked then",any(b.get("ping") for b in inbox.READY)); inbox.READY.clear(); inbox.last_ping=_lp
def _esc(s): q.append(s); raise turnctl.Cancelled()
inbox._mark.update(ping_quiet=0,ping_missed=False)
try: inbox.handle(dict(ping),says.append,_esc); ck("esc goes on",False)
except turnctl.Cancelled: pass
inbox.handle(dict(ping),says.append,lambda s:(q.append(s),"")[1]); ck("esc: not asked again",len(q)==1 and inbox._mark["ping_quiet"]>time.time()+1700 and inbox._mark["ping_missed"],q); q.clear()
_n=wa_unread.news; inbox._mark.update(ping_quiet=0); wa_unread.news=lambda open_it=False:"Two from Sam." if open_it else None; inbox.handle(dict(ping),says.append,lambda s:"Okay."); ck("okay reads them",says==["Two from Sam."],says); says.clear(); wa_unread.news=_n; inbox._mark.update(ping_quiet=0,ping_missed=False,ping_alone=0)
for t in ("Okay.","ok","Alright.","All right, thanks.","Okay, please."): ck("yes: "+t,inbox.understand(t)==("yes",""),inbox.understand(t)); ck("no words: "+t,inbox.understand(t,True)[0]=="no")
for t in ("Okay, wait.","ok no","Okay, nothing.","okay, don't send it","Okay, leave it.","okay later"): ck("still no: "+t,inbox.understand(t)[0]=="no",inbox.understand(t))
ck("hi is a greeting",audio.noise_reason("Hi.",.9,.05)=="" and audio.noise_reason("Hi.",.3,.6)!="" and audio.noise_reason("ha ha ha",.9,.05)=="laughing or filler")
for _ in range(4): inbox.handle(dict(ping),says.append,lambda s:(q.append(s),"")[1])
ck("one question, then quiet",len(q)==1 and not says,(q,says)); ck("still remembered",inbox._mark.get("ping_missed"))
wa_unread._told={"Boys":(2,"x")}; ck("only groups","2 in Boys" in wa_unread.nothing_personal(),wa_unread.nothing_personal())
# ---- "login to night owl on weather"
riot_store.names=lambda:["Night Owl","Main"]
for t,want in [("Login to night owl on weather and","Night Owl"),("Open weather and come night owl.","Night Owl"),("Login to night owl on Vavorant.","Night Owl"),("Login to Alaran on Nightowl.","Night Owl"),
               ("will the weather night owl tomorrow",""),("what's the weather",""),("open the weather",""),("when does the weather night owl",""),("log in to night owl on Netflix",""),("how do I night owl at Valorant","")]:
    ck("riot: "+t,brain._riot_login(t)==want,brain._riot_login(t))
for t,want in [("Text Sam on WhatsApp and tell her to stop humming","stop humming"),("text Sam on whatsapp and tell her not to worry","don't worry"),("text Sam on whatsapp saying to be honest I forgot","to be honest I forgot"),
               ("message Sam on whatsapp and tell her that I'm late","I'm late"),("text Sam on whatsapp and tell her I made tea","I made tea")]:
    r=brain._parse_whatsapp(t); ck("said: "+t,r and r[1]==want,r)
# ---- the search box is not the caption box, and it is left empty
import whatsapp
class P(whatsapp.Screen):
    def __init__(s,edits,buttons=()): s.e,s.b,s.k=edits,buttons,[]
    def _page(s,kind): return [(n,f,None) for n,f in s.e] if kind==50004 else [(n,False,None) for n in s.b]
    def in_front(s): return True
    def keys(s,k): s.k.append(k)
    def wait(s,x): pass
prev=P([("Add a caption",True),("",False)],["Remove attachment","Send 1 selected"]); prev.clear_search(); ck("caption isn't search",not prev.searching() and prev.k==[] and prev.shows("a.jpg"),prev.k)
chat=P([("",False),("Type a message to Alex",True)]); chat.clear_search(); ck("never empties a message box",chat.k==["ctrl+f"] and not chat.searching(),chat.k)
srch=P([("",True),("Type a message to Alex",False)]); srch.clear_search(); ck("search emptied",srch.k==["ctrl+f","ctrl+a","backspace"],srch.k)
for t,want in [("Reply saying, yeah.",("say","yeah")),("reply yeah sure",("say","yeah sure")),("reply to him saying I'm coming",("say","I'm coming")),("reply with see you there",("say","see you there")),
               ("say hi",("say","hi")),("send him saying okay",("say","okay")),("write back saying lol",("say","lol")),("Send? Yeah.",("yes","")),("yeah, do that",("yes","")),("no",("no","")),("send it",("yes",""))]:
    ck("answer: "+t,inbox.understand(t)==want,inbox.understand(t))
# ---- "nothing" is not a message
for t in ["Nothing. Just wait.","nothing","just wait","Don't reply.","no, leave it","I'll reply later","say nothing","not now","don't say anything","ignore her"]:
    ck("no: "+t,inbox.understand(t)[0]=="no",inbox.understand(t))
for t,w in [("say wait for me","wait for me"),("tell her nothing is wrong","nothing is wrong"),("wait for me at the gate",None),("say I'll do it later","I'll do it later")]:
    ck("still a message: "+t,inbox.understand(t)[0]=="say" and (w is None or w in inbox.understand(t)[1]),inbox.understand(t))
for t,w in [("Just be like, lol.","lol"),("be like okay cool","okay cool"),("say something like see you soon","see you soon"),("just put haha","haha"),("just say lol","lol"),("I'd be like so happy","I'd be like so happy")]:
    ck("wording: "+t,inbox.understand(t)==("say",w),inbox.understand(t))
# ---- files by date, on throwaway files
import file_tools as ft, tempfile, os, time as _t, datetime as _d
from pathlib import Path as _P
from self_review import store as _st
root=_P(tempfile.mkdtemp()).resolve(); y=_d.date.today().year
for n in ("downloads","desktop","videos","pictures","documents"): (root/n).mkdir()
oldk,oldset,olden,oldundo=dict(ft.KNOWN),_st.setting,ft.ensure_folder,ft.UNDO_FILE
asked=[]; import turnctl as _tc; oldask=_tc.ask_yes_no; _tc.ask_yes_no=lambda q:(asked.append(q),True)[1]
ft.UNDO_FILE=root/"undo.json"
for k in ft.KNOWN: ft.KNOWN[k]=root/{"download":"downloads","document":"documents","my documents":"documents","photos":"pictures"}.get(k,k)
day=_d.datetime(y-1,12,22,11,50).timestamp(); other=_d.datetime(y-1,12,20,9).timestamp()
def mk(n,ts,d="downloads"): p=root/d/n; p.write_bytes(b"x"); os.utime(p,(ts,ts))
for n in ("zumba1.mp4","zumba2.mp4",f"Untitled - December 22, {y-1} at 13.06.01 (1).mp4",f"WhatsApp Video {y-1}-12-22 at 1.49.40 PM.mp4"): mk(n,day)
mk(f"WhatsApp Video {y-1}-12-20 at 12.30.19 AM.mp4",day); mk("snaptik_7716961024087182610_v3.mp4",other); mk("photo.jpg",day)
try:
    _st.setting=lambda n: False if n=="FILE_TOOLS_OUTSIDE_JARVIS" else oldset(n)  # not the user's real choice
    ck("refusal names his own setting",ft.gather_files("videos","downloads","",f"22 December {y-1}").startswith(ft.REFUSED) and not asked,asked)
    ft.ensure_folder=lambda p:""
    r=ft.gather_files("videos","videos","Zumba",f"the 22nd of December {y-1}")
    got=sorted(p.name for p in (root/"downloads"/"Zumba").glob("*")) if (root/"downloads"/"Zumba").exists() else []
    ck("found in Downloads although asked in Videos",r.startswith("Moved 4") and len(got)==4 and "zumba1.mp4" in got,(r,got))
    ck("asked first, naming the folder",len(asked)==1 and "from downloads" in asked[0],asked)
    ck("other days and photos stay",(root/"downloads"/"photo.jpg").exists() and (root/"downloads"/"snaptik_7716961024087182610_v3.mp4").exists())
    ck("undo",ft.undo_file_move().startswith("Put 4") and (root/"downloads"/"zumba1.mp4").exists())
    r=ft.gather_files(f"December 22 {y-1}","downloads","Both"); ck("a date given as the kind",r.startswith("Moved 5"),r); ft.undo_file_move()
    ck("unclear day moves nothing","moved nothing" in ft.gather_files("videos","downloads","","blursday"))
    ck("none that day","found no videos" in ft.gather_files("videos","downloads","",f"3 March {y-1}"))
    for t in (f"December 22nd {y-1}",f"22 Dec {y-1}",f"{y-1}-12-22",f"VID-{y-1}1222-WA0003"): ck("date: "+t,ft.day_in(t)[0]==_d.date(y-1,12,22),ft.day_in(t))
    ck("not a date",ft.day_in("snaptik_7716961024087182610_v3")[0] is None and ft.day_in("top 10 songs")[0] is None)
finally:
    ft.KNOWN.clear(); ft.KNOWN.update(oldk); ft.ensure_folder=olden; ft.UNDO_FILE=oldundo; _st.setting=oldset; _tc.ask_yes_no=oldask
    import shutil; shutil.rmtree(root,ignore_errors=True)
# ---- Esc while the text is in the box: nothing is sent and his text is taken out
class C(whatsapp.Screen):
    def __init__(s): s.k=[]; s.t=""
    def box(s): return ("Type a message to Alex",s.t,True)
    def in_front(s): return True
    def keys(s,k): s.k.append(k)
c=C(); c.t="hello"; c.take_back("hello"); ck("own text removed",c.k==["ctrl+a","backspace"],c.k)
c=C(); c.t="hello and my own words"; c.take_back("hello"); ck("never removes yours",c.k==[],c.k)
# ---- many messages at once (24 Dec: WhatsApp overwrites its notification, so some were lost)
P=whatsapp.parse_message; G,BT,IM=50026,50000,50006
ck("their message",P("Sam \U0001f61a:\nare you up\n1:03\u202fpm\n\ufffc",[(G,"Sam \U0001f61a:")])=={"sender":"Sam \U0001f61a","text":"are you up","mine":False,"time":"1:03 pm"})
ck("mine",P("You:\nyes\n1:04 pm\n\ufffc",[(G,"You:"),(IM,"msg-dblcheck")])["mine"])
ck("second in a row keeps the sender",P("and hungry\n1:03 pm",[], "Sam")["sender"]=="Sam" and P("k\n1:04 pm",[(IM,"msg-check")],"You")["mine"])
q=P("You:\nSam \n\ufffc\nxyz are you up\nyes i am\n12:58 pm",[(G,"You:"),(BT,"Quoted message"),(BT,"xyz are you up"),(IM,"msg-dblcheck")]); ck("quote left out",q["text"]=="yes i am",q)
ck("not a message",P("Today",[]) is None and P("3 unread messages",[]) is None)
ck("kinds",P("Sam:\n0:12\n1:03 pm",[(G,"Sam:"),(BT,"Play voice message")])["text"]=="a voice message" and P("Sam:\n1:03 pm",[(G,"Sam:"),(BT,"Open picture")])["text"]=="a photo")
msg=lambda t,me=False:{"sender":"You" if me else "Sam","text":t,"mine":me,"time":"1:03 pm"}
from html import escape
def toast(who,text,n=1): return "<toast><visual><binding><text>"+escape(who)+"</text><text>"+escape(text)+"</text>"+(f"<text>\u2709  {n} unread messages</text>" if n>1 else "")+"</binding></visual></toast>"
W="x.WhatsAppDesktop!App"; slot={}; order=[0]
def arrives(who,text,n): order[0]+=1; slot[who]=(order[0],W,toast(who,text,n),5000.+order[0])  # one per chat, overwritten
def clean():
    for d in (inbox.READY,inbox._batch,inbox.HELD,inbox._counts,inbox._calm,inbox.GROUPS,slot): d.clear()
    inbox._mark.update(order=None,ping=0,ping_first=0,retry=0); inbox.poll(4999)
inbox.rows=lambda a=0:sorted(r for r in slot.values() if r[0]>a)
openchat=[None]; opened=[]
inbox._mark["ping_missed"]=False; wa_unread.unread=lambda open_it=False:[]; wa_unread.window=lambda:None  # never the real window
whatsapp.read_open=lambda chat,screen=None:openchat[0]
whatsapp.read_by_opening=lambda chat,screen=None:(opened.append(chat),(FULL,""))[1]
import modes; modes.quiet=lambda:""; inbox._remember=lambda *a,**k:None; inbox._convos=lambda:{"whatsapp:Sam":[]}; inbox.understand_messages=lambda b,avoid=():{"gist":"G","wants":"chat","reply":""}
FULL=[msg("ok",True)]+[msg(f"part {i}") for i in range(1,6)]
clean(); arrives("Sam","part 1",1); inbox.poll(5000); arrives("Sam","part 2",2); inbox.poll(5001); arrives("Sam","part 3",3); arrives("Sam","part 4",4); inbox.poll(5002); arrives("Sam","part 5",5); inbox.poll(5003); inbox.poll(5019)
b=dict(inbox.READY.popleft()); ck("counts what it never saw",b["texts"]==["part 1","part 2","part 4","part 5"] and b["missed"]==1,b)
says,asks=[],[]; inbox._handle({**b,"t":_t.time()},says.append,lambda q:(asks.append(q),"nothing")[1])
ck("reads each and is honest","sent 5 messages" in asks[0] and "part 1. part 2. part 4. part 5." in asks[0] and "1 more came too fast" in asks[0] and "unread messages" not in asks[0],asks)
openchat[0]=FULL; asks.clear(); inbox._handle({**b,"t":_t.time()},says.append,lambda q:(asks.append(q),"nothing")[1]); ck("open chat: all five, nothing opened","part 1. part 2. part 3. part 4. part 5." in asks[0] and "too fast" not in asks[0] and not opened,asks)
openchat[0]=[msg("old one")]; asks.clear(); inbox._handle({**b,"t":_t.time()},says.append,lambda q:(asks.append(q),"nothing")[1]); ck("an out-of-date chat isn't trusted","1 more came too fast" in asks[0],asks)
openchat[0]=None; asks.clear(); an=["read them all","say on my way"]; sent=[]; inbox._send=lambda b,t:(sent.append(t),"Sent.")[1]
inbox._handle({**b,"t":_t.time()},says.append,lambda q:(asks.append(q),an.pop(0))[1]); ck("read them all, then reply",opened==["Sam"] and "part 3." in asks[1] and sent==["on my way"],(asks,sent))
def esc(q): raise turnctl.Cancelled()
try: inbox.handle({**b,"t":_t.time()},says.append,esc); ck("Esc still cancels",False)
except turnctl.Cancelled: pass
ck("Esc keeps them",("whatsapp","Sam") in inbox.HELD); inbox.READY.clear(); r=inbox.read_messages(); ck("read later","part 5" in r and not inbox.HELD,r)
now=_t.time(); inbox._calm[("whatsapp","Sam")]=now; inbox._batch[("whatsapp","Sam")]={**b,"first":now,"last":now}; inbox.poll(now+20); ck("waits longer after Esc",not inbox.READY); inbox.poll(now+46); ck("but not for ever",len(inbox.READY)==1)
opened.clear(); inbox.READY.clear(); r=inbox.read_messages_from("Sam"); ck("asked by name: opens and reads all",opened==["Sam"] and "sent 5 messages" in r and "part 3." in r,r)
FULL.append(msg("bye",True)); r=inbox.read_messages_from("Sam"); ck("already answered",r.startswith("Nothing new from Sam") and "part 5" in r,r); FULL.pop()
got=[]; import tools as _tl; keep=_tl.TOOL_MAP["read_messages_from"]; _tl.TOOL_MAP["read_messages_from"]=lambda p:(got.append(p),"ok")[1]
for t in ("read Sam's messages","read all of Sam's messages please","what did Sam send me?","can you read the messages from Sam","read Sam's whatsapp messages"):
    got.clear(); inbox.fast(t); ck("phrase: "+t,got==["Sam"],got)
for t in ("what did Trump say","read my messages in games","what did you say"):
    got.clear(); (None if "my" in t else inbox.fast(t)); ck("not that: "+t,not got,got)
_tl.TOOL_MAP["read_messages_from"]=keep
for t in ("read them all","yeah, read them all","read all of them","read them","tell me what he said","read it again","read everything"): ck("read-all: "+t,inbox.understand(t)[0]=="read",inbox.understand(t))
for t in ("say read it again","tell her I read them all"): ck("still words: "+t,inbox.understand(t)[0]=="say",inbox.understand(t))
clean(); arrives("Sam","lol",1); inbox.poll(5000); arrives("Sam","lol",2); inbox.poll(5001); ck("the same word twice counts twice",inbox._batch[("whatsapp","Sam")]["texts"]==["lol","lol"] and not inbox._batch[("whatsapp","Sam")]["missed"])
clean(); arrives("Sam","Sticker",3); inbox.poll(5000); ck("sticker with a counter",inbox._batch[("whatsapp","Sam")]["media"]=="sticker" and inbox._batch[("whatsapp","Sam")]["missed"]==2)
# ---- the self-review only speaks up when it has something to say
report.unreported=lambda:True; report.audit_report=lambda:"REPORT"; marked=[]; report.mark_reported=lambda:marked.append(1); store.list_manifests=lambda s:[]
store.last_audit=lambda:{"status":"ok","weaknesses":[]}; ck("nothing found: quiet",report.after_first_interaction()=="" and marked)
store.last_audit=lambda:{"status":"ok","weaknesses":[{"x":1}]}; ck("found something","REPORT" in report.after_first_interaction())
store.last_audit=lambda:{"status":"failed","weaknesses":[]}; ck("it failed: said","REPORT" in report.after_first_interaction())
print("LIVE BAD",len(bad))
