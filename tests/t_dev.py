import sys; sys.path.insert(0,'.')
import claude_tools as c, local_api as l, watch_together as w, config, turnctl, threading, json, urllib.request, urllib.error, time, tempfile, pathlib, os
bad=0
for cmd,ok in [("git status",1),("git push",0),("pip list",1),("pip install requests",1),("pip install git+https://x",0),("pip install -e .",0),("ipconfig",1),("ipconfig /release",0),("ping 8.8.8.8",1),("ping -t 8.8.8.8",0),
 ("del x",0),("git status && del x",0),("git log | more",0),("powershell ls",0),("git log --output=x",0),("python -c print(1)",0),("python --version",1),("where powershell",0),("C:\\x\\git status",0),("cmd /c dir",0),("git diff --ext-diff",0),("npm install x",0),("",0)]:
    a,why=c.check_command(cmd); 
    if bool(a)!=bool(ok): bad+=1; print("TERM",cmd,a,why)
T=pathlib.Path(tempfile.mkdtemp()); config.PROJECTS_DIR=T/'P'; (T/'P'/'Servo-Arm').mkdir(parents=True); (T/'P'/'minecraft_mod').mkdir()
assert c.find_project("my servo arm project").name=="Servo-Arm" and c.find_project("minecraft mod") and not c.find_project("zebra")
c.open_project=lambda n:"opened"; print(c.make_project("My Site","website"),[x.name for x in (T/'P'/'my-site').iterdir()],c.make_project("My Site"))
opened=[]; os.startfile=opened.append; print(c.fast("ask Claude how servos work & why?"),opened)
# API
l.TOKEN_FILE=T/'tok'; ran=[]; s=l.make_server(lambda t:(ran.append(t),"ran "+t)[1],0); threading.Thread(target=s.serve_forever,daemon=True).start(); U=f"http://127.0.0.1:{s.server_port}"
def call(tok,origin=None,path="/v1/chat/completions"):
    h={"Authorization":"Bearer "+tok,"Content-Type":"application/json",**({"Origin":origin} if origin else {})}
    try: return 200,json.loads(urllib.request.urlopen(urllib.request.Request(U+path,json.dumps({"messages":[{"role":"user","content":"hi"}]}).encode(),h),timeout=5).read())
    except urllib.error.HTTPError as e: return e.code,None
import cloud; cloud.ask=lambda p,**k:"hello"
r=call(l.token()); assert r[1]["choices"][0]["message"]["content"]=="hello" and not ran; assert call("bad")[0]==401 and call(l.token(),"https://evil.com")[0]==403 and call(l.token(),path="/x")[0]==404
config.LOCAL_API_COMMANDS=True; assert call(l.token())[1]["choices"][0]["message"]["content"]=="ran hi"
# watch together
off=iter([(.5,.01),(.51,.02),(.49,.03),(9,.9),(9,.8),(9,.7),(9,.6),(9,.5)]); print("clock",round(w.sync_clock(lambda h:next(off)),3)); assert abs(w._clock["offset"]-.5)<.02
w._clock["offset"]=0; real=w.sync_clock(); print("this PC's clock is off by %.0f ms"%(real*1000))
S="k"*40; m={"id":"1","t":w.now(),"from":"partner","do":"play"}; raw=w.sign(m,S); assert w.verify(raw,S,"me")["do"]=="play" and w.verify(raw,S,"me") is None
assert w.verify(w.sign({**m,"id":"2"},"other"),S,"me") is None and w.verify(w.sign({**m,"id":"3","t":w.now()-60},S),S,"me") is None and w.verify(w.sign({**m,"id":"4","do":"open_app"},S),S,"me") is None and w.verify("junk",S,"me") is None and w.verify(raw.replace("play","where"),S,"me") is None
late=[w.wait_until(w.now()+.3)*1000 for _ in range(4)]; print("late by ms",[round(x,2) for x in late]); assert max(late)<5
hits=[]; rep=[]; w.carry_out({"id":"9","do":"play","when":w.now()+.5,"at":630},lambda **k:rep.append(k),lambda x,a=None:(hits.append((x,a,w.now())),{"pos":631.2,"playing":True,"at":w.now()} if x=="where" else "ok")[1]); print([h[:2] for h in hits],rep[0]["pos"])
assert abs(w.gap({"pos":10,"at":100,"playing":True},{"pos":9,"at":99,"playing":True}))<1e-9 and w.parse_time("10:30")==630 and w.parse_time("1:02:03")==3723 and w.parse_time("ten minutes")==600
g=[]; w.watch_together=lambda a,p="":(g.append((a,p)),"ok")[1]
for t in ("unpause the video at 10:30 for both of us","pause it for both of us","play the video","open discord for both of us"): g.clear(); w.fast(t); print(t,'->',g)
print("BAD",bad)
