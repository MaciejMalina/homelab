"""Pomiar faster-whisper: python whisper_pomiar.py <device> <compute> <plik.wav> <model>..."""
import ctypes, glob, os, re, site, subprocess, sys, time

# biblioteki CUDA z pakietów pip (Windows: ścieżka DLL, Linux: wczytanie z góry)
import nvidia
for base in list(nvidia.__path__):
    for d in glob.glob(os.path.join(base, "*", "bin")):
        os.add_dll_directory(d)
        os.environ["PATH"] = d + os.pathsep + os.environ["PATH"]
    for lib in sorted(glob.glob(os.path.join(base, "*", "lib", "lib*.so*"))) * 2:
        try:
            ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
        except OSError:
            pass

from faster_whisper import WhisperModel

device, compute, audio, *models = sys.argv[1:]


def vram():
    if device != "cuda":
        return 0
    out = subprocess.check_output(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"])
    return int(out.split()[0])


for name in models:
    try:
        before = vram()
        t = time.time()
        model = WhisperModel(name, device=device, compute_type=compute, cpu_threads=4)
        load = time.time() - t
        runs, text = [], ""
        for _ in range(2):
            t = time.time()
            segments, info = model.transcribe(audio, language="pl", beam_size=5)
            text = " ".join(s.text.strip() for s in segments)
            runs.append(time.time() - t)
        print(f"WYNIK {device} {compute} {name}: audio={info.duration:.0f}s ladowanie={load:.1f}s "
              f"transkrypcja={min(runs):.1f}s x{info.duration / min(runs):.1f} vram=+{vram() - before}MiB", flush=True)
        print("TEKST", text[:300], flush=True)
        del model
    except Exception as e:
        print(f"BLAD {device} {compute} {name}: {e}", flush=True)
