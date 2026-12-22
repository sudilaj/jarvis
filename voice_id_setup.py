"""Set up the speaker check (voice_id.py).

  venv\\Scripts\\python.exe voice_id_setup.py status      what is installed / enrolled
  venv\\Scripts\\python.exe voice_id_setup.py download    fetch the ~26 MB WeSpeaker model (SHA-256 checked)
  venv\\Scripts\\python.exe voice_id_setup.py enroll      learn your voice from the voice-training clips
  venv\\Scripts\\python.exe voice_id_setup.py test        score every training clip against your voiceprint
  venv\\Scripts\\python.exe voice_id_setup.py forget      delete your voiceprint (the gate turns off)
"""
import sys

import numpy as np
from scipy.io import wavfile

import voice_id
import voice_training


def _clips() -> list:
    out = []
    for p in sorted(voice_training.CLIPS_DIR.glob("*.wav")):
        sr, data = wavfile.read(p)
        if sr == voice_id.SR:
            out.append((p.name, voice_id.to_float(data)))
    return out


def main(argv: list) -> int:
    cmd = argv[1] if len(argv) > 1 else "status"
    if cmd == "status":
        print(f"model installed: {voice_id.model_ready()}   enrolled: {voice_id.enrolled()}   "
              f"gate active: {voice_id.active()}   training clips: {len(_clips())}")
    elif cmd == "download":
        print(voice_id.download_model())
    elif cmd == "enroll":
        if not voice_id.model_ready():
            print("The model isn't installed yet: run 'download' first.")
            return 1
        clips = [a for _, a in _clips() if len(a) >= voice_id.MIN_SECONDS * voice_id.SR]
        # The training clips include other phrases said in your own voice: all of them are you.
        n = voice_id.enroll(clips)
        print(f"Enrolled from {n} clips.")
    elif cmd == "test":
        if not voice_id.active():
            print("Needs the model and an enrolment first.")
            return 1
        scores = [(name, voice_id.score(a)) for name, a in _clips()]
        vals = [s for _, s in scores if s is not None]
        print(f"{len(vals)} clips judged; min {min(vals):.2f}, mean {np.mean(vals):.2f}, max {max(vals):.2f}; "
              f"below {voice_id.config.VOICE_ID_THRESHOLD}: {sum(v < voice_id.config.VOICE_ID_THRESHOLD for v in vals)}")
    elif cmd == "forget":
        voice_id.forget()
        print("Voiceprint deleted.")
    else:
        print(__doc__)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
