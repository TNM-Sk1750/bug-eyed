@echo off
rem Builds packaging\dist\Bug-Eyed\Bug-Eyed.exe from the source code.
cd /d "%~dp0.."
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --windowed --name Bug-Eyed ^
 --icon "%CD%\bugeyed\static\icons\bugeyed.ico" --version-file "%CD%\packaging\version.txt" ^
 --add-data "%CD%\bugeyed\static\icons;bugeyed\static\icons" ^
 --hidden-import win32timezone --exclude-module tkinter --exclude-module setuptools --exclude-module PyQt6.QtNetwork ^
 --distpath packaging\dist --workpath packaging\work --specpath packaging Bug-Eyed.py
