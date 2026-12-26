"""Watch together with two pretend PCs: different versions, late messages, freezes, sites that refuse jumps. No real player, no internet."""
import sys; sys.path.insert(0,'.')
import watch_together as w, threading, time, json, config
class P:  # a player that loads for a while after a jump
    def __init__(s,pos,load=0.0,jump=True): s.p,s.t,s.on,s.load,s.jump,s.until=pos,time.time(),False,load,jump,0.0
    def now(s):
        t=time.time(); a=max(s.t,min(s.until,t)); s.p+=(t-a) if s.on else 0; s.t=t; return s.p
    def __call__(s,what,at=None):
        s.now()
        if what=="where": return {"pos":round(s.p,2),"playing":s.on,"rate":1.0 if s.on and time.time()>=s.until else 0.0,"stuck":s.on and time.time()<s.until,"at":w.now()}
        if what=="seek":
            if not s.jump: return "no jump"
            s.p=at; s.until=time.time()+s.load; return "ok"
        s.on=what=="play"; return "ok"
net={"delay":.1,"up":True}; me=her=None
def send(topic,secret,who,**m):
    m={"id":str(time.time_ns()),"t":w.now(),"from":who,**m}
    def go():
        time.sleep(net["delay"])
        if net["up"]: w.carry_out(m,lambda **k:send(topic,secret,"partner",**k),her if who=="me" else me)
    threading.Thread(target=go,daemon=True).start(); return m["id"]
title={"t":"Movie on site A"}
w.send=send; w.player=lambda *a:me(*a); w._title=lambda:title["t"]; w._setup=lambda:("x","y","the other PC"); w._clock["t"]=time.time(); w._lead["s"]=.5; w.LEAD=.5; w.SYNC_LEAD=.9; w.REPLY_WAIT=1.0; w.SETTLE=.25
gap=lambda:me.now()-her.now()
def say(a,p=""): r=w.watch_together(a,p); print(f"{a:6} -> {r}  (gap {gap():.2f})"); return r
me,her=P(100),P(3); assert say("play","10:30")=="You're in step." and abs(gap())<.1 and 630<me.p<634
assert say("play")=="You're in step." and abs(gap())<.1   # already playing: must not run ahead while waiting
assert say("pause")=="Paused for both of you." and not me.on and not her.on
me,her=P(112),P(100); assert "12 seconds behind" in say("match") and say("play","10:30")=="You're in step." and abs(gap()-12)<.1   # another intro
assert say("play","0:05")=="You're in step." and her.now()<3 and abs(gap()-12)<.1   # not before their beginning
title["t"]="Another movie"; me,her=P(50),P(50); say("play"); assert abs(gap())<.1; title["t"]="Movie on site A"   # forgotten for another video
me,her=P(100),P(112); assert "12 seconds ahead" in say("match"); say("play","1:00"); assert abs(gap()+12)<.1
title["t"]="Late"; me,her=P(10),P(10); net["delay"]=1.2; w.REPLY_WAIT=4.0; say("play"); w.REPLY_WAIT=1.0; assert abs(gap())<.5 and w._lead["s"]>2; net["delay"]=.1; w._lead["s"]=.5   # the message came late: they catch up
me,her=P(10),P(10); say("play"); her.now(); her.until=time.time()+3; assert "Their video is still loading" in say("check"); time.sleep(3); assert "seconds ahead" in say("check")
low=her.now(); assert say("sync")=="You're in step." and abs(gap())<.1 and abs(me.p-low)<4   # back to the one who fell behind
me,her=P(10),P(10,jump=False); assert "go to 10:30 by hand" in say("play","10:30")
me,her=P(10,jump=False),P(10); assert "Go to 10:30 by hand" in say("play","10:30")
me,her=P(10),P(10); net["up"]=False; assert "didn't hear back from the other PC." in say("play"); assert "didn't hear back" in say("sync"); net["up"]=True
me,her=P(10),P(10); w._last["t"]=0; w.carry_out({"id":"2","do":"pause","t":5,"when":w.now()},lambda **k:0,her); w.carry_out({"id":"1","do":"play","t":4,"when":w.now(),"at":9},lambda **k:0,her); assert not her.on   # an old play after a newer pause is dropped
me,her=P(10),P(10); real,n=w.send,[]
def flaky(*a,**m): n.append(m); return "lost" if m["do"]=="where" and len(n)==1 else real(*a,**m)   # the first message gets lost
w.send=flaky; assert "line up exactly" in say("match") and [m["do"] for m in n[:2]]==["where"]*2; w.send=real
g=[]; keep=w.watch_together; w.watch_together=lambda a,p="":(g.append((a,p)),"ok")[1]
for t,x in (("sync us up","sync"),("Can you sync us please?","sync"),("get us back in sync","sync"),("are we in sync?","check"),("Are we still in step?","check"),("we're at the same scene","match"),("Okay, we're both at the same spot now.","match"),
 ("unpause it at 10:30 for both of us","play"),("pause it for both of us","pause"),("sync my files",""),("we're not at the same scene",""),("sync the lights with us",""),("are we in trouble?","")):
    g.clear(); w.fast(t); assert (g[0][0] if g else "")==x,(t,g)
import tools
for q in ("can we reuse this every time we want to watch something together","will it work if her site is bilibili","does her wifi matter when you sync us"): assert "set up ONCE" in tools.rules_for(q) and w.watch_together.__name__ and any(f.__name__=="watch_together" for f in tools.for_request(q)),q
print("WATCH OK")
