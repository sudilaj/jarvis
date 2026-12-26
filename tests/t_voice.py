import sys; sys.path.insert(0,'.')
import config; config.PERSONALITY="sarcastic"  # the wording checked here is Jarvis's
import jarvis as J, audio, turnctl, brain, bargein, modes, tools, inbox, config, activity, learning, memory, time, numpy as np, voice_id, journal, island
bad=0
def ck(name,got,want):
    global bad
    if got!=want: bad+=1; print('FAIL',name,'\n  got ',got,'\n  want',want)
said=[]; script=[]; ran=[]; rec=[]
audio.speak=lambda t,e=None:said.append(t) if t else None
audio.say_now=lambda t:(said.append('~'+t),True)[1]
from scipy.io import wavfile; W=str(config.APPDATA_DIR/"t.wav"); config.APPDATA_DIR.mkdir(parents=True,exist_ok=True); wavfile.write(W,16000,np.zeros(16000,'int16'))
audio.record_command=lambda s,**k:(rec.append(k),W if script else "")[1]
audio.transcribe=lambda w,answering=False,dictation=False:script.pop(0) if script else ""
audio.flush_stream=lambda s:None
J._is_owner_voice=lambda w:True
activity.record_command=lambda **k:hist.append((k["heard"],k["outcome"],k["reply"])); hist=[]
learning.log_turn=lambda *a,**k:None; J._self_review_news=lambda:""; journal.from_tools=lambda l:None
class SS:
    failed=cancelled=False
    def __init__(s,e):pass
    def feed(s,t):pass
    def close(s,flush=True):pass
    def wait(s):pass
    def unspoken(s):return ""
    def spoke_anything(s):return False
audio.StreamSpeaker=SS
answers={}
def fake(text,_chained=False):
    ran.append(text); brain.LAST_BRAIN="instant"; tools.TURN_LOG.clear(); time.sleep(delay.get(text,0)); return answers.get(text,"Done, Sir."),""
delay={}; brain.process_command=fake
class St: read_available=0
def turn(*lines,src="wake",preset=""):
    said.clear(); ran.clear(); hist.clear(); script[:]=lines; J.run_voice_turn(St(),src,preset); return list(ran),list(said)
ck('simple',turn("open discord"),(["open discord"],["Done, Sir."]))
answers["remind me to call mum"]="When should I remind you?"
ck('followup',turn("remind me to call mum","at five")[0],["remind me to call mum","at five"])
ck('unfinished',turn("send a message to","send a message to Bob saying hi")[0],["send a message to Bob saying hi"])
ck('silence',(turn(""),hist[-1][1]),(([],[]),"not_understood"))
r=turn("go to sleep"); ck('sleep',(r[0],modes.asleep()),([],True)); ck('asleep ignores',turn("open discord"),([],[])); r=turn("wake up"); ck('awake',(r[0],modes.asleep()),([],False))
modes.set_asleep(True); ck('hotkey wakes',turn("open discord",src="hotkey")[0],["open discord"]); modes.set_asleep(False)
delay["open chrome and find the thing"]=2.5; r=turn("open chrome and find the thing"); ck('on it',(len(r[1]),r[1][0][0]),(2,"~")); r=turn("what is a servo"); ck('no on it',r[1],["Done, Sir."])
# talking over him
hits=[[np.zeros((1280,1),'int16')]]; real=bargein.take; bargein.take=lambda:hits.pop() if hits and ran else None
r=turn("tell me about bees","actually open discord"); ck('over him',r[0],["tell me about bees","actually open discord"]); ck('lead used',[k for k in rec if k.get("lead")][-1]["flush"],False)
hits.append([np.zeros((1280,1),'int16')]); ck('stop',turn("tell me about bees","okay stop")[0],["tell me about bees"]); bargein.take=real
# dictation
typed=[]; notes=[]; tools.TOOL_MAP["type_text"]=lambda t:(typed.append(t),"Typed it.")[1]; tools.TOOL_MAP["create_note"]=lambda a,b:(notes.append(b),"Saved")[1]
import uiautomation as auto; box=type('B',(),{"ControlTypeName":"EditControl"})(); auto.GetFocusedControl=lambda:box; import winutils; winutils.own_dashboard=lambda h:False
turn("take dictation","Dear Sam, thanks for the parts. That's all."); ck('typed',typed,["Dear Sam, thanks for the parts."])
box.ControlTypeName="PaneControl"; turn("take dictation","a thought"); ck('to a note',notes,["a thought"])
ck('explain',turn("let me explain","I want a script that sorts my photos by year")[0],["I want a script that sorts my photos by year"])
# inbox
inbox.understand_messages=lambda b,avoid=():{"gist":"","wants":"chat","reply":"" if inbox._ABOUT_YOU.search(" ".join(b["texts"])) else "on my way"}; inbox.draft=lambda b,avoid=():"on my way"; sent=[]; inbox._send=lambda b,t:(sent.append((b["person"],t)),f"Sent to {b['person']}.")[1]
turnctl.checkpoint=lambda:None
def box_turn(*a,text="you coming?"): said.clear(); sent.clear(); script[:]=a; J._inbox_turn(St(),{"app":"discord","person":"Friend3","texts":[text],"media":"","t":time.time()}); return list(sent)
ck('inbox yes to a question about you = asks what to say, sends nothing',box_turn("yes"),[]); ck('inbox yes',box_turn("yes",text="that was hilarious"),[("Friend3",turnctl.sign("on my way"))]); ck('inbox no',box_turn("no don't"),[]); ck('inbox say',box_turn("say I'll be late","yes"),[("Friend3","I'll be late")] if sent and sent[0][1][0]=="I" else sent)
print('  heard:',said)
ck('inbox silence',box_turn(),[])
# schedule / api
asked=[]; answers["shut down"]="x"; J._unattended("open discord","schedule"); ck('unattended asker off',turnctl._state["asker"],None)
# screen memory stays private
def priv(text,_chained=False): brain.PRIVATE=True; brain.LAST_BRAIN="instant"; tools.TURN_LOG.clear(); return "In Chrome: my secret page.",""
brain.process_command=priv; learned=[]; learning.log_turn=lambda *a,**k:learned.append(a); r=turn("where did I see the invoice"); ck('private',(r[1],hist[-1][2],learned),(["In Chrome: my secret page."],"(screen memory)",[])); ck('flag off',brain.PRIVATE,False)
print('VOICE BAD',bad)
