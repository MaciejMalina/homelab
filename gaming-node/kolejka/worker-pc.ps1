# Uruchamia workera kolejki na PC (zadanie harmonogramu przy logowaniu, bez uprawnień administratora).
# Obok tego pliku: worker.py, uv.exe i worker.env (NAZWA=wartość: KOLEJKA_URL, KOLEJKA_TOKEN, AGENT_TOKEN).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Get-Content worker.env | Where-Object { $_ -match "^\s*[A-Z_]+=" } | ForEach-Object {
    $n, $w = $_ -split "=", 2
    [Environment]::SetEnvironmentVariable($n.Trim(), $w.Trim())
}
$env:UV_CACHE_DIR = "$PSScriptRoot\cache"
$env:UV_PYTHON_INSTALL_DIR = "$PSScriptRoot\python"
$env:PYTHONUTF8 = "1"
$ErrorActionPreference = "Continue"
.\uv.exe run --no-project --python 3.12 --with faster-whisper --with "av<17" --with nvidia-cublas-cu12 --with "nvidia-cudnn-cu12==9.*" worker.py --rola pc *>> worker.log
