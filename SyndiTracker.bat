@echo off
rem SyndiTracker — duplo clique para abrir. Cria o ambiente na primeira vez (alguns
rem minutos, só acontece uma vez), depois sobe a UI web e abre o navegador sozinho.
chcp 65001 >nul
setlocal
cd /d "%~dp0"

where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python nao foi encontrado neste computador.
  echo Instale em https://www.python.org/downloads/ — na instalacao, marque a opcao
  echo "Add python.exe to PATH". Depois rode este arquivo de novo.
  echo.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\synditracker.exe" goto :recriar_ambiente
".venv\Scripts\python.exe" -m uvicorn --version >nul 2>nul
if errorlevel 1 goto :recriar_ambiente
goto :ambiente_pronto

:recriar_ambiente
echo Preparando o ambiente do SyndiTracker — leva alguns minutos...
if exist ".venv" rmdir /s /q ".venv"
python -m venv .venv
if errorlevel 1 (
  echo Nao consegui criar o ambiente. Confira se o Python instalado e 3.12 ou mais novo.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q --upgrade pip
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -e .
if errorlevel 1 (
  echo A instalacao falhou. Veja a mensagem acima.
  pause
  exit /b 1
)

:ambiente_pronto

if not exist ".env" (
  if exist ".env.example" copy /y ".env.example" ".env" >nul
)

".venv\Scripts\synditracker.exe" start
pause
