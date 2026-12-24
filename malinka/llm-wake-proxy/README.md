# llm-wake-proxy

Działa na malince. Budzi PC gamingowy przy zapytaniu do LLM i przekazuje je do llama-server.
Gdy na PC trwa gra (pc-agent mówi `gra`), odpowiada od razu 503.

Instalacja: `wake_proxy.py` do `/opt/llm-wake-proxy/`, `llm-wake-proxy.service` do
`/etc/systemd/system/`, konfiguracja w `/etc/llm-wake-proxy.env` (wzór: `llm-wake-proxy.env.example`).
