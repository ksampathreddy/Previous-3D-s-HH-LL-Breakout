@echo off
REM ============================================================
REM  Start the ZL Breakout dashboard + public ngrok tunnel.
REM  Double-click this file after the PC boots.
REM  PREREQUISITE: QuestDB must already be running on localhost:9000.
REM ============================================================

cd /d "%~dp0"

echo Checking QuestDB on localhost:9000 ...
curl -s -o nul -w "QuestDB HTTP %%{http_code}\n" "http://localhost:9000/exec?query=select%%201"
echo If that did not print 200, start QuestDB first, then re-run this script.
echo.

echo Starting web server (port 8000) ...
start "Dashboard Server (port 8000)" cmd /k "python visualize.py"

REM give the server a moment to bind the port
ping -n 3 127.0.0.1 >nul

echo Starting ngrok tunnel ...
REM --- Random URL (current setup): ---
start "ngrok Tunnel" cmd /k "%~dp0.tools\ngrok.exe http 8000"
REM --- Fixed URL (after you claim a free static domain), replace the line
REM     above with this and put your domain in place of YOURDOMAIN: ---
REM start "ngrok Tunnel" cmd /k "%~dp0.tools\ngrok.exe http --url=https://YOURDOMAIN.ngrok-free.app 8000"

echo.
echo Two windows opened: the dashboard server and ngrok.
echo The PUBLIC URL is shown in the ngrok window (Forwarding https://... -^> http://localhost:8000).
echo Local URL: http://localhost:8000/visualizer.html
echo Close those two windows to take the site offline.
pause
