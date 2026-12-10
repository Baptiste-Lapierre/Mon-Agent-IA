"""Diagnostic : trouve quels modèles Gemini répondent vite avec ta clé, et choisit le meilleur.
Lancer :  py diagnostic.py   (dans le dossier Mon_agent, avec (.venv) actif)"""
import time

import keyring
from google import genai
from google.genai import types

import agents

cle = keyring.get_password("mon_agent", "gemini")
if not cle:
    raise SystemExit("Aucune clé API enregistrée : lance d'abord main.py une fois.")
cl = genai.Client(api_key=cle, http_options=types.HttpOptions(timeout=20000))
noms = agents.modeles_alternatifs(cl)
print(f"{len(noms)} modèle(s) Gemini trouvés pour ta clé. Test de chacun (20 s maximum)...\n")
bons = []
for n in noms[:10]:
    t = time.time()
    try:
        cl.models.generate_content(model=n, contents="Réponds uniquement : ok")
    except Exception as e:
        msg = str(e)
        if agents.est_quota(msg):
            agents.marquer_epuise(n, msg)
        print(f"  ✗ {n:38} {time.time() - t:5.1f} s   {agents.explique_erreur(msg)[:110]}")
        continue
    dt = time.time() - t
    bons.append((dt, n))
    print(f"  ✓ {n:38} {dt:5.1f} s")
if not bons:
    raise SystemExit("\nAucun modèle ne répond maintenant (quota ou serveurs surchargés). Réessaie plus tard.")
bons.sort()
meilleur = bons[0][1]
agents.set_model(meilleur)
agents.set_think("")
for code in ("budget0", "MINIMAL"):                      # réglage de réflexion rapide, si le modèle l'accepte
    try:
        cl.models.generate_content(model=meilleur, contents="ok", config=types.GenerateContentConfig(
            thinking_config=agents.think_depuis(code)))
        agents.set_think(code)
        break
    except Exception:
        pass
print(f"\n=> Modèle choisi et enregistré : {meilleur}  (le plus rapide : {bons[0][0]:.1f} s)")
print("Relance maintenant main.py.")
