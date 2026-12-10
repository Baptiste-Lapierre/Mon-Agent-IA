"""Crée un raccourci « Mon agent IA » sur le Bureau (avec la belle icône, sans fenêtre noire de terminal)."""
import os, subprocess, sys

dossier = os.path.dirname(os.path.abspath(__file__))
pythonw = os.path.join(dossier, ".venv", "Scripts", "pythonw.exe")
if not os.path.exists(pythonw):
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
icone = os.path.join(dossier, "icon.ico")

ps = f"""
$bureau = [Environment]::GetFolderPath('Desktop')
$lien = Join-Path $bureau 'Mon agent IA.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lien)
$s.TargetPath = '{pythonw}'
$s.Arguments = 'main.py'
$s.WorkingDirectory = '{dossier}'
$s.IconLocation = '{icone}'
$s.Description = 'Mon agent IA'
$s.Save()
Write-Output $lien
"""
res = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True)
if res.returncode == 0:
    print("Raccourci créé :", res.stdout.strip())
else:
    print("Erreur :", res.stderr.strip())
