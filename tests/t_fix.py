import sys; sys.path.insert(0,'.')
import turnctl, config, audio, time, tempfile, pathlib, types, threading
bad=0
def ck(name,got,want):
    global bad
    if got!=want: bad+=1; print('FAIL',name,'got',repr(got),'want',repr(want))
for t,w in [("yes",True),("Yeah, send it.",True),("Okay, don't send it",False),("Yes. No, wait",None),("no",False),("No, thank you",False),("sure",True),("Sure is yes, no?",True),("don't ask me, do it",True),
  ("Yes, but you don't need my permission",True),("okay cancel that",False),("hmm maybe",None),("yes please, and also send it to Friend3",True),("ok no",False),("yeah nah",False),("yes no",None),("okay, no thanks",False),("ok",True),("yeah",True),("go ahead",True),("Yes, never mind",False),("wait",False),("",None)]: ck('yesno '+t,turnctl.parse_yes_no(t),w)
import memory; T=pathlib.Path(tempfile.mkdtemp()); config.NOTES_DIR=T; memory.create_note("Ideas","one"); memory.create_note("Ideas","two"); ck('notes',sorted(p.name for p in T.iterdir()),["Ideas (2).md","Ideas.md"]); ck('note kept',"one" in (T/"Ideas.md").read_text(),True)
import agent
asked=[]; turnctl.ask_yes_no=lambda q,tries=2:(asked.append(q),False)[1]
def el(raw,type="Button",**k): return {"raw":raw,"type":type,"name":raw,**k}
turnctl.can_ask=lambda:True
R=agent._Run("mute the server",0)
def may(task,raw,type="Button"):
    R.task=task; asked.clear(); r=R._may_click(el(raw,type)); return (bool(r),bool(asked))
ck('settings click',may("open settings","Settings"),(False,False)); ck('delete',may("clean up the list","Delete"),(True,True)); ck('buy',may("buy the hat","Buy now")[0],True); ck('delete asked for',may("delete the draft","Delete")[0],False); ck('edit box',may("x","Delete me","Edit"),(False,False))
ck('person',[agent.expected_person(x) for x in ("send a message to Friend3 on WhatsApp saying hi","text her saying hi","open settings")],["Friend3","",""])
agent._chat_name=lambda e:e["raw"]
ck('wrong chat',[bool(agent.wrong_chat(el(n,"Edit"),"send a message to Friend3 on Discord saying hi")) for n in ("Message @friend3","Message @someone","Type a message","Message #general")],[False,True,False,True])
for t,w in [("send a message to",True),("play",True),("open the",True),("can you",True),("open Discord",False),("yes",False),("what is that for",False)]: ck('unfinished '+t,audio.unfinished(t),w)
for a,w in [(("Thank you.",.9,.6),True),(("open Discord",.8,.1),False),(("Thanks for watching",.9,0),True),(("hahaha",.9,0),True),(("asdf qwer",.2,.1),True),(("okay",.9,.05),False)]: ck('noise '+a[0],bool(audio.noise_reason(*a)),w)
ck('answer kinder',bool(audio.noise_reason("okay",.3,.3,True)),False)
for t,w in [("take dictation","type"),("let me explain","ask"),("Jarvis take a dictation please","type"),("he told me to let me explain the entire thing to you now okay",""),("open discord","")]: ck('dict '+t,audio.wants_dictation(t),w)
# racing models
import gemini_models as g
config.GEMINI_MODEL="a"; config.GEMINI_FALLBACK_MODEL="b"; g.HEDGE_AFTER=.3
def client(f): return types.SimpleNamespace(models=types.SimpleNamespace(generate_content=lambda model,contents,config:f(model)))
def slow(m): time.sleep(1.2 if m=="a" else .1); return m
t=time.time(); ck('race',g.generate(client(slow),[]),"b"); ck('race fast',time.time()-t<.8,True)
def err(m):
    if m=="a": raise RuntimeError("404 NOT_FOUND")
    return m
ck('404',g.generate(client(err),[]),"b"); ck('gone',g.order(),["b"]); g._gone.clear()
def q(m): raise RuntimeError("429 RESOURCE_EXHAUSTED retryDelay: '7s'")
try: g.generate(client(q),[]); ck('429',1,0)
except RuntimeError: pass
import voice_profile; p=voice_profile.whisper_prompt(); print('hints',len(p),'chars'); ck('hint size',len(p)<420,True)
# wrong app guess
import tools
for said,target,w in [("open Notion","notepad",True),("open discord","Discord",False),("open vs code","visual studio code",False),("open this code","discord",False),("open my browser","chrome",False),("launch spot if I","spotify",False),("play some music","spotify",False),("open steam","https://store.steampowered.com",False),("open figma","https://www.figma.com",False),("open Blender","tlauncher",True)]:
    turnctl.USER_SAID["text"]=said; ck('app '+said,tools._wrong_app("open_app",target),w)
# unattended
turnctl._state["source"]="api"; ck('api send',tools.TOOL_MAP["send_discord_message"]("x","y").startswith("I don't do that"),True); ck('api shutdown',"skipped" in tools.TOOL_MAP["power"]("shutdown"),True); turnctl._state["source"]=""
# announce order
import announce, modes
said=[]; modes.quiet=lambda:"focus mode"; announce.set_speaker(said.append); announce.say("news",phone=False); announce.say("timer done",phone=False,urgent=True); time.sleep(1.2); ck('urgent',said,["timer done"])
# suggestions
import suggest; from datetime import datetime
base=datetime(2026,12,20,18).timestamp(); rows=[]
for d in range(3): rows+= [dict(ts=base+d*86400,heard="Open Discord",outcome="done"),dict(ts=base+d*86400+30,heard="open spotify",outcome="done"),dict(ts=base+d*86400+90,heard="text bob saying hi",outcome="done")]
ck('suggest',suggest.found(rows),[("open discord | open spotify",["open discord","open spotify"])])
print('FIX BAD',bad)
