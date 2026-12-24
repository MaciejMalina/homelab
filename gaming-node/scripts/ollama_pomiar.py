import json, urllib.request

PROMPT = ("Streść w trzech zdaniach: " + "Serwer w domu działa przez całą dobę i trzyma kopie zapasowe, "
          "a komputer do gier budzi się tylko wtedy, gdy czeka na niego zadanie. " * 20)

for model in ("gemma3:4b", "qwen3.5:4b"):
    for name, extra in (("GTX960", {}), ("CPU", {"num_gpu": 0, "num_thread": 4})):
        body = {"model": model, "prompt": PROMPT, "stream": False, "think": False, "keep_alive": 0,
                "options": {"num_predict": 200, "num_ctx": 4096, "seed": 1, **extra}}
        try:
            req = urllib.request.Request("http://127.0.0.1:11434/api/generate", json.dumps(body).encode())
            r = json.load(urllib.request.urlopen(req, timeout=600))
            print(f"WYNIK {name} {model}: prompt {r['prompt_eval_count'] / r['prompt_eval_duration'] * 1e9:.0f} tok/s, "
                  f"odpowiedz {r['eval_count'] / r['eval_duration'] * 1e9:.1f} tok/s, "
                  f"ladowanie {r['load_duration'] / 1e9:.1f}s", flush=True)
        except Exception as e:
            print(f"BLAD {name} {model}: {e}", flush=True)
