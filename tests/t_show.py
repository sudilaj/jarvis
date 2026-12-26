"""3.8: pointing, walkthroughs, red pen, focus guard, to-do dates, morning, setups, projects, leaving off, dropped files, honest answers.
Nothing real: no drawing, clicks, tabs, windows, network or AI."""
import sys; sys.path.insert(0,'.')
import time,types,pathlib,tempfile,json,base64
from datetime import datetime,timedelta,date
import config; config.MEMORIES_DIR=pathlib.Path(tempfile.mkdtemp())
import turnctl
bad=[]
def ck(name,ok,info=""):
    if not ok: bad.append(name); print("BAD",name,info)
import tools,brain,pointer,red_pen,focus_guard,planner,morning,projects,own_commands,journal,about_me,dropped,cloud,winutils,agent,learning,modes,guard,selection
import timeparse as tp
drawn=[]; pointer._send=lambda d:(drawn.append(d),True)[1]; pointer._blocked=lambda:""; pointer._stale=lambda *a:None
selection.explorer_files=lambda:[]
real=dict(tools.TOOL_MAP); D=pathlib.Path(tempfile.mkdtemp())
# ---- phrases reach the right tool
calls=[]
for n in list(tools.TOOL_MAP): tools.TOOL_MAP[n]=(lambda n:lambda *a,**k:(calls.append((n,a,k)),"Done.")[1])(n)
planner.manage_list.__wrapped__ if hasattr(planner.manage_list,"__wrapped__") else None
dropped.current=lambda:None
def went(t):
    calls.clear(); turnctl.USER_SAID["text"]=t; r=brain._new_fast(t); return calls[0] if calls else (r and ("text",(r,),{}))
def route(t,n,a=None):
    g=went(t); ck("route: "+t,(not g) if n is None else bool(g) and g[0]==n and (a is None or tuple(g[1])==a),g)
for t,n,a in [("where is the export button","show_where",("the export button",)),("Jarvis, where's the settings icon?","show_where",("the settings icon",)),("where do I find subtitles on this page","show_where",("subtitles",)),
  ("circle the search box","show_where",None),("point at the share button please","show_where",None),
  ("where is the Eiffel Tower",None,None),("where is my resume file",None,None),("where are you",None,None),("where were we",None,None),
  ("where did I leave off","left_off",()),("what was I working on","left_off",()),("pick up where we left off","left_off",()),
  ("walk me through exporting this as a PDF here","walk_me_through",None),("how do I add a chart in this app","walk_me_through",("add a chart",)),("show me how to change the font in here","walk_me_through",("change the font",)),
  ("walk me through how to export a video","walk_me_through",None),("walk me through the French Revolution",None,None),("show me how to make pasta",None,None),("how do I make pasta",None,None),
  ("what's this I'm pointing at","explain_here",None),("explain the thing under my mouse","explain_here",None),("What is this I'm pointing at? why is it red","explain_here",None),
  ("check my work","check_my_work",("",False)),("check my algebra homework","check_my_work",("my algebra homework",False)),("check my work but don't tell me the answers","check_my_work",("",True)),("mark my answers please","check_my_work",None),
  ("check my email",None,None),("check my messages","read_messages",None) if False else ("check my balance",None,None),
  ("keep me off Reels for 20 minutes","keep_me_off",("Reels","for 20 minutes")),("block TikTok until I close Word","keep_me_off",("TikTok","until I close Word")),("don't let me on instagram for an hour","keep_me_off",("instagram","for an hour")),
  ("keep me off social media","keep_me_off",None),("block Sam on discord",None,None),("no more emails",None,None),("let me back",None,None),("unblock tiktok","let_me_back",()),
  ("remember that as my study setup","remember_setup",("study setup",)),("save this as movie mode","remember_setup",("movie mode",)),("remember that my mum likes tea",None,None),
  ("keep this as a project called Groceries","keep_project",("Groceries",)),("keep this as Groceries","keep_project",("Groceries",)),("save this as a note",None,None),("what were we working on","list_projects",()),
  ("continue the video",None,None),("continue Groceries",None,None),
  ("my morning routine is open Discord, play some music, then brief me","set_morning_routine",("open Discord, play some music, then brief me",)),("when I sit down in the morning, open Chrome","set_morning_routine",None),
  ("turn off my morning routine","morning_routine",("off",)),("what's my morning routine","morning_routine",("read",)),
  ("what can you do","what_can_you_do",("",)),("what can you do with files","what_can_you_do",("files",)),("is scam protection on","is_it_on",None),("are you reading my messages",None,None),("how do I turn off the sounds","is_it_on",("sounds",)),
  ("is the light on",None,None),("is the shop on the corner on",None,None),("what are your shortcuts","shortcuts",()),
  ("what's due this week","whats_due",("this week",)),("what's overdue","whats_due",("overdue",)),("add finish the report to my to-do list by Friday","manage_list",("add","finish the report by Friday","to-do")),
  ("what does the file say about pets",None,None)]: route(t,n,a)
dropped.current=lambda:D
route("what does the file say about pets","ask_dropped_file"); route("play the next song",None) if False else None
dropped.current=lambda:None
tools.TOOL_MAP.clear(); tools.TOOL_MAP.update(real)
# ---- finding a control by name
E=lambda i,t,n,box=(10,10,60,30),pw=False,side=False:{"i":i,"type":t,"name":n,"raw":n,"side":side,"password":pw,"ctrl":types.SimpleNamespace(BoundingRectangle=types.SimpleNamespace(left=box[0],top=box[1],right=box[2],bottom=box[3]))}
els=[E(1,"Text","Export"),E(2,"Button","Export (Ctrl+E)"),E(3,"Button","Import"),E(4,"MenuItem","Save as PDF"),E(5,"Edit","Password",pw=True)]
ck("button beats text",pointer.best_match("the export button",els)["i"]==2); ck("words",pointer.best_match("save as pdf",els)["i"]==4); ck("nothing alike",pointer.best_match("the lasso tool",els) is None); ck("never a password box",pointer.best_match("password",els) is None)
ck("secret refused",pointer.show_where("the password box")==pointer.NO_SECRET); ck("pin tab is fine",not pointer.SECRET.search("Pin to taskbar") and pointer.SECRET.search("enter your PIN"))
ck("top right",pointer.whereabouts([900,10,950,30],[0,0,1000,800])=="at the top right"); ck("middle",pointer.whereabouts([480,380,520,420],[0,0,1000,800])=="in the middle"); ck("left",pointer.whereabouts([10,380,40,420],[0,0,1000,800])=="on the left")
ck("unscale",pointer.unscale([100,200,300,400],[1000,0,2000,500])==[1200,50,1400,150]); ck("bad box",pointer.unscale(["a"],[0,0,9,9]) is None and pointer.unscale([5,5,5,5],[0,0,99,99]) is None)
pointer.window=lambda:77; winutils.window_rect=lambda h:(0,0,1000,800); winutils.window_title=lambda h:"Doc - Word"; agent._exe=lambda h:"word.exe"; agent._observe=lambda h:els; pointer._secret_at=lambda x,y:False
fg={"h":77}; winutils.virtual_screen_rect=lambda:(0,0,1920,1080); winutils.hud_showing=lambda:False; pointer.shot=lambda r:None; winutils.user32=types.SimpleNamespace(GetForegroundWindow=lambda:fg["h"],GetAsyncKeyState=lambda k:0,GetCursorPos=lambda p:1); winutils.own_dashboard=lambda h:False
r=pointer.show_where("the export button"); ck("points",r=="There, at the top left." and drawn[-1]["marks"][0]["box"]==[10,10,60,30],(r,drawn[-1:]))
pointer.look_json=lambda *a:{"found":False}; ck("honest when it isn't there","can't see" in pointer.show_where("the lasso tool"))
turnctl._state["asker"]=lambda q:False; ck("not from the phone","at the PC" in pointer.show_where("the export button") and "PC" in pointer.walk_me_through("x")); turnctl._state["asker"]=None
# ---- walkthrough
els2=[E(i,"Button",f"Tool {i}",(i*50,10,i*50+40,40)) for i in range(1,9)]+[E(9,"Edit","Card number")]; agent._observe=lambda h:els2
steps=[{"finished":False,"say":"Click Tool 1.","element":1,"kind":"click"},{"finished":False,"say":"Type a name.","element":2,"kind":"type"},{"finished":True,"say":"That's it, saved."}]; seen=[]
cloud.ask_json=lambda p,**k:(seen.append(p),steps[min(len(seen),len(steps))-1])[1]
T=pointer.threading; pointer.threading=types.SimpleNamespace(Thread=lambda **k:types.SimpleNamespace(start=lambda:None),RLock=T.RLock)
r=pointer.walk_me_through("save this"); ck("first step",r=="Click Tool 1." and pointer.GUIDE["on"] and drawn[-1]["marks"][0]["box"]==[50,10,90,40],r); ck("secrets not shown to the AI","Card number" not in seen[0])
ck("where again",pointer.fast("where?")=="Click Tool 1."); r=pointer.fast("next"); ck("second step says next","Say next" in r,r); ck("knows what was done","Click Tool 1." in seen[1])
ck("finishes",pointer.fast("done")=="That's it, saved." and not pointer.GUIDE["on"] and drawn[-1]["marks"]==[]); ck("next means nothing without a guide",pointer.fast("next")=="")
steps[:]=[{"finished":False,"say":"Click Tool 1.","element":1,"kind":"click"}]; seen.clear(); pointer.walk_me_through("loop"); [pointer.advance() for _ in range(3)]; ck("stops going round in circles",not pointer.GUIDE["on"])
steps[:]=[{"finished":False,"say":"Enter your password.","element":3,"kind":"type"}]; seen.clear(); r=pointer.walk_me_through("log in"); ck("private step isn't pointed at","private" in r and not (drawn[-1]["marks"]),r); ck("stop",pointer.fast("stop")=="Okay, I've stopped.")
steps[:]=[{"finished":False,"say":"Click it.","element":999,"kind":"click"}]; seen.clear(); pointer.walk_me_through("x"); ck("no ring on something made up",pointer.GUIDE["step"]["box"] is None); pointer.stop_guide()
def boom(*a,**k): raise cloud.Unavailable("no")
cloud.ask_json=boom; ck("AI gone","lost track" in pointer.walk_me_through("x") and not pointer.GUIDE["on"])
pointer.threading=T
# ---- red pen
M=lambda b,w,f,why="Wrong sum",h="Check the carry":{"box":b,"wrote":w,"fix":f,"why":why,"hint":h}
pic={"work":True,"unreadable":False,"marks":[M([100,100,140,200],"seven eights are 54","56"),M([300,100,340,200],"2+2=4","5"),M([350,100,390,200],"Rome is in Italy","Spain"),M([0,0,900,900],"all","x"),M([400,1,430,90],"same","same")]}
pointer.shot=lambda r:None; pointer.look_json=lambda *a:pic; cloud.ask_json=lambda p,**k:{"check":[{"claim":"C1","mistake":True},{"claim":"C2","mistake":False}]}
r=red_pen.check_my_work(); m=drawn[-1]["marks"]; ck("only the real mistake",r.startswith("One thing") and "56" in r and len(m)==1 and m[0]["color"]==red_pen.RED and "56" in m[0]["label"],(r,m))
r=red_pen.check_my_work("",True); ck("hints don't give it away","56" not in r and "56" not in drawn[-1]["marks"][0]["label"],r)
cloud.ask_json=lambda p,**k:[{"claim":"C1","mistake":True}]; ck("a bare list counts too",red_pen.check_my_work().startswith("One thing"))
cloud.ask_json=lambda p,**k:{"check":[{"claim":"C1","mistake":False}]}; r=red_pen.check_my_work(); ck("no mistakes isn't a promise","can't find a mistake" in r and "can be wrong" in r)
cloud.ask_json=boom; ck("no second look, no marks","not marking" in red_pen.check_my_work())
pointer.look_json=lambda *a:{"work":False,"marks":[]}; ck("nothing to check","don't see any work" in red_pen.check_my_work()); pointer.look_json=lambda *a:{}; ck("unreadable answer","couldn't read" in red_pen.check_my_work())
sr=red_pen.sum_right; ck("sums in code",[sr(x) for x in ("7 x 8 = 54","1) 7 x 8 = 56","half of 90 = 40","15 - 6 = 9","1/3 = 0.33","2^3=8","(2+3)*4 = 20","1,200 + 5 = 1,205")]==[False,True,False,True,True,True,True,True],[sr(x) for x in ("7 x 8 = 54","1) 7 x 8 = 56","half of 90 = 40","15 - 6 = 9","1/3 = 0.33","2^3=8","(2+3)*4 = 20","1,200 + 5 = 1,205")])
ck("not a plain sum",[sr(x) for x in ("2x + 3 = 7","x = 4","20% of 50 = 10","in 1945 = end","3 apples = 3","5 km = 5000")]==[None]*6,[sr(x) for x in ("2x + 3 = 7","x = 4","20% of 50 = 10","in 1945 = end","3 apples = 3","5 km = 5000")])
ck("right ones aren't marked, wrong sums always",[m["wrote"] for m in red_pen._tidy([{"wrote":"2+2=4","right":False,"fix":"5","box":[1,1,30,30]},{"wrote":"2+2=5","right":True,"mine":"4","box":[1,1,30,30]},{"wrote":"Paris is in Spain","right":False,"fix":"France","box":[1,1,30,30]},{"wrote":"Rome is in Italy","right":True,"box":[1,1,30,30]}],(0,0,1000,1000))]==["2+2=5","Paris is in Spain"])
K=lambda w,f,y:{"wrote":w,"fix":f,"why":y}; al=[K("Solve 2(x - 4) = 10","2x - 8 = 10","The 2 must multiply both"),K("2x - 4 = 10","2x - 8 = 10","The 4 was not multiplied"),K("x = 7","x = 9","Incorrect solution resulting from previous expansion error.")]
ck("only the line where it goes wrong",[m["wrote"] for m in red_pen.first_ones(al)]==["2x - 4 = 10"],red_pen.first_ones(al)); ck("a lone mistake always stays",len(red_pen.first_ones(al[2:]))==1 and len(red_pen.first_ones(al[:1]))==1)
# ---- focus guard
G=focus_guard
ck("names",G.named("instagram reels")==["Reels"] and G.named("youtube shorts and tiktok")==["TikTok","Shorts"] and G.named("youtube")==["YouTube"] and "Reddit" in G.named("social media") and G.named("my homework")==[],G.named("youtube shorts and tiktok"))
B=G.blocked; ck("address decides",B("https://www.instagram.com/reels/abc","x",["Reels"])=="Reels" and B("https://www.instagram.com/direct/inbox","Instagram",["Reels"])=="" and B("youtube.com/watch?v=1","cats #shorts - YouTube",["Shorts"])=="" and B("youtube.com/shorts/1","x",["Shorts"])=="Shorts")
ck("not a lookalike",B("https://netflix.com","n",["X"])=="" and B("https://x.com/home","Home / X",["X"])=="X" and B("https://dropbox.com","d",["X"])=="")
G.start_background=lambda:None; r=G.keep_me_off("Reels and TikTok","for 20 minutes"); ck("starts","Reels and TikTok" in r and "20 minutes" in r and 1190<G.state()["until"]-time.time()<1201,r)
closed=[]; said=[]; url={"u":"https://www.tiktok.com/@a"}; winutils.process_exe=lambda p:"chrome.exe"; winutils.window_pid=lambda h:1; winutils.window_title=lambda h:"TikTok - Google Chrome"; G.address=lambda h:url["u"]
sn={}; ck("closes the tab",G.tick(G.state(),said.append,lambda:closed.append(1),sn)=="TikTok" and closed==[1] and said and "to go" in said[0],said); G.tick(G.state(),said.append,lambda:closed.append(1),sn); ck("doesn't nag",len(closed)==2 and len(said)==1)
url["u"]="https://docs.google.com/x"; winutils.window_title=lambda h:"tiktok research - Google Docs"; ck("a document about TikTok stays",G.tick(G.state(),said.append,lambda:closed.append(1),{})=="")
winutils.process_exe=lambda p:"word.exe"; url["u"]="https://tiktok.com"; ck("only browsers",G.tick(G.state(),said.append,lambda:closed.append(1),{})=="")
winutils.process_exe=lambda p:"chrome.exe"; ts=iter(["TikTok","Docs"]+["Docs"]*5); winutils.window_title=lambda h:next(ts); ck("you moved on",G.tick(G.state(),said.append,lambda:closed.append(1),{})=="" and len(closed)==2)
import browser_tools; opened=[]; browser_tools.launch_chrome=lambda *u:opened.extend(u); r=G.let_me_back(); ck("back",not G.state() and opened and "tiktok" in opened[0] and "open again" in r,(r,opened)); ck("back twice",G.let_me_back()=="Nothing is blocked.")
G._app_open=lambda n:n.lower()=="word"; ck("until an app closes","until you close Word" in G.keep_me_off("TikTok","until I close Word") and G.state()["app"]=="Word"); G._save({}); ck("app not open","don't see Excel" in G.keep_me_off("TikTok","until I close Excel")); ck("unknown site","Which one" in G.keep_me_off("my bank",""))
winutils.window_title=lambda h:"Doc - Word"
# ---- to-dos with a date
F=datetime.now(); fri=(F+timedelta(days=(4-F.weekday())%7 or 7)).date()
P=planner; r=P.manage_list("add","finish the report by Friday, buy stamps"); ck("date taken off the end","finish the report, due" in r and "buy stamps" in r and P.load()["lists"]["to-do"]==["finish the report","buy stamps"],r)
ck("right day",datetime.fromtimestamp(P.load()["due"]["to-do"]["finish the report"]["at"]).date()==fri); ck("shopping keeps its words","buy friday pizza" in str(P.manage_list("add","buy friday pizza tomorrow","shopping") and P.load()["lists"]["shopping"]))
ck("date in the middle isn't a deadline",P._split_due("buy 3 may flowers")[1] is None and P._split_due("Sunday roast stuff")[1] is None and P._split_due("tomorrow")[1] is None)
ck("read","finish the report, due" in P.manage_list("read") and "buy stamps" in P.manage_list("read")); r=P.fast("move the report to tomorrow"); ck("move",r=="Finish the report is now due tomorrow.",r); ck("move needs it on a list",P.fast("move the car to monday")=="")
ck("due","finish the report" in P.whats_due("tomorrow") and "finish the report" in P.whats_due("this week") and "Nothing" in P.whats_due("overdue"),P.whats_due("tomorrow")); ck("planned day",  "finish the report is due" in P.whats_planned("tomorrow"),P.whats_planned("tomorrow"))
P.move_todo("report","in 2 hours"); t=P.load()["due"]["to-do"]["finish the report"]["at"]; s=P.due(t+5); ck("rings once",len(s)==1 and "due now" in s[0][1] and not P.due(t+9),s)
d=P.load(); d["due"]["to-do"]["finish the report"]={"at":(F-timedelta(days=1)).timestamp(),"clock":False}; P.save(d); ck("overdue","overdue since yesterday" in P.manage_list("read") and "Overdue: finish the report" in P.whats_due("overdue"))
import headsup; c=[l for k,l in headsup.candidates(F.replace(hour=10),dict(headsup.RULES,low_battery=False,low_disk=False)) if k.startswith("due-")]; ck("morning heads-up",c and "Overdue: finish the report" in c[0],c)
P.manage_list("done","report"); ck("date goes with it",not P.load()["due"]["to-do"]); ck("1st of the month",tp.when("pay rent by the 1st",datetime(2026,12,26))[0].date()==date(2027,1,1) and tp.when("x on the 31st",datetime(2027,2,3))[0].date()==date(2027,3,31))
ck("old lists still work",P.todo_lines("to-do",{"lists":{"to-do":["a"]}})==["a"])
# ---- setups
guard.reset()
now=time.time(); T1=lambda u,calls,ago=60,label="ok":{"ts":now-ago,"user":u,"outcome":"done","label":label,"tools":[{"name":n,"args":a,"result":r} for n,a,r in calls]}
rows=[T1("open spotify",[("open_app",{"app_name":"spotify"},"Opening")],3000),T1("open word",[("open_app",{"app_name":"word"},"Opening")]),T1("make the light blue",[("control_govee_light",{"color":"blue"},"ok")]),T1("text Sam hi",[("send_whatsapp_message",{"recipient":"Sam"},"Sent")]),
  T1("open that again",[("open_file",{"filename":"x"},"Opened")]),T1("open foo",[("open_app",{"app_name":"foo"},"Couldn't find foo")]),T1("open word",[("open_app",{"app_name":"word"},"Opening")])]
learning.load=lambda n=0:rows; ck("last steps, no sending",own_commands.recent_steps(now)==["make the light blue","open word"],own_commands.recent_steps(now))
r=own_commands.remember_setup("study setup"); ck("saved",r.startswith("Saved") and own_commands.find("start my study setup")["steps"]==["make the light blue","open word"],r); did=[]; r=own_commands.run("study setup",lambda s:(did.append(s),"Opening")[1]); ck("replay",did==["make the light blue","open word"],did)
rows.clear(); own_commands.open_now=lambda:["open discord"]; own_commands.remember_setup("chat mode"); ck("falls back to what's open",own_commands.find("chat mode")["steps"]==["open discord"])
s,q=own_commands.run_steps(["brief me","open word","say hi"],lambda x:"It's sunny." if x=="brief me" else "Opening Word"); ck("answers are said",s==["It's sunny.","hi"],s); ck("routine words",own_commands._split("open Discord, play some music, then brief me")==["open Discord","play some music","brief me"],own_commands._split("open Discord, play some music, then brief me"))
# ---- morning
MO=morning; eight=datetime(2026,12,27,8,0); S={"steps":["brief me"],"seen":eight.timestamp()-8*3600,"last":"2026-12-26"}
ck("first sit-down",MO.due(S,eight,3)); ck("not twice",not MO.due({**S,"last":"2026-12-27"},eight,3)); ck("not at noon",not MO.due(S,eight.replace(hour=13),3)); ck("nobody there",not MO.due(S,eight,300)); ck("still up from the night",not MO.due({**S,"seen":eight.timestamp()-600},eight,3)); ck("off",not MO.due({**S,"off":True},eight,3) and not MO.due({},eight,3))
MO.set_morning_routine("open Discord; brief me"); ck("not today when just made",MO.load()["last"]==date.today().isoformat())
ran=[]; pr=lambda s:(ran.append(s),"Sunny." if "brief" in s else "Opening")[1]
ck("runs",MO.go(lambda q:"",pr)=="Sunny." and ran==["open Discord","brief me"]); ran.clear(); ck("not today",MO.go(lambda q:"not today",pr)=="Okay, not today." and not ran and MO.load()["last"]==date.today().isoformat())
ck("later","30 minutes" in MO.go(lambda q:"maybe later",pr) and not ran and MO.load()["last"]=="" and MO.load()["again"]>time.time()+1700)
# ---- projects
projects._now_open=lambda:{"title":"Recipes - Chrome","exe":"chrome.exe","url":"bbc.co.uk/food"}; journal.opened_between=lambda a,b:[]
rows[:]=[T1("make a shopping list in Notepad",[("do_on_screen",{"task":"make a shopping list in Notepad"},"I ran out of steps before finishing.")])]
r=projects.keep_project("Groceries"); p=projects.load()[0]; ck("kept",r.startswith("Kept as Groceries") and p["task"]["tool"]=="do_on_screen" and p["asked"],(r,p)); ck("route now",projects.find("groceries project")["name"]=="Groceries" and projects.find("the video") is None)
projects.add_project_note("groceries","password: hunter22 and milk"); ck("no secrets in notes","hunter22" not in projects.FILE.read_text(encoding="utf-8")); opened.clear()
r=projects.continue_project("groceries"); ck("typed: tells, opens the page",opened==["https://bbc.co.uk/food"] and "wasn't finished" in r and "I've opened the page" in r,(r,opened))
q=[]; tools.TOOL_MAP["do_on_screen"]=lambda t:(q.append(t),"Done, the list is in Notepad.")[1]; turnctl._state["stream"]=1; o=turnctl.ask_yes_no; turnctl.ask_yes_no=lambda s,tries=2:True
r=projects.continue_project(""); ck("goes on with it",q==["make a shopping list in Notepad"] and not projects.load()[0]["task"],r); turnctl.ask_yes_no=o; turnctl._state["stream"]=None; tools.TOOL_MAP["do_on_screen"]=real["do_on_screen"]
ck("list","Groceries, earlier today" in projects.list_projects()); ck("unknown","don't have a project called Trip" in projects.continue_project("Trip")); projects.FILE.write_text("{broken",encoding="utf-8")
try: r=projects.keep_project("X")
except ValueError: r="Error"
ck("a broken file is never overwritten",r.startswith("Error") and projects.FILE.read_text(encoding="utf-8")=="{broken")
# ---- where did I leave off
N=time.time(); y=[{"t":N-20*3600,"did":"opened","what":"Word"},{"t":N-19.9*3600,"did":"looked up","what":"owls"},{"t":N-300,"did":"opened","what":"Chrome"}]
journal.entries=lambda d:[e for e in y if datetime.fromtimestamp(e["t"]).date()==d.date()]; s=journal.last_session(N); ck("the time before this one",[e["what"] for e in s]==["Word","owls"],s)
lnk=D/"essay.docx.lnk"; lnk.write_text("x"); journal.opened_between=lambda a,b:[("essay.docx",lnk,b)]; r=journal.left_off(); ck("left off","essay.docx" in r and "looked up owls" in r,r); y[:]=[]; journal.opened_between=lambda a,b:[]; ck("nothing known","nothing noted" in journal.left_off())
ck("programs aren't documents",not journal._DOCS.search("run.py") and not journal._DOCS.search("x.html") and journal._DOCS.search("a.PDF"))
# ---- dropped files
import importlib; importlib.reload(dropped); X=dropped
p,why=X.save("..\\..\\evil.txt",b"Pets are allowed."); ck("stays in its folder",p and p.parent==X.DIR and p.name=="evil.txt",p); ck("refuses programs",X.save("a.exe",b"x")[0] is None and X.save("a.lnk",b"x")[0] is None and X.save("a.txt",b"")[0] is None)
ck("only from there",not X.take(str(D/"essay.docx.lnk"))["ok"] and not X.take(str(X.DIR/".."/"settings.json"))["ok"]); ck("none yet","haven't dropped" in X.ask_dropped_file("x")); ck("taken",X.take(str(p))["ok"])
got=[]; cloud.ask=lambda pr,**k:(got.append(pr),"Yes, pets are allowed.")[1]; r=X.ask_dropped_file("are pets allowed?"); ck("answers from it",r=="Yes, pets are allowed." and "Pets are allowed." in got[0]); X.ask_dropped_file("sure?"); ck("remembers the question before","are pets allowed?" in got[1])
X._last["t"]-=X.TALK+1; ck("forgets after half an hour",X.current() is None)
import page_api,threading; X.take(str(p)); L=threading.Lock(); r=page_api.handle({"do":"ask_file","question":"pets?"},L); ck("from the page",r["ok"] and "allowed" in r["answer"] and not L.locked() and not turnctl.busy(),r)
# ---- about himself
A=about_me; config.SCAM_GUARD=True; ck("on","Scam protection: on." in A.is_it_on("scam protection")); config.SCAM_GUARD=False; ck("reads it live","off." in A.is_it_on("your scam protection")); config.SCAM_GUARD=True
ck("doesn't know","don't have a setting" in A.is_it_on("time travel")); ck("areas","red pen" in A.what_can_you_do("homework") and "messages" in A.what_can_you_do("")); ck("every example tool exists",all(A._there(v[3]) for v in A.CAN.values()),[k for k,v in A.CAN.items() if not A._there(v[3])])
for n,_,c,_ in A.FEATURES:
    try: o=c(); ck("check "+n,isinstance(o[0],bool) and isinstance(o[1],str),o)
    except Exception as e: ck("check "+n,False,repr(e))
# ---- the AI is offered them, and nobody runs them unattended
for t,g in (("where is the crop tool","point"),("check my maths","redpen"),("keep me off tiktok","offsites"),("continue my trip project","projects"),("what's my morning routine","morning"),("can you do that","about")): ck("group "+g,g in tools.groups_for(t))
turnctl._state["source"]="schedule"; ck("not unattended","don't do that without you" in tools.TOOL_MAP["walk_me_through"]("x")); turnctl._state["source"]=""
guard.reset(); guard.after("ask_dropped_file","text"); ck("scam guard knows files",guard.STATE["source"]=="a file"); guard.reset()
import overlay_draw as O
ck("ring closes",len(O.stroke("ring",[0,0,100,40]))==49); l=O.layout([{"box":[10,10,50,30],"label":"x"}],(0,0,1920,1080)); ck("stays on the screen",l[0]==0 and l[1]==0 and l[2]<=1920,l)
ck("false 'sent'",'n in ("send_this", "send_whatsapp_file")' in pathlib.Path("brain.py").read_text(encoding="utf-8"))
print("SHOW BAD",len(bad))
