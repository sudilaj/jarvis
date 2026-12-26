import sys; sys.path.insert(0,'.')
import tempfile,pathlib,time,config,turnctl,subprocess
d=pathlib.Path(tempfile.mkdtemp())
import desktop,choices,journal,recall,memory,headsup,livenotes,screenlog,games,modes,winutils,planner,inbox,numpy as np
from datetime import datetime as D
# phrases, with every action faked
log=[]
for n in ("mouse_grid","show_desktop","close_everything","open_drive","window_control","type_text","press_keys","just_downloaded","lock_pc","power"):
    setattr(desktop,n,(lambda n:lambda *a:(log.append((n,*a)),"ok")[1])(n))
W=[("click 14",("mouse_grid","click",14,0)),("zoom fourteen",("mouse_grid","zoom",14,0)),("drag 14 to 20",("mouse_grid","drag",14,20)),("double click 3",("mouse_grid","double click",3,0)),
("show the grid",("mouse_grid","show")),("show desktop",("show_desktop",)),("close everything",("close_everything",)),("open my C drive",("open_drive","C")),("maximise chrome",("window_control","maximise","chrome")),
("maximize this window",("window_control","maximise","this")),("switch to discord",("window_control","switch","discord")),("bring back spotify",("window_control","restore","spotify")),
("type hello world",("type_text","hello world")),("press ctrl t",("press_keys","ctrl t")),("press enter",("press_keys","enter")),("press page down",("press_keys","page down")),
("open the photos I just downloaded in photoshop",("just_downloaded","photos","photoshop")),("open the file I just downloaded",("just_downloaded","","")),("lock my pc",("lock_pc",)),("shut down my computer",("power","shut down")),("cancel the shutdown",("power","cancel")),
("click the subscribe button",None),("switch to dark mode",None),("press play",None),("open google drive",None),("restore my tabs",None),("close chrome",None),("switch to the next song",None)]
bad=0
for t,w in W:
    log.clear(); r=desktop.fast(t); g=log[0] if log else None
    if g!=w: bad+=1; print("PHRASE",t,g,"want",w)
import importlib; importlib.reload(desktop)
assert desktop.cell(14,(0,0,1200,800),12,8)[:2]==(150,150) and desktop.cell(1,(-1920,0,1920,1080),12,8)[0]<0
turnctl.can_ask=lambda:True; turnctl.ask_yes_no=lambda q,tries=2:False; ran=[]; real=subprocess.run; subprocess.run=lambda *a,**k:ran.append(a)
assert "stays on" in desktop.power("shut down") and not ran; subprocess.run=real
# choices
I=["Budget 2026","Holiday photos","Essay draft"]
for t,w in [("the second one",1),("number 3",2),("last",2),("none of them",-1),("holiday photos",1),("open discord",None),("what time is it",None),("two",1),("the essay one",2)]:
    g=choices.index_of(t,I); 
    if g!=w: bad+=1; print("LIST",t,g,w)
print(choices.offer("Which one?",I,lambda i:"opened "+I[i]),"|",choices.answer("the second one"),"|",repr(choices.answer("the second one")))
# journal
journal.DIR=d/'j'; journal.recent_files=lambda day:["Essay.docx"]
journal.from_tools([("open_app",{"app_name":"Spotify"},"Opening Spotify."),("send_whatsapp_message",{"recipient":"Alex","message":"secret words"},"Sent 'secret words'"),("send_discord_message",{"recipient":"Sam","message":"x"},"Not sent: no")])
s=journal.fast("what did I do today?"); print(s); assert "Alex" in s and "Sam" not in s and "secret" not in s
# memory
memory.MEMORIES_FILE=d/'memories.md'; turnctl.ask_yes_no=lambda q,tries=2:(log.append(q),True)[1]; log.clear()
print(recall.save_memory("My favourite colour is blue"),recall.save_memory("My favourite colour is green"),log); assert len(recall.lines())==1 and "green" in recall.lines()[0]
assert "don't keep" in recall.save_memory("my bank pin is 4821") and "don't keep" in recall.save_memory("password: hunter22"); recall.save_memory("Alex's dog is called Rex"); assert "Rex" in recall.relevant("what's alex's dog called")[0]
print(recall.forget_memory("my favourite colour"),recall.lines(),recall.forget_memory("my car"))
# heads-ups
headsup.RULES_FILE=d/'r.json'; headsup.STATE=d/'h.json'; planner.FILE=d/'p.json'; modes.quiet=lambda:""
e=D(2026,12,24,8,30); planner.FILE.write_text(__import__('json').dumps({"items":[{"id":"1","kind":"event","label":"dentist","at":e.timestamp(),"made":0}],"lists":{}}))
said=[]; winutils.battery=lambda:{"plugged":True,"percent":80}
print(headsup.check(D(2026,12,23,20,0),said.append)); assert said and headsup.check(D(2026,12,23,20,30),said.append)=="" and headsup.check(D(2026,12,23,23,0),said.append)==""
assert headsup.night(D(2026,1,1,23)) and headsup.night(D(2026,1,1,7)) and not headsup.night(D(2026,1,1,12))
# notes cutter
c=livenotes.Cutter(); loud=np.ones(4000,'float32')*.1; q=np.zeros(4000,'float32'); out=[]
for b in [q]*4+[loud]*8+[q]*5+[loud]+[q]*5+[loud]*130: 
    p=c.feed(b); 
    if p is not None: out.append(len(p)/16000)
print("pieces",out); assert out[0]<3.1 and out[1]==28.0
livenotes._write_up=lambda r:{"title":"Bio","summary":"Cells.","points":["a"],"todos":["read ch 3"],"questions":[]}; config.NOTES_DIR=d/'n'; livenotes.DIR=d/'ln'
print(livenotes._finish_record({"id":"x","title":"t","started":time.time(),"lines":[{"t":time.time(),"who":"them","text":"hello"}],"done":False},(0,)),list((d/'n').iterdir())[0].name); assert planner.load()["lists"]["to-do"]==["read ch 3"]
# screen memory
screenlog.DB=d/'s.db'; modes.FILE=d/'m.json'
A=screenlog.allowed; assert A("chrome.exe","News","https://bbc.com",False) and not A("chrome.exe","x",None,False) and not A("chrome.exe","x","https://mybank.lk",False) and not A("chrome.exe","New Incognito Tab","https://a.b",False) and not A("notepad.exe","x",None,True)
config.SCREEN_MEMORY=False; assert screenlog.fast("where did I see the servo guide")=="" ; print(screenlog.fast("turn on screen memory")); screenlog.store("chrome.exe","Servo wiring guide",["SG90 servo torque","Your code is 482913"]); print(screenlog.fast("where did I see torque?")); assert "haven't" in screenlog.find("482913")
print(screenlog.fast("forget the last hour of my screen")); assert "haven't" in screenlog.find("torque"); assert screenlog.fast("forget the last hour")==""
print("games",games.is_game("chrome.exe"), games.is_game("valorant-win64-shipping.exe")); print("BAD",bad)
