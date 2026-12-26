import sys; sys.path.insert(0,'.')
import tempfile,pathlib,config,people,inbox,whatsapp,time,turnctl
whatsapp.read_open=lambda *a,**k:None; whatsapp.read_by_opening=lambda *a,**k:(None,'not in tests')  # never the real app
d=pathlib.Path(tempfile.mkdtemp()); people.FILE=d/'p.json'; inbox.STATE=d/'i.json'; inbox.STYLE=d/'s.json'
inbox.CONVO=d/"c.json"; import discord_store; discord_store.load_discord_contacts=lambda:[{"nickname":"Dhanush","username":"dhanz99"},{"nickname":"Sam","username":"samuel_x"}]
print(people.save_person("Alex",whatsapp="Alex Perera"))
for s,w in [("Alex","Alex"),("danush","Dhanush"),("dhanz99","Dhanush"),("Sam","Sam"),("Zebulon",None),("aleks","Alex")]:
    p,h=people.find(s); print(s,'->',p and p['name'],h); assert (p and p['name'])==w,s
# fake WhatsApp
class Fake:
    def __init__(s,opens="Alex Perera",unsent="",eats=False,sticks=False,focus=99,label=None,found=True,keyboard=True,preview=False): s.label=label; s.found,s.keyboard,s.pre=found,keyboard,preview; s.srch=False; s.left=0; s.opens,s.t,s.eats,s.sticks,s.focus=opens,unsent,eats,sticks,focus; s.isopen=False; s.log=[]; s.last=""
    def open(s): return True
    def in_front(s): s.focus-=1; return s.focus>0
    def clipboard(s): return "old"
    def restore(s,o): s.log.append(("restore",o))
    def wait(s,x): pass
    def paste(s,x):
        s.log.append(("paste",x))
        if s.isopen and not s.eats: s.t+=x
    def keys(s,k):
        s.log.append(k)
        if k=="ctrl+f": s.srch=True
        if k=="enter":
            if not s.isopen: s.isopen=True; s.srch=False
            elif not s.sticks: s.t=""
    def box(s): return (f"Type a message to {s.label or s.opens}",s.t,s.keyboard) if s.isopen and s.opens else None
    def searching(s): return s.srch
    def previewing(s): return s.pre
    def results(s): return ["Alex Perera 12:21 pm hello"] if s.found else []
    def header(s): return s.opens
    def leave(s): assert s.cleared; s.left+=1
    cleared=False
    def clear_search(s): s.cleared=True
for kw,ok in [({"label":"+94 71 000 0000"},True),({"label":"+94 71 000 0000","opens":"Alexa Mum"},False),({"found":False},False),({"keyboard":False},False),({"preview":True},False),({},True),({"opens":"Alexa Mum"},False),({"unsent":"hey i was"},False),({"eats":True},False),({"sticks":True},False),({"opens":""},False),({"focus":4},False)]:
    f=Fake(**kw); r=whatsapp.send("Alex Perera","see you at 8",f); print(kw,r); assert r[0]==ok; assert ("restore","old") in f.log; assert f.left==1; assert "escape" not in f.log or not ok
    if kw.get("opens")=="Alexa Mum" or kw.get("unsent"): assert ("paste","see you at 8") not in f.log
T=lambda t,b:f"<toast><visual><binding template='ToastGeneric'><text>{t}</text><text>{b}</text></binding></visual></toast>"
M=inbox.message_from
assert M("com.squirrel.Discord.Discord",T("dhanz99","yo you on?"))["person"]=="Dhanush"
assert M("com.squirrel.Discord.Discord",T("dhanz99 (#general, Server)","yo")) is None
assert M("x.WhatsAppDesktop!App",T("Alex Perera","dinner Friday at 7?"))["person"]=="Alex"
for t,b in [("Alex Perera","3 new messages"),("Family","Mum: hi"),("Alex Perera","Missed voice call"),("Alex Perera","Reacted ❤ to: hi")]: assert M("x.WhatsAppDesktop!App",T(t,b)) is None,(t,b)
assert M("x.WhatsAppDesktop!App",T("Alex Perera","📷 Photo"))["media"]=="photo"
U=[("yes","yes"),("yeah send it","yes"),("no","no"),("no thanks","no"),("don't send it","no"),("no, say I'm busy","say"),("not say hello mate","say"),("tell him I'll be late","say"),("something else","again"),("change it","which"),("hmm","unclear"),("","unclear"),("yes no","unclear"),("I will be there in ten","say"),("make it a bit later","say")]
for a,w in U: g=inbox.understand(a); assert g[0]==w,(a,g,w)
print(inbox.understand("not say hello mate"))
# full conversation
sent=[]; inbox._send=lambda b,t:(sent.append(t),"Sent.")[1]; inbox.understand_messages=lambda b,avoid=():{"gist":"Alex wants to know if you are up.","wants":"question","reply":"" if b["texts"][0].startswith("NEED") else "yeah sure" if not avoid else "cant tonight"}
def conv(*ans):
    a=list(ans); said=[]; sent.clear(); turnctl.DRAFT.clear()
    inbox.handle({"app":"whatsapp","person":"Alex","texts":["you up"],"media":"","t":time.time()},said.append,lambda q:(said.append(q),a.pop(0) if a else "")[1]); return list(sent)
assert conv("yes")[0].startswith("yeah sure"); assert conv("no")==[]; assert conv("try again","yes")[0].startswith("cant"); assert conv("no, say im busy","yes")==["im busy"]; assert conv("no, say im busy","no")==[]; assert conv("","")==[] and turnctl.DRAFT["to"]=="Alex"; assert conv("don't send it")==[]
# batching
inbox._mark["order"]=0; R=[(1,"x.WhatsAppDesktop!App",T("Alex Perera","hi"),1000.),(2,"x.WhatsAppDesktop!App",T("Alex Perera","u there"),1001.)]
inbox.rows=lambda a=0:[r for r in R if r[0]>a]; inbox.poll(1000); assert not inbox.READY; inbox.poll(1010); assert not inbox.READY; inbox.poll(1016); assert inbox.READY[0]["texts"]==["hi","u there"]; print(inbox.read_messages())
# --- 3.2: anyone on WhatsApp, groups counted, one summary, never a wrong chat
W="x.WhatsAppDesktop!App"
g=M(W,T("Mia \U0001F618\U0001F48D","you there?")); assert g["person"]=="Mia" and g["chat"].startswith("Mia ") and not g["stranger"],g
g=M(W,T("+94 77 123 4567","your code is 482913")); assert g["stranger"] and "482913" not in inbox.spoken_batch({**g,"texts":[g["text"]]})
assert M(W,T("\U0001F618","hi"))["person"]=="Someone"
assert M("com.squirrel.Discord.Discord",T("randomguy","hi")) is None
assert M(W,T("Alex Perera","Btw: dinner at 7"))["person"]=="Alex"          # a colon doesn't make a saved person a group
inbox.GROUPS.clear(); assert M(W,T("Uni gang","Sam: lol")) is None and M(W,T("Sam @ Uni gang","lol")) is None; assert "1 in Uni gang" in inbox.read_messages(); assert not inbox.GROUPS
config.INBOX_ANYONE=False; assert M(W,T("Mia","hi")) is None; config.INBOX_ANYONE=True
R[:]=[(10+i,W,T("Mia",f"msg {i}"),2000.+i*10) for i in range(30)]; inbox._mark["order"]=5; inbox.READY.clear(); full=list(R)
for i in range(30): R[:]=full[:i+1]; inbox.poll(2000+i*10)
assert inbox.READY and len(inbox.READY)==1, "someone who never stops writing is still read after two minutes"
inbox.READY.clear(); inbox._batch.clear()
def conv2(b,*ans):
    a=list(ans); said=[]; sent.clear(); r=inbox.handle({"app":"whatsapp","person":"Alex","chat":"Alex","media":"","t":time.time(),**b},said.append,lambda q:(said.append(q),a.pop(0) if a else "")[1]); return said,list(sent),r
s,x,_=conv2({"texts":["hey, "+"so I was thinking about it "*6,"are you up "*6,"need help "*8,"with the thing "*4]},"yes"); assert "4 messages" in s[0] and "wants to know" in s[0] and "need help" not in s[0] and x,s
s,x,_=conv2({"texts":["NEED yes or no, dinner"]},"tell them I'm in"); assert "What should I say?" in s[0] and x==["I'm in"],(s,x)
s,x,_=conv2({"texts":["NEED yes or no, dinner"]},"no"); assert not x
s,x,_=conv2({"texts":["yo"],"stranger":True}); assert len(s)==1 and not x
s,x,_=conv2({"texts":["yo"],"t":time.time()-7200}); assert len(s)==1 and "reply" not in s[0].lower() and not x
import cloud; cloud.ask_json=lambda p,**k:{str(i):f"Person {i} says hi." for i in range(9)}
many=[{"app":"whatsapp","person":f"P{i}","chat":f"P{i}","texts":["x"],"media":"","t":time.time()} for i in range(4)]
s,x,r=conv2({"many":many,"texts":[]}); assert r=="overview" and s[0].startswith("4 people wrote") and not x
inbox.READY.extend(many); import modes; modes.quiet=lambda:""; inbox._mark["retry"]=0; assert len(inbox.take_ready()["many"])==4 and not inbox.READY
assert "Alex" in inbox._recall({"app":"whatsapp","person":"Alex","chat":"Alex"})
tried=[]; whatsapp.send=lambda c,t,screen=None:(tried.append(c),(True,"ok"))[1]
whatsapp.EXACT.update(name="Danush",chat="Danush Uni"); whatsapp.send_whatsapp_message("Danush","hi"); whatsapp.EXACT.update(name="",chat=""); assert tried==["Danush Uni"],tried
R[:]=[]
R.append((3,"Bank.App!x",T("Your code","482913 is your login code"),time.time())); print(inbox.what_did_i_miss()); assert "482913" not in str(inbox.what_did_i_miss())
print("ALL OK")
