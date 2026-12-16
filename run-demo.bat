@echo off
cd /d %~dp0
if exist .venv\Scripts\python.exe (
  .venv\Scripts\python.exe -m miral_agent run "هدف تجريبي" --mock
) else (
  py -m miral_agent run "هدف تجريبي" --mock
)
pause
