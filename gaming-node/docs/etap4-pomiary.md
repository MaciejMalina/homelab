# Etap 4: pomiary (2026-12-23)

## Whisper (faster-whisper, beam 5, nagranie 133 s po polsku)

Czas transkrypcji bez ładowania modelu (lepszy z 2 przebiegów); w nawiasie ile razy szybciej niż nagranie.

| Model | PC, 1070 Ti (int8) | Serwer, CPU (int8, 4 wątki) | VRAM na PC |
|---|---|---|---|
| small | 4,8 s (×27) | 23,4 s (×5,7) | ok. 0,4 GB |
| medium | 11,2 s (×12) | 64,9 s (×2,0) | ok. 0,8 GB |
| large-v3-turbo | 5,5 s (×24) | 56,9 s (×2,3) | ok. 0,9 GB |

- Ładowanie modelu: 2–3 s.
- `large-v3-turbo` jest szybszy i dokładniejszy niż `medium`; jako jedyny nie przekręcił słowa „serwer”.
- Nagranie to syntezator (Paulina), więc o jakości na prawdziwej mowie mówi mało.

## Mały LLM (4B, Q4_K_M)

| Gdzie | Model | Czytanie promptu | Odpowiedź |
|---|---|---|---|
| PC, 1070 Ti (llama.cpp) | gemma3 4B | 1336 tok/s | 55 tok/s |
| Serwer, GTX 960 (Ollama) | gemma3:4b | 192 tok/s | 13 tok/s |
| Serwer, CPU (Ollama) | gemma3:4b | 44 tok/s | 8 tok/s |
| Serwer, GTX 960 (Ollama) | qwen3.5:4b | 176 tok/s | 13 tok/s |
| Serwer, CPU (Ollama) | qwen3.5:4b | 38 tok/s | 8 tok/s |

Duże modele na PC (z wcześniejszych testów): Qwen3.6-35B 26–29 tok/s, Gemma 4 26B 22–24 tok/s. Na serwerze się ich nie mierzyło.

## Czego nie zmierzono
Whisper na GTX 960: obecne biblioteki (CUDA 12) nie działają na tej karcie, a starsze nie pobrały się w 20 min.

## Jak powtórzyć
`scripts/whisper_pomiar.py <cuda|cpu> <compute> <plik.wav> <model>...` przez
`uv run --python 3.12 --with faster-whisper --with "av<17" --with nvidia-cublas-cu12 --with "nvidia-cudnn-cu12==9.*"`.
`scripts/ollama_pomiar.py` uruchamiany na serwerze.
