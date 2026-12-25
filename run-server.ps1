$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not (Test-Path .venv\Scripts\python.exe)) {
  uv venv .venv --python 3.13
  uv pip install -r requirements.txt
}
& .venv\Scripts\python.exe -m uvicorn server.main:app --reload --port 8000
