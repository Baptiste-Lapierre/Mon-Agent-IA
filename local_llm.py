"""Moteur IA local (Ollama) : gratuit, sans limite de requêtes, sans clé API, fonctionne hors ligne.

Il imite juste assez le client Gemini (client.chats.create(...).send_message(...).text) pour que les agents
n'aient rien à changer : les outils Python (fonctions) sont proposés au modèle, qui les appelle en boucle.
"""
import inspect, json, os, re, subprocess, sys, time, typing, urllib.error, urllib.request

URL = "http://127.0.0.1:11434"
# du plus recommandé au moins : modèles qui savent appeler des outils et parler français
PREFERES = ["qwen2.5:7b", "qwen2.5:3b", "llama3.1:8b", "qwen3:8b", "qwen3:4b", "llama3.2:3b"]


def _requete(chemin, donnees=None, delai=10):
    req = urllib.request.Request(URL + chemin, method="POST" if donnees is not None else "GET",
                                 data=json.dumps(donnees).encode() if donnees is not None else None,
                                 headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=delai)


def ollama_ok():
    try:
        with _requete("/api/tags", delai=2):
            return True
    except Exception:
        return False


def installes():
    try:
        with _requete("/api/tags", delai=4) as r:
            return [m["name"] for m in json.load(r).get("models", [])]
    except Exception:
        return []


def dossier_modeles():
    """Où ranger les modèles (plusieurs Go) : variable OLLAMA_MODELS, sinon D:\\OllamaModels si le disque D existe."""
    d = os.environ.get("OLLAMA_MODELS", "")
    if not d and sys.platform == "win32" and os.path.isdir("D:\\"):
        d = "D:\\OllamaModels"
    if d:
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            return ""
    return d


def arreter_ollama():
    """Ferme Ollama (application et serveur) pour pouvoir le relancer avec le bon dossier de modèles."""
    if sys.platform != "win32":
        return
    for nom in ("ollama app.exe", "ollama.exe"):
        subprocess.run(["taskkill", "/F", "/IM", nom], creationflags=0x08000000,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    time.sleep(1.5)


def demarrer_ollama(dossier=""):
    """Lance le serveur Ollama (s'il est installé), en lui imposant le dossier des modèles. Renvoie True si lancé."""
    exe = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")
    if not os.path.exists(exe):
        return False
    env = dict(os.environ)
    if dossier:
        env["OLLAMA_MODELS"] = dossier
    try:
        subprocess.Popen([exe, "serve"], env=env, creationflags=0x08000000 if sys.platform == "win32" else 0,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        return False


def place_libre_go(chemin):
    try:
        import psutil
        return psutil.disk_usage(chemin or os.path.expanduser("~")).free / 2**30
    except Exception:
        return 999


def modele_recommande():
    try:
        import psutil
        go = psutil.virtual_memory().total / 2**30
    except Exception:
        go = 8
    return "qwen2.5:7b" if go >= 12 else "qwen2.5:3b"


def choisir_modele(souhaite=""):
    """Modèle déjà installé à utiliser, ou '' s'il faut en télécharger un."""
    dispo = installes()
    base = lambda n: n.split(":")[0] + ":" + n.split(":")[1] if ":" in n else n + ":latest"
    if souhaite and any(base(d) == base(souhaite) for d in dispo):
        return souhaite
    for p in [modele_recommande()] + PREFERES:
        for d in dispo:
            if base(d) == p:
                return d
    return ""


def telecharger(modele, rappel):
    """Télécharge un modèle ; rappel(texte, pourcentage 0-100 ou -1)."""
    with _requete("/api/pull", {"model": modele, "stream": True}, delai=600) as r:
        for ligne in r:
            if not ligne.strip():
                continue
            d = json.loads(ligne)
            if "error" in d:
                raise RuntimeError(d["error"])
            tot, fait = d.get("total"), d.get("completed")
            rappel(d.get("status", ""), int(100 * fait / tot) if tot and fait is not None else -1)


# ---------------------------------------------------------------- outils Python -> schéma d'outil
_TYPES = {str: "string", int: "integer", float: "number", bool: "boolean"}


def _type_json(t):
    if t in _TYPES:
        return {"type": _TYPES[t]}
    if typing.get_origin(t) is list:
        args = typing.get_args(t)
        return {"type": "array", "items": _type_json(args[0]) if args else {"type": "string"}}
    return {"type": "string"}


def schema(fn):
    sig = inspect.signature(fn)
    props, requis = {}, []
    for nom, p in sig.parameters.items():
        props[nom] = _type_json(p.annotation if p.annotation is not inspect._empty else str)
        if p.default is inspect._empty:
            requis.append(nom)
    return {"type": "function", "function": {
        "name": fn.__name__, "description": (inspect.getdoc(fn) or "").strip(),
        "parameters": {"type": "object", "properties": props, "required": requis}}}


def _convertir(fn, args):
    """Les petits modèles se trompent parfois de type : on remet les arguments d'équerre."""
    sig = inspect.signature(fn)
    out = {}
    for k, v in (args or {}).items():
        if k not in sig.parameters:
            continue
        t = sig.parameters[k].annotation
        try:
            if typing.get_origin(t) is list and not isinstance(v, list):
                try:
                    v = json.loads(v)
                except Exception:
                    v = [x.strip(" -•*\"'") for x in str(v).replace("\n", ",").split(",") if x.strip()]
            elif t is int and not isinstance(v, int):
                v = int(float(v))
            elif t is float and not isinstance(v, float):
                v = float(v)
            elif t is str and not isinstance(v, str):
                v = json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else str(v)
        except Exception:
            pass
        out[k] = v
    return out


class _Rep:
    def __init__(self, texte):
        self.text = texte


class LocalChat:
    def __init__(self, modele, config, history=None):
        self.modele = modele
        self.outils = {f.__name__: f for f in (config.tools or [])}
        self.schemas = [schema(f) for f in self.outils.values()]
        self.msgs = list(history or [])
        systeme = config.system_instruction
        if systeme and not (self.msgs and self.msgs[0].get("role") == "system"):
            self.msgs.insert(0, {"role": "system", "content": systeme})

    def get_history(self):
        return list(self.msgs)

    # réglages essayés dans l'ordre si la mémoire manque (le premier qui marche est gardé pour la suite)
    REGLAGES = [{"num_ctx": 4096}, {"num_ctx": 4096, "num_gpu": 0}, {"num_ctx": 2048, "num_gpu": 0}]
    actif = 0

    def _appel(self):
        derniere = None
        while LocalChat.actif < len(self.REGLAGES):
            opts = {"temperature": 0.3, "num_predict": 700, **self.REGLAGES[LocalChat.actif]}
            corps = {"model": self.modele, "messages": self.msgs, "tools": self.schemas, "stream": False,
                     "keep_alive": "30m", "options": opts}
            try:
                with _requete("/api/chat", corps, delai=900) as r:
                    return json.load(r)["message"]
            except urllib.error.HTTPError as e:
                detail = e.read().decode("utf-8", "ignore")
                derniere = f"Ollama {e.code} : {detail[:300]}"
                if e.code == 500 and any(x in detail.lower() for x in ("allocate", "memory", "cuda", "terminated")):
                    LocalChat.actif += 1          # manque de mémoire : on essaie plus léger (puis sans carte graphique)
                    continue
                raise RuntimeError(derniere)
            except urllib.error.URLError as e:
                raise RuntimeError(f"Ollama injoignable ({e.reason}). Lance l'application Ollama.")
        raise RuntimeError((derniere or "Ollama : erreur") +
                           "\nPas assez de mémoire : ferme les jeux et gros programmes, ou utilise un modèle plus petit "
                           "(écris qwen2.5:3b dans ~/.mon_agent/moteur.json, champ modele, après l'avoir téléchargé).")

    def _options(self, question):
        """Les petits modèles oublient d'appeler poser_question : on leur demande les réponses rapides à part."""
        msgs = [{"role": "system", "content": "Tu proposes des réponses rapides cliquables à une question posée à un utilisateur. "
                 "Réponds uniquement en JSON : {\"choix\": [\"...\", \"...\"]} avec 2 à 4 réponses très courtes (1 à 5 mots) "
                 "à la première personne. Si la question demande un texte libre (un nom, une entreprise, un intitulé, "
                 "une date, une adresse, un numéro), réponds {\"choix\": []}."},
                {"role": "user", "content": question[-600:]}]
        try:
            opts = {"temperature": 0.2, "num_predict": 100, **self.REGLAGES[min(LocalChat.actif, len(self.REGLAGES) - 1)]}
            with _requete("/api/chat", {"model": self.modele, "messages": msgs, "stream": False, "format": "json",
                                        "keep_alive": "30m", "options": opts}, delai=300) as r:
                brut = json.load(r)["message"]["content"]
            choix = json.loads(brut).get("choix", [])
            return [str(c).strip()[:60] for c in choix if str(c).strip()][:4]
        except Exception:
            return []

    def send_message(self, texte):
        self.msgs.append({"role": "user", "content": texte})
        questions, rappels, faits = 0, 0, set()
        for _ in range(12):
            m = self._appel()
            self.msgs.append({k: m[k] for k in ("role", "content", "tool_calls") if k in m})
            appels = m.get("tool_calls") or []
            if not appels:
                rep = (m.get("content") or "").strip()
                # garde-fou : un petit modèle écrit parfois « mail envoyé » sans avoir appelé l'outil d'envoi
                if ("envoyer_mail" in self.outils and "envoyer_mail" not in faits and re.search(r"envoy", rep, re.I)
                        and not rep.rstrip().endswith("?")):
                    if rappels < 1:
                        rappels += 1
                        self.msgs.append({"role": "user", "content": (
                            "[Système] Aucun mail n'est parti : tu n'as pas appelé l'outil envoyer_mail. Si Baptiste a "
                            "validé le mail, appelle maintenant envoyer_mail avec destinataire, objet et corps COMPLETS "
                            "(l'application lui demandera elle-même de confirmer). Sinon, dis clairement que rien "
                            "n'a été envoyé. N'écris jamais qu'un mail est envoyé sans l'outil.")})
                        continue
                    return _Rep("Je n'ai encore envoyé aucun mail. Pour en écrire un, choisis « ✉️ Rédiger un mail » au menu "
                                "du bureau Mails, ou donne-moi l'adresse, l'objet et le thème.")
                if "poser_question" in self.outils and questions < 3 and "?" in rep[-160:]:
                    choix = self._options(rep)
                    if len(choix) >= 2:
                        questions += 1
                        try:
                            reponse = self.outils["poser_question"](question=rep, choix=choix)
                        except Exception:
                            return _Rep(rep)
                        self.msgs.append({"role": "user", "content": str(reponse)})
                        continue
                return _Rep(rep)
            for a in appels:
                f = a["function"]
                fn = self.outils.get(f["name"])
                if fn is None:
                    res = f"Outil inconnu : {f['name']}"
                else:
                    args = f.get("arguments") or {}
                    if isinstance(args, str):
                        try:
                            args = json.loads(args)
                        except Exception:
                            args = {}
                    try:
                        res = fn(**_convertir(fn, args))
                    except Exception as e:
                        res = f"Erreur : {e}"
                if not str(res).startswith(("Erreur", "Action refusée")):
                    faits.add(f["name"])
                self.msgs.append({"role": "tool", "tool_name": f["name"], "content": str(res)})
        return _Rep("J'ai fait plusieurs actions. Dis-moi si tu veux que je continue ou que je précise quelque chose.")


def generer(modele, systeme, consigne):
    """Une génération de texte simple (sans outils)."""
    msgs = [{"role": "system", "content": systeme}, {"role": "user", "content": consigne}]
    derniere = ""
    while LocalChat.actif < len(LocalChat.REGLAGES):
        opts = {"temperature": 0.5, "num_predict": 700, **LocalChat.REGLAGES[LocalChat.actif]}
        try:
            with _requete("/api/chat", {"model": modele, "messages": msgs, "stream": False, "keep_alive": "30m",
                                        "options": opts}, delai=900) as r:
                return json.load(r)["message"]["content"].strip()
        except urllib.error.HTTPError as e:
            derniere = e.read().decode("utf-8", "ignore")
            if e.code == 500 and any(x in derniere.lower() for x in ("allocate", "memory", "cuda", "terminated")):
                LocalChat.actif += 1
                continue
            raise RuntimeError(f"Ollama {e.code} : {derniere[:300]}")
        except urllib.error.URLError as e:
            raise RuntimeError(f"Ollama injoignable ({e.reason}). Lance l'application Ollama.")
    raise RuntimeError("Ollama : pas assez de mémoire. " + derniere[:200])


class _Chats:
    @staticmethod
    def create(model, config, history=None):
        return LocalChat(model, config, history)


class _Models:
    @staticmethod
    def list():
        return []


class LocalClient:
    local = True
    chats = _Chats
    models = _Models
