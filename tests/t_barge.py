import sys; sys.path.insert(0,'.')
import numpy as np, config, bargein as b, voice_id, glob, asyncio, os, time, pathlib
from scipy.io import wavfile
real=pathlib.Path(os.environ['REAL_LA'])/'Jarvis'/'voiceid'; voice_id.MODEL=real/voice_id.MODEL.name; voice_id.OWNER=real/voice_id.OWNER.name; voice_id._owner.cache_clear()
import av, edge_tts
def tts(i,t):
    f=os.path.join(os.environ['TEMP'],f'jarvis_barge_{i}.mp3')
    if not os.path.exists(f): asyncio.run(edge_tts.Communicate(t,config.TTS_VOICE).save(f))
    c=av.open(f); r=av.AudioResampler(format='flt',layout='mono',rate=16000); o=[x.to_ndarray().flatten() for fr in c.decode(audio=0) for x in r.resample(fr)]; return np.concatenate(o).astype('float32')
S=["The first computers filled entire rooms and needed a team of people to keep them running through the night.","It will be warm and mostly cloudy tomorrow, with a fifty percent chance of rain in the afternoon, so take an umbrella with you.","A servo motor turns to an exact angle, holds it there, and reports back whenever something pushes against it.","There are three things on your calendar, and the first one starts at half past nine in the morning.","Solar panels are now one of the cheapest ways to make electricity almost anywhere in the world.","The film came out in nineteen ninety nine and people still argue about what the ending really means."]
V=[tts(i,t) for i,t in enumerate(S)]
clips=[]
for f in sorted(glob.glob('C:/Jarvis/voice_training/clips/*.wav'))[10:]:
    sr,x=wavfile.read(f); x=voice_id.to_float(x); 
    if sr==16000 and len(voice_id.speech_only(x))>1.2*16000: clips.append(x)
print("clips",len(clips), "threshold",config.VOICE_ID_THRESHOLD)
rng=np.random.default_rng(1); from pywebrtc_audio import EchoCanceller
def run(ref,near,gain,delay=700):
    h=np.zeros(1600); h[0]=1; h[1:]=rng.normal(size=1599)*np.exp(-np.arange(1599)/260)*.25; e=np.convolve(ref,h)[:len(ref)]; e=np.concatenate([np.zeros(delay),e])[:len(ref)]*gain/ (np.abs(e).max()+1e-6)
    mic=np.tanh(e*1.05)+near+rng.normal(size=len(ref))*.0008; aec=EchoCanceller(sample_rate=16000); j=b.Judge(); inn=out=0
    for i in range(0,len(ref)-1280,1280):
        c=b.clean_block(aec,mic[i:i+1280],ref[i:i+1280]); 
        if i<b.IGNORE_FIRST*16000: continue
        inn+=np.sum(e[i:i+1280]**2); out+=np.sum(c**2)
        if j.feed(c,float(np.sqrt(np.mean(ref[i:i+1280]**2)))): return i/16000,j.best,10*np.log10(inn/max(out,1e-9))
    return None,j.best,10*np.log10(inn/max(out,1e-9))
t0=time.time(); fs=0; n=0
for g in (.1,.3,.6):
    for v in V:
        r=run(v,np.zeros(len(v)),g); n+=1; fs+=r[0] is not None; last=r
    print(f"echo only, level {g}: removal ~{last[2]:.0f} dB, best score {last[1]:.2f}")
print("false stops",fs,"of",n)
for lev in (.05,.12,.25):
    hit=0; d=[]
    for k in range(18):
        v=V[k%6]; near=np.zeros(len(v)); c=clips[k%len(clips)]; c=voice_id.speech_only(c); c=c/np.abs(c).max()*lev; at=int(2.0*16000); near[at:at+len(c)]=c[:len(near)-at]
        r=run(v,near,.3); 
        if r[0] is not None: hit+=1; d.append(r[0]-2.0)
    print(f"you talking over him at level {lev}: caught {hit}/18, after {np.median(d) if d else 0:.2f}s")
# another person over him: Windows voices stand in
other=tts('o1',"Hey, can you stop for a moment, I want to say something else")if False else None
print("sim seconds",round(time.time()-t0,1))
L=b.Timeline(); L.t0=0; L.add(np.ones(800,'f'),.05); L.add(np.ones(800,'f')*2,.13); L.add(np.ones(800,'f')*3,1.0); print("timeline",L.get(1600,4),L.get(8000,3),L.get(15900,3))
