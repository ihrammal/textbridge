@echo off
rem Runs the TextBridge Pro command line from the folder this file is installed in.
rem Usage: textbridge info
rem        textbridge recognize "C:\Scans\file.pdf" -o "C:\Output" --formats txt,docx,pdf
"%~dp0textbridge-cli.exe" %*
exit /b %errorlevel%
