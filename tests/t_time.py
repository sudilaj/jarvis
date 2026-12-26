import sys; sys.path.insert(0,'.')
from datetime import datetime as D
import timeparse as tp, planner, toolkit, own_commands as oc, config, pathlib, tempfile, time
now=D(2026,12,23,14,0)  # Wednesday
T=[("in 20 minutes",D(2026,12,23,14,20)),("half past four",D(2026,12,23,16,30)),("tomorrow morning",D(2026,12,24,9)),("Friday at 5",D(2026,12,25,17)),
("next friday at 3pm",D(2027,1,1,15)),("24/12",D(2026,12,24,9)),("at 5",D(2026,12,23,17)),("at 9",D(2026,12,23,21)),("quarter to six",D(2026,12,23,17,45)),
("on 3rd of January at 10 am",D(2027,1,3,10)),("tonight at 8",D(2026,12,23,20)),("in an hour and a half",D(2026,12,23,15,30)),("tomorrow at 7:15",D(2026,12,24,19,15)),("at noon tomorrow",D(2026,12,24,12))]
bad=0
for s,w in T:
    g=tp.when(s,now)[0]
    if g!=w: bad+=1; print("TIME",s,g,"want",w)
g=tp.when("at 6",now,alarm=True)[0]; assert g==D(2026,12,24,6) or g==D(2026,12,23,18),g; print('alarm at 6 ->',g)
assert tp.when("buy milk",now)[0] is None and tp.when("add 2 eggs",now)[0] is None
planner.FILE=pathlib.Path(tempfile.mkdtemp())/'p.json'; oc.FILE=planner.FILE.with_name('o.json')
P=["set a timer for 10 minutes","set a 5 minute pasta timer","start a timer for an hour and a half","how long is left on the timer","remind me to call mum tomorrow at 9","remind me in 20 minutes to check the oven","set an alarm for 7 am","wake me up at 6:30","add milk and eggs to my shopping list","what's on my shopping list","take milk off my shopping list","add finish the report to my to-do list","what's on my to do list","cancel the pasta timer","start the stopwatch","stop the stopwatch","what reminders do I have","what are my reminders","focus for 30 minutes","stop focus mode"]
for s in P: print(f"{s!r:55} -> {planner.fast(s)!r}")
K=["what time is it","what's the date","flip a coin","roll two dice","what's 15% of 240","what is 12 times 8","square root of 144","convert 10 miles to km","how many feet in 2 metres","20 celsius in fahrenheit","how many days until christmas","spell necessary","how much storage do i have left","what's my battery","pick a number between 1 and 10","open spotify","what's the weather like on mars tonight for aliens","play 2 songs"]
for s in K: print(f"{s!r:55} -> {toolkit.fast(s)!r}")
planner.add("reminder","old thing",time.time()-3600); planner.add("alarm","x",time.time()-7200); planner.add("reminder","ancient",time.time()-90000)
e=planner.add("event","dentist",time.time()+1500); d=planner.load(); d["items"][-1]["made"]-=86400; planner.save(d)
print([l for _,l in planner.due()]); assert planner.due()==[]
r=[]; print(oc.run("when I say movie time, open netflix and turn the light blue",r.append)); print(oc.run("Movie time.",lambda s:(r.append(s),"ok")[1]),r); assert r==['open netflix','turn the light blue'],r
assert oc.run("what is the time",r.append) is None
print('BAD',bad)
