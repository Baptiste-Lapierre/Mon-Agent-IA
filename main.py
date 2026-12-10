"""Mon agent IA : campus isométrique, un bureau = un agent."""
import functools, html, json, math, os, random, re, sys, threading, time

import keyring
import psutil
from google import genai
from google.genai import types as gtypes
from PySide6.QtCore import QMarginsF, QObject, QSizeF, QPointF, QUrl, QRectF, Qt, QTimer, QVariantAnimation, QEasingCurve, Signal
from PySide6.QtGui import (QDesktopServices, QIcon, QPageLayout, QPageSize, QPdfWriter, QTextDocument, QBrush, QColor, QFont, QFontMetrics, QKeySequence, QLinearGradient,
                           QPainter, QPen, QPixmap, QPolygonF, QRadialGradient, QShortcut)
from PySide6.QtWidgets import (QApplication, QDialog, QFileDialog, QGraphicsOpacityEffect, QProgressBar, QGridLayout, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QMessageBox, QPushButton, QTextBrowser, QVBoxLayout, QWidget)

import agents
import local_llm
from agents import (AGENTS, Agent, Bridge, _db, explique_erreur, lister_candidatures, log_erreur,
                    journal, modeles_alternatifs, reglages_connus, set_model, set_think)

TW, TH, WALL = 64, 32, 52           # tuile isométrique et hauteur des murs
ILE_W, ILE_H = 21, 15               # taille de l'île, en tuiles
EMOJI = "Segoe UI Emoji"
DUREE_ZOOM = 1.25                   # secondes

STYLE = """
* { font-family: 'Segoe UI Variable', 'Segoe UI'; color: #e8eaf2; font-size: 14px; }
QTextBrowser { background: rgba(14,16,26,120); border: none; border-radius: 12px; padding: 4px; }
QLineEdit { background: rgba(255,255,255,18); border: 1px solid rgba(255,255,255,40);
            border-radius: 12px; padding: 9px 12px; selection-background-color: #6d5bd0; }
QLineEdit:focus { border: 1px solid rgba(255,255,255,120); }
QPushButton#retour { background: transparent; border: none; color: #aab0cc; padding: 6px 10px; }
QPushButton#retour:hover { color: white; }
QMessageBox { background: #1c2030; }
"""


# ---------------------------------------------------------------- utilitaires
@functools.lru_cache(maxsize=4096)
def _shade(rgb, f):
    c = QColor.fromRgba(rgb)
    return QColor(min(255, int(c.red() * f)), min(255, int(c.green() * f)), min(255, int(c.blue() * f)))


def shade(c, f):
    return _shade(QColor(c).rgba(), round(f, 3))


def mix(a, b, t):
    a, b = QColor(a), QColor(b)
    return QColor(int(a.red() * (1 - t) + b.red() * t), int(a.green() * (1 - t) + b.green() * t),
                  int(a.blue() * (1 - t) + b.blue() * t))


def alpha(c, a):
    c = QColor(c)
    c.setAlpha(max(0, min(255, int(a))))
    return c


def ease(t):                         # smootherstep : départ et arrivée très doux
    t = max(0.0, min(1.0, t))
    return t * t * t * (t * (t * 6 - 15) + 10)


def infos(r):
    """Texte affiché au survol : ce que fait l'agent."""
    if r.pending:
        return "J'ai une question pour toi. Clique pour me répondre !"
    if r.busy:
        return "Je suis en plein travail, je te réponds dans un instant."
    if r.cle == "pc":
        return (f"CPU {psutil.cpu_percent()}% · RAM {psutil.virtual_memory().percent}%. "
                "Je surveille les processus et les ports ouverts.")
    if r.cle == "candidatures":
        try:
            n = _db().execute("SELECT COUNT(*) FROM cand").fetchone()[0]
        except Exception:
            n = 0
        return f"{n} candidature(s) suivie(s). Je prépare tes lettres et tes relances."
    return "Je trie ta boîte Gmail et je prépare tes réponses."


def md(texte):
    """Mise en forme minimale du texte de l'agent (gras, puces) pour l'affichage."""
    t = html.escape(texte)
    t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
    t = re.sub(r"(?m)^\s*[\*\-] ", "• ", t)
    return t.replace("\n", "<br>")


# ---------------------------------------------------------------- décor des bureaux (u, v = tuiles depuis le coin du bureau)
DECOR = {
    "candidatures": [
        ("tapis", 1.6, 2.4, 3.8, 3.0, "#a597f0"),
        ("meuble", 0.4, 0.08, 1.7, .55, "#8c7bdc"), ("meuble", 4.7, 0.08, 1.7, .55, "#8c7bdc"),
        ("plante", 6.3, 0.6), ("plante", 0.45, 5.5), ("lampe", 0.5, 3.6), ("classeur", 6.2, 5.3),
    ],
    "mails": [
        ("tapis", 1.7, 2.5, 3.6, 3.0, "#f5b977"),
        ("meuble", 0.4, 0.08, 1.7, .55, "#d98e45"), ("imprimante", 4.9, 0.12),
        ("plante", 6.3, 0.6), ("plante", 0.45, 5.4), ("canape", 5.4, 4.9, "#c9704a"), ("lampe", 0.5, 3.3),
    ],
    "pc": [
        ("tapis", 2.0, 2.2, 4.0, 2.3, "#3fb7ad"),
        ("serveur", 0.5, 0.12), ("serveur", 1.5, 0.12), ("serveur", 6.2, 0.12),
        ("plante", 7.2, 3.9), ("lampe", 0.5, 3.3), ("classeur", 6.8, 3.2),
    ],
}


class Room:
    def __init__(self, cle, cfg, x, y, w, h):
        self.cle, self.cfg, self.x, self.y, self.w, self.h = cle, cfg, x, y, w, h
        self.color = QColor(cfg["couleur"])
        self.st = {k: (v[0], v[1], x + v[2] * w, y + v[3] * h) for k, v in cfg["stations"].items()}
        hx, hy = self.st[cfg["home"]][2:]
        self.pos, self.target = QPointF(hx, hy + .8), QPointF(hx, hy + .8)
        self.at, self.face = cfg["home"], 1
        self.hv, self.hover = 0.0, False
        self.busy, self.pending, self.marche, self.started, self.depuis = False, False, False, False, 0.0
        self.a_repondu, self.dwell, self.note = False, 0.0, ""
        self.bulle, self.info, self.typed, self.wait = "", "", 0.0, 2.0
        self.agent = self.bridge = self.barre = None
        self.hair = QColor(["#3a2a22", "#c9a35a", "#2a2f45"][len(cle) % 3])

    def aller(self, cle):
        sx, sy = self.st[cle][2:]
        self.target = QPointF(sx, sy + .8)
        self.dest = cle


# ---------------------------------------------------------------- barre d'interaction
class Barre(QWidget):
    """Barre en haut au centre : conversation avec l'agent du bureau."""
    def __init__(self, campus, room, client):
        super().__init__(campus)
        self.campus, self.room = campus, room
        cfg = room.cfg
        self.setObjectName("barre")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self.setStyleSheet(f"QWidget#barre{{background:rgba(18,20,32,232);border:1px solid {cfg['couleur']};"
                           "border-radius:20px;}")
        self.fx = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.fx)

        retour = QPushButton("‹ Carte")
        retour.setObjectName("retour")
        retour.setCursor(Qt.PointingHandCursor)
        retour.clicked.connect(campus.retour)
        titre = QLabel(f"{cfg['emoji']}  {cfg['titre']}")
        titre.setStyleSheet(f"font-weight:600;font-size:15px;color:{cfg['couleur']}")
        self.champ = QLineEdit()
        self.champ.setPlaceholderText("Écris à cet agent…")
        self.champ.returnPressed.connect(self.envoyer)
        self.chat = QTextBrowser()
        self.chat.setFixedHeight(230)
        self.chat.hide()
        self.puces = QWidget()
        self.puces.setStyleSheet("background:transparent;")
        self.puces_lay = QGridLayout(self.puces)
        self.puces_lay.setContentsMargins(0, 0, 0, 0)
        self.puces.hide()
        haut = QHBoxLayout()
        haut.addWidget(retour)
        haut.addWidget(titre)
        haut.addStretch(1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 10, 12, 12)
        lay.addLayout(haut)
        lay.addWidget(self.chat)
        lay.addWidget(self.puces)
        couleur = cfg["couleur"]
        self.champ.setMinimumHeight(40)
        self.champ.setStyleSheet(f"QLineEdit{{background:rgba(255,255,255,22);color:#f2f4ff;border:2px solid {couleur};"
                                 "border-radius:14px;padding:6px 14px;font-size:14px;}")
        self.bt_env = QPushButton("Envoyer ➤")
        self.bt_env.setCursor(Qt.PointingHandCursor)
        self.bt_env.setMinimumHeight(40)
        self.bt_env.setStyleSheet(f"QPushButton{{background:{couleur};color:#14161f;border:none;border-radius:14px;"
                                  "padding:6px 16px;font-weight:600;}QPushButton:hover{background:#ffffff;}")
        self.bt_env.clicked.connect(self.envoyer)
        saisie = QHBoxLayout()
        saisie.addWidget(self.champ, 1)
        saisie.addWidget(self.bt_env)
        lay.addLayout(saisie)
        self.statut = QLabel("")
        self.statut.setStyleSheet("color:#c9cde6;padding:2px 6px;")
        self.statut.setWordWrap(True)
        self.statut.hide()
        lay.addWidget(self.statut)
        self.t_statut = QTimer(self)
        self.t_statut.timeout.connect(self.maj_statut)
        self.t_statut.start(500)

        room.bridge = b = Bridge()
        room.agent = Agent(client, b, cfg["prompt"], cfg["tools"], key=room.cle)
        b.tool_started.connect(self.on_tool)
        b.reply.connect(self.on_reply)
        b.error.connect(self.on_error)
        b.ask.connect(self.on_ask)
        b.ask_choice.connect(self.on_question)
        b.info.connect(self.on_info)
        b.brouillon.connect(self.on_brouillon)
        self.anim = None
        self.wiz = None
        self.apres_reply = None
        self.suites = {}
        self.hide()

    # ---- apparition / disparition
    def place(self):
        w = min(740, self.campus.width() - 40)
        self.setFixedWidth(w)
        self.adjustSize()
        self.x0 = (self.campus.width() - w) // 2
        self.move(self.x0, 14)

    def glisser(self, entrer, fin=None):
        self.place()
        a = QVariantAnimation(self)
        a.setDuration(420 if entrer else 260)
        a.setEasingCurve(QEasingCurve.OutCubic if entrer else QEasingCurve.InCubic)
        a.setStartValue(0.0 if entrer else 1.0)
        a.setEndValue(1.0 if entrer else 0.0)

        def step(v):
            self.fx.setOpacity(v)
            self.move(self.x0, int(14 - 40 * (1 - v)))
        a.valueChanged.connect(step)
        if entrer:
            self.show()
            step(0.0)
        if fin:
            a.finished.connect(fin)
        a.finished.connect(lambda: None if entrer else self.hide())
        a.start()
        self.anim = a

    # ---- conversation
    def bulle(self, texte, moi):
        c = "#cfd3ea" if moi else self.room.cfg["couleur"]
        fond = "#2c3354" if moi else "#232841"
        nom = "Toi" if moi else self.room.cfg["titre"]
        if not self.chat.isVisible():
            self.chat.show()
            self.adjustSize()
        self.chat.append(
            f"<table width='100%' cellpadding='9' cellspacing='0' style='margin-top:6px'><tr>"
            f"<td bgcolor='{fond}'><b style='color:{c}'>{nom}</b><br>{md(texte)}</td></tr></table>")
        self.chat.verticalScrollBar().setValue(self.chat.verticalScrollBar().maximum())

    def maj_statut(self):
        r = self.room
        if r.busy and not r.pending:
            self.flash = getattr(self, "flash", 0)
            txt = f"💭 L'agent réfléchit… {int(time.perf_counter() - r.depuis)} s" + (f" · {r.note}" if r.note else "")
        else:
            txt = ""
        if txt != self.statut.text():
            vis = bool(txt)
            self.statut.setText(txt)
            if vis != self.statut.isVisible():
                self.statut.setVisible(vis)
                self.adjustSize()

    def on_info(self, txt):
        self.room.note = txt

    def on_error(self, msg):
        r = self.room
        r.note = ""
        if not r.a_repondu:
            r.started = False                    # le démarrage a échoué : on réessaiera à la prochaine entrée
        r.busy, r.pending, r.bulle = False, False, "⚠️"
        QTimer.singleShot(4000, lambda: setattr(r, "bulle", "") if not r.busy else None)
        self.bulle("⚠️ " + explique_erreur(msg) + "\n(Détails dans le fichier erreurs.log du dossier .mon_agent)", False)
        self.vider_puces()
        self.champ.setPlaceholderText("Écris à cet agent…")

    def demarrer(self):
        r = self.room
        if r.started:
            return
        r.started = True
        if r.cfg.get("ouverture"):                     # ouverture écrite à l'avance : instantanée, sans appel à l'IA
            q, choix = r.cfg["ouverture"]
            r.a_repondu, r.bulle = True, "❓"
            self.bulle(q, False)
            self.faire_puces(choix, self.choix_ouverture)
            self.champ.setPlaceholderText("Clique une proposition ou écris ici…")
            self.adjustSize()
            return
        r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
        self.champ.setPlaceholderText("Je prépare mes questions…")
        msg = r.cfg["demarrage"]
        if r.cle == "candidatures":
            try:
                msg += "\n\nÉtat actuel du suivi (liste vide = aucune candidature enregistrée) : " + lister_candidatures()
            except Exception:
                pass
        r.agent.send(msg)

    def choix_ouverture(self, choix):
        r = self.room
        self.vider_puces()
        self.bulle(choix, True)
        if self.parcours(choix):
            return
        if choix.startswith("✉️"):                     # assistant de rédaction : adresse, objet, thème
            self.wiz = {"etape": "dest"}
            self.bulle("À quelle adresse e-mail dois-je l'envoyer ?", False)
            self.champ.setPlaceholderText("adresse@exemple.fr")
            self.champ.setFocus()
            self.adjustSize()
            return
        r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
        self.champ.setPlaceholderText("L'agent travaille…")
        r.agent.send(f"Baptiste choisit : « {choix} ». Commence tout de suite, avec ses mails (lister_mails d'abord) ; "
                     "pose ensuite une question courte avec poser_question seulement si c'est nécessaire.")

    def assistant_mail(self, txt):
        w, r = self.wiz, self.room
        self.champ.clear()
        self.bulle(txt, True)
        if w.get("type") == "lettre":
            return self.assistant_lettre(txt)
        if w.get("type") == "offre":
            return self.assistant_offre(txt)
        if w.get("type") == "ajout":
            if w["etape"] == "entreprise":
                w["entreprise"], w["etape"] = txt, "poste"
                return self.demander("Pour quel poste ?", "Intitulé du poste")
            self.wiz = None
            return self.ajouter_suivi(w["entreprise"], txt)
        if w["etape"] == "dest":
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", txt):
                self.bulle("Cette adresse n'a pas l'air valide. Écris-la sous la forme prenom@exemple.fr", False)
                return
            w["dest"], w["etape"] = txt, "objet"
            if w.get("consigne"):                      # relance : tout est connu, on rédige directement
                self.rediger()
                return
            self.bulle("Quel est l'objet du mail ?", False)
            self.champ.setPlaceholderText("Objet du mail")
        elif w["etape"] == "objet":
            w["objet"], w["etape"] = txt, "theme"
            self.bulle("De quoi doit parler le mail ? Donne-moi le thème et les points importants : je rédige le texte.", False)
            self.champ.setPlaceholderText("Le thème du mail, en quelques mots")
        elif w["etape"] == "modif":
            w["consigne"] = (f"Voici le mail actuel :\n\n{w['corps']}\n\nModifie-le selon cette demande de Baptiste : {txt}")
            self.rediger()
        else:
            w["theme"] = txt
            w["consigne"] = (f"Rédige le mail. Destinataire : {w['dest']}. Objet : {w['objet']}. "
                             f"Thème donné par Baptiste : {txt}.")
            self.rediger()

    SYS_LETTRE = ("Tu rédiges des lettres de motivation en français pour Baptiste, étudiant en cycle ingénieur à l'ESIEE-IT "
                  "(ING3) qui cherche une alternance de 3 ans en cybersécurité / SSI (5 semaines en entreprise, 4 semaines à "
                  "l'école). Réponds UNIQUEMENT par la lettre, prête à envoyer : objet inclus en première ligne, "
                  "formule d'appel, 4 paragraphes courts (motivation pour l'entreprise, compétences utiles, ce qu'il apporte, "
                  "rythme d'alternance), formule de politesse, signature « Baptiste ». Ton sincère, précis, sans cliché. "
                  "IMPORTANT : la lettre doit tenir sur UNE page A4, soit 250 à 300 mots au maximum, 4 paragraphes courts. "
                  "Jamais de crochets ni de texte à compléter : n'invente aucun fait, reste sur ce qui est donné.")
    SYS_ANALYSE = ("Tu analyses une offre d'alternance pour Baptiste, étudiant en cycle ingénieur à l'ESIEE-IT (ING3) qui vise "
                   "la cybersécurité / SSI (rythme 5 semaines en entreprise, 4 semaines à l'école, contrat de 3 ans). "
                   "Réponds en français, de façon concise (200 mots max) : **Poste et missions**, **Compétences demandées**, "
                   "**Adéquation avec son profil** (points forts / manques), **Points d'attention** (rythme, durée, flou), "
                   "**Verdict** (à tenter, à voir, à éviter) avec une raison. Si le texte n'est pas une offre, dis-le.")
    SYS_PC = ("Tu analyses un PC Windows pour Baptiste (lecture seule, tu ne modifies rien). À partir des mesures fournies, "
              "explique en français clair et par points courts ce qui est normal, ce qui ralentit ou inquiète, et ce qui "
              "paraît suspect (à vérifier, sans affirmer qu'il y a un virus). Termine par 2 conseils concrets. 200 mots max.")

    # ----- parcours prédéfinis des menus d'ouverture (sans dépendre de l'IA pour choisir les outils)
    def parcours(self, choix):
        cle = self.room.cle
        if cle == "candidatures":
            if choix.startswith("✍️"):
                self.wiz = {"type": "lettre", "etape": "entreprise"}
                self.demander("Pour quelle entreprise veux-tu la lettre ?", "Nom de l'entreprise")
            elif choix.startswith("📋"):
                self.suivi()
            elif choix.startswith("↩️"):
                self.choisir_cand("relance")
            elif choix.startswith("🔍"):
                self.wiz = {"type": "offre", "etape": "texte"}
                self.demander("Colle ici le texte de l'offre (annonce complète, ou au moins missions et profil recherché).",
                              "Colle le texte de l'offre ici")
            else:
                return False
            return True
        if cle == "pc":
            outils = {"🐌": (agents.etat_systeme, agents.processus_gourmands),
                      "🛡️": (agents.ports_ouverts, agents.programmes_demarrage, agents.processus_gourmands),
                      "📊": (agents.etat_systeme,),
                      "🚀": (agents.programmes_demarrage,)}
            fns = outils.get(choix[:1]) or outils.get(choix[:2])
            if not fns:
                return False

            def analyse():
                data = "\n\n".join(f"## {f.__name__}\n{f()}" for f in fns)[:6000]
                return self.room.agent.generer(self.SYS_PC, f"Demande : {choix}\n\nMesures :\n{data}")
            self.en_fond(analyse, {})
            return True
        return False

    def demander(self, question, placeholder):
        self.bulle(question, False)
        self.champ.setPlaceholderText(placeholder)
        self.champ.setFocus()
        self.adjustSize()

    def en_fond(self, fn, apres=None):
        r = self.room
        r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
        self.champ.setPlaceholderText("L'agent travaille…")
        self.apres_reply = apres
        bridge = r.bridge

        def t():
            try:
                bridge.reply.emit(fn())
            except Exception as e:
                log_erreur()
                bridge.error.emit(str(e))
        threading.Thread(target=t, daemon=True).start()

    def apres(self, suites):
        """Boutons proposés après un résultat : actions utiles + retour au menu."""
        self.suites = dict(suites)
        self.suites["⬅ Menu"] = self.montrer_menu
        self.faire_puces(list(self.suites), self.action_apres)
        self.champ.setPlaceholderText("Clique une proposition ou écris ici…")
        self.adjustSize()

    def action_apres(self, c):
        fn = self.suites.get(c)
        self.vider_puces()
        if c.startswith("⬅"):
            self.montrer_menu()
        else:
            self.bulle(c, True)
            if fn:
                fn()

    def montrer_menu(self):
        q, choix = self.room.cfg["ouverture"]
        self.wiz = None
        self.vider_puces()
        self.bulle(q, False)
        self.faire_puces(choix, self.choix_ouverture)
        self.champ.setPlaceholderText("Clique une proposition ou écris ici…")
        self.adjustSize()

    def candidatures(self):
        rows = json.loads(agents.lister_candidatures())
        return [dict(zip(("id", "entreprise", "poste", "statut", "date", "notes"), x)) for x in rows]

    def suivi(self):
        lignes = self.candidatures()
        if not lignes:
            self.bulle("Aucune candidature enregistrée pour l'instant.", False)
            self.apres({"➕ Ajouter une candidature": self.ajout_manuel})
            return
        txt = "**Tes candidatures :**\n\n" + "\n".join(
            f"- **{c['entreprise']}** – {c['poste']} · {c['statut']} · {c['date']}" for c in lignes)
        self.bulle(txt, False)
        self.apres({"➕ Ajouter une candidature": self.ajout_manuel,
                    "🔄 Changer un statut": lambda: self.choisir_cand("statut")})

    def ajout_manuel(self):
        self.wiz = {"type": "ajout", "etape": "entreprise"}
        self.demander("Chez quelle entreprise as-tu postulé ?", "Nom de l'entreprise")

    def ajouter_suivi(self, entreprise, poste):
        agents.ajouter_candidature(entreprise, poste or "Alternance")
        self.bulle(f"✅ {entreprise} ajoutée à ton suivi.", False)
        self.apres({})

    def choisir_cand(self, mode):
        lignes = self.candidatures()[-4:][::-1]
        if not lignes:
            self.bulle("Aucune candidature enregistrée : ajoute d'abord celle que tu veux suivre.", False)
            self.apres({"➕ Ajouter une candidature": self.ajout_manuel})
            return
        q = "Quelle candidature relancer ?" if mode == "relance" else "Quelle candidature modifier ?"
        self.bulle(q + " (les 4 plus récentes)", False)
        self.suites = {f"{c['entreprise']} – {c['poste']}"[:50]: (lambda c=c: self.cand_choisie(mode, c)) for c in lignes}
        self.faire_puces(list(self.suites), self.action_apres_cand)
        self.champ.setPlaceholderText("Clique sur une candidature")
        self.adjustSize()

    def action_apres_cand(self, c):
        fn = self.suites.get(c)
        self.vider_puces()
        self.bulle(c, True)
        if fn:
            fn()

    def cand_choisie(self, mode, c):
        if mode == "relance":
            self.wiz = {"type": "mail", "etape": "dest", "objet": f"Relance – candidature {c['poste']}", "cand_id": c["id"],
                        "consigne": (f"Rédige un court mail de relance poli pour ma candidature au poste « {c['poste']} » chez "
                                     f"{c['entreprise']}, envoyée le {c['date']} (statut : {c['statut']}). Rappelle brièvement "
                                     "ma motivation et demande où en est le processus de recrutement.")}
            self.demander(f"À quelle adresse e-mail envoyer la relance à {c['entreprise']} ?", "adresse@exemple.fr")
        else:
            self.suites = {s: (lambda s=s: self.statut_choisi(c, s)) for s in ("relancée", "entretien", "refus", "acceptée")}
            self.bulle(f"Nouveau statut pour {c['entreprise']} ?", False)
            self.faire_puces(list(self.suites), self.action_apres_cand)

    def statut_choisi(self, c, statut):
        agents.changer_statut(c["id"], statut)
        self.bulle(f"✅ {c['entreprise']} : statut « {statut} ».", False)
        self.apres({})

    def assistant_lettre(self, txt):
        w = self.wiz
        if w["etape"] == "entreprise":
            w["entreprise"], w["etape"] = txt, "poste"
            self.demander("Pour quel poste ?", "Intitulé du poste")
        elif w["etape"] == "poste":
            w["poste"], w["etape"] = txt, "points"
            self.demander("Colle l'offre ou donne les points à mettre en avant (écris « rien » pour une lettre générale).",
                          "Offre, ou points à mettre en avant")
        elif w["etape"] == "modif":
            w["consigne"] = f"Voici la lettre actuelle :\n\n{w['corps']}\n\nModifie-la selon cette demande de Baptiste : {txt}"
            self.rediger()
        else:
            extra = "" if txt.lower().strip(" .") in ("rien", "non", "aucun") else f"\nÀ mettre en avant ou offre : {txt}"
            if w.get("offre") and not extra:
                extra = f"\nOffre : {w['offre']}"
            w["consigne"] = (f"Rédige la lettre. Entreprise : {w['entreprise']}. Poste : {w['poste']}.{extra}\n\n"
                             f"Infos sur Baptiste :\n{agents.PROFIL}\n{agents.profil_local()}")
            self.rediger()

    def assistant_offre(self, txt):
        w = self.wiz
        self.wiz = None
        offre = txt

        def analyse():
            return self.room.agent.generer(self.SYS_ANALYSE, offre[:6000])

        def lettre():
            self.wiz = {"type": "lettre", "etape": "entreprise", "offre": offre[:3000]}
            self.demander("Pour quelle entreprise veux-tu la lettre ?", "Nom de l'entreprise")
        self.en_fond(analyse, {"✍️ Écrire la lettre pour cette offre": lettre,
                               "➕ L'ajouter à mon suivi": self.ajout_manuel})

    SYS_MAIL = ("Tu rédiges des e-mails en français pour Baptiste, étudiant en cycle ingénieur à l'ESIEE-IT qui cherche une "
                "alternance en cybersécurité. Réponds UNIQUEMENT par le texte du mail : salutation, corps, formule de "
                "politesse, signature « Baptiste ». Pas d'objet, pas de commentaire, jamais de crochets ni de texte à "
                "compléter. Ton professionnel et chaleureux, naturel, concis.")

    def rediger(self):
        r, w = self.room, self.wiz
        w["etape"] = "redaction"
        r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
        self.champ.setPlaceholderText("L'agent rédige…")
        r.aller(r.cfg["map"].get("lister_mails", r.cfg["home"]))
        agent, bridge, consigne = r.agent, r.bridge, w["consigne"]

        def travail():
            try:
                bridge.brouillon.emit(agent.generer(self.SYS_LETTRE if w.get("type") == "lettre" else self.SYS_MAIL, consigne))
            except Exception as e:
                log_erreur()
                bridge.error.emit(str(e))
        threading.Thread(target=travail, daemon=True).start()

    def on_brouillon(self, corps):
        r, w = self.room, self.wiz
        r.busy, r.bulle = False, "❓"
        r.aller(r.cfg["home"])
        if not w:
            return
        w["corps"], w["etape"] = corps, "choix"
        if w.get("type") == "lettre":
            self.bulle(f"**Lettre de motivation – {w['entreprise']}**\n\n{corps}", False)
            self.faire_puces(["📄 Télécharger en PDF", "📋 Copier le texte", "✏️ Modifier", "❌ Annuler"], self.action_brouillon)
            self.champ.setPlaceholderText("Clique sur un bouton")
            self.adjustSize()
            return
        self.bulle(f"**Prêt à envoyer :**\n\n**À :** {w['dest']}\n\n**Objet :** {w['objet']}\n\n{corps}", False)
        self.faire_puces(["✅ Envoyer", "✏️ Modifier", "❌ Annuler"], self.action_brouillon)
        self.champ.setPlaceholderText("Clique sur un bouton")
        self.adjustSize()

    def action_brouillon(self, choix):
        r, w = self.room, self.wiz
        self.vider_puces()
        self.bulle(choix, True)
        if not w:
            return
        if choix.startswith("✏️"):
            w["etape"] = "modif"
            self.bulle("Que veux-tu changer ? (ton, longueur, un détail à ajouter ou retirer…)", False)
            self.champ.setPlaceholderText("Ce que je dois modifier")
            self.champ.setFocus()
        elif choix.startswith("❌"):
            self.wiz = None
            self.bulle("D'accord, c'est annulé. Rien n'a été envoyé ni enregistré.", False)
            self.apres({})
        elif choix.startswith("📋"):
            QApplication.clipboard().setText(w["corps"])
            self.bulle("✅ Lettre copiée : tu peux la coller (Ctrl + V) dans le formulaire de candidature. "
                       "Tu peux aussi la télécharger en PDF ou la modifier.", False)
            self.faire_puces(["📄 Télécharger en PDF", "📋 Copier le texte", "✏️ Modifier", "❌ Annuler"],
                             self.action_brouillon)
            self.adjustSize()
        elif choix.startswith("📄"):
            ent, poste, corps = w["entreprise"], w.get("poste", ""), w["corps"]
            nom = re.sub(r'[\\/:*?"<>|]', " ", f"Lettre de motivation - {ent}").strip() + ".pdf"
            dossier = os.path.join(os.path.expanduser("~"), "Downloads")
            chemin, _ = QFileDialog.getSaveFileName(self, "Enregistrer la lettre en PDF",
                                                    os.path.join(dossier if os.path.isdir(dossier) else os.path.expanduser("~"), nom),
                                                    "PDF (*.pdf)")
            if not chemin:
                self.bulle("Enregistrement annulé : ta lettre est toujours là, tu peux réessayer.", False)
                self.faire_puces(["📄 Télécharger en PDF", "📋 Copier le texte", "✏️ Modifier", "❌ Annuler"], self.action_brouillon)
                return
            try:
                lettre_en_pdf(corps, chemin)
                agents.enregistrer_lettre(ent, corps)      # copie texte de sauvegarde dans .mon_agent\lettres
            except Exception as e:
                log_erreur()
                self.bulle("⚠️ Impossible de créer le PDF : " + str(e), False)
                return
            self.wiz = None
            self.bulle(f"✅ Lettre enregistrée en PDF :\n{chemin}", False)
            self.apres({"📂 Ouvrir le PDF": lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(chemin)),
                        "➕ L'ajouter à mon suivi": lambda: self.ajouter_suivi(ent, poste)})
        else:
            r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
            self.champ.setPlaceholderText("Envoi en cours…")
            bridge, dest, objet, corps = r.bridge, w["dest"], w["objet"], w["corps"]
            cand = w.get("cand_id")
            self.wiz = None
            self.apres_reply = {}
            r.aller(r.cfg["map"].get("envoyer_mail", r.cfg["home"]))

            def envoi():
                try:
                    agents.envoyer_mail(dest, objet, corps)
                    if cand:
                        agents.changer_statut(cand, "relancée")
                    bridge.reply.emit(f"✅ Mail envoyé à {dest}. Tu le retrouves dans « Messages envoyés » de Gmail.")
                except Exception as e:
                    log_erreur()
                    bridge.error.emit(str(e))
            threading.Thread(target=envoi, daemon=True).start()

    def envoyer(self):
        txt = self.champ.text().strip()
        r = self.room
        if not txt:
            return
        if self.wiz:
            self.assistant_mail(txt)
            return
        if r.pending:
            self.repondre(txt)
            return
        if r.busy:
            self.statut.setText("⏳ L'agent travaille encore, patiente un instant…")
            self.statut.show()
            return
        self.champ.clear()
        self.bulle(txt, True)
        r.busy, r.bulle, r.depuis = True, "💭", time.perf_counter()
        self.champ.setPlaceholderText("L'agent travaille…")
        r.agent.send(txt)

    def repondre(self, txt):
        r = self.room
        self.champ.clear()
        self.bulle(txt, True)
        self.vider_puces()
        r.pending, r.bulle, r.depuis = False, "💭", time.perf_counter()
        self.champ.setPlaceholderText("L'agent travaille…")
        r.bridge.answer_text = txt
        r.bridge.event.set()

    def vider_puces(self):
        while self.puces_lay.count():
            w = self.puces_lay.takeAt(0).widget()
            if w:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self.puces.hide()

    def faire_puces(self, choix, action):
        """Boutons de réponse rapide, sur 2 colonnes, texte raccourci (les propositions longues restent cliquables)."""
        couleur = self.room.cfg["couleur"]
        fm = QFontMetrics(self.font())
        for i, c in enumerate(choix):
            b = QPushButton(fm.elidedText(c, Qt.ElideRight, 300))
            b.setToolTip(c)
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(b.sizePolicy().horizontalPolicy().Ignored, b.sizePolicy().verticalPolicy())
            b.setStyleSheet(f"QPushButton{{background:rgba(255,255,255,14);border:1px solid {couleur};"
                            "border-radius:14px;padding:7px 14px;text-align:left;}"
                            f"QPushButton:hover{{background:{couleur};color:#14161f;}}")
            b.clicked.connect(lambda _=False, t=c: action(t))
            self.puces_lay.addWidget(b, i // 2, i % 2)
        self.puces.show()
        self.adjustSize()

    def options_texte(self, texte):
        """Si le modèle a écrit des choix dans son texte (liste 1. 2. 3. ou puces), on en fait des boutons."""
        items = re.findall(r"(?m)^\s*(?:\d+[.)]|[-*•])\s+(.{2,90}?)\s*$", texte)
        items = [re.sub(r"\*+", "", i).strip(" :") for i in items]
        return items[:4] if len(items) >= 2 else []

    def envoyer_texte(self, t):
        self.champ.setText(t)
        self.envoyer()

    def on_question(self, question, choix):
        r = self.room
        r.a_repondu = True
        journal("question", f"{question[:120]!r} choix={[str(c)[:60] for c in choix]}")
        r.pending, r.bulle = True, "❓"
        self.bulle(question, False)
        self.vider_puces()
        self.faire_puces([str(c) for c in choix[:4]], self.repondre)
        self.champ.setPlaceholderText("Clique une proposition ou réponds ici…")
        self.champ.setFocus()
        self.adjustSize()

    def on_tool(self, nom):
        r = self.room
        if nom == "poser_question":
            r.bulle = "❓"
            return
        r.bulle = "📝" if nom == "retenir" else "⚙️"
        r.aller(r.cfg["map"].get(nom, r.cfg["home"]))

    def on_reply(self, texte):
        r = self.room
        r.a_repondu, r.note = True, ""
        r.busy, r.pending, r.bulle = False, False, "✅"
        r.aller(r.cfg["home"])
        QTimer.singleShot(2800, lambda: setattr(r, "bulle", "") if not r.busy else None)
        self.vider_puces()
        suite, self.apres_reply = self.apres_reply, None
        if texte.strip():
            self.bulle(texte, False)
            opts = self.options_texte(texte) if suite is None else []
            if opts:
                self.faire_puces(opts, self.envoyer_texte)
        if suite is not None:
            self.apres(suite)
        journal("reponse", f"{len(texte)} caracteres, {len(self.options_texte(texte))} options detectees : {texte[:200]!r}")
        self.champ.setPlaceholderText("Écris à cet agent…")
        self.champ.setFocus()

    def on_ask(self, texte):
        """Confirmation d'une action sensible, directement dans la barre (plus de fenêtre en plus)."""
        r = self.room
        r.bulle = "❓"
        self.vider_puces()
        self.bulle(texte.replace("\n", "<br>") if False else texte, False)
        self.faire_puces(["✅ Envoyer / autoriser", "❌ Annuler"], self.reponse_confirmation)
        self.champ.setPlaceholderText("Clique pour confirmer ou annuler")
        self.adjustSize()

    def reponse_confirmation(self, choix):
        r = self.room
        self.vider_puces()
        self.bulle(choix, True)
        r.bulle = "💭"
        self.champ.setPlaceholderText("L'agent travaille…")
        r.bridge.answer = choix.startswith("✅")
        r.bridge.event.set()


# ---------------------------------------------------------------- campus
class Campus(QWidget):
    test_fini = Signal(bool, str)
    test_etape = Signal(str)

    def __init__(self, client, cle=""):
        super().__init__()
        self.setWindowTitle("Mon agent IA")
        self.resize(1180, 720)
        self.setMouseTracking(True)
        self.client, self.cle, self.focus = client, cle, None
        self.phase, self.t, self.bob, self.fa = 0.0, 0.0, 0.0, 0.0   # fa : 0 = carte, 1 = dans un bureau
        self.cam = None
        self.sky = None
        pos = {"candidatures": (1.5, 1.5, 7, 6), "mails": (12, 1.5, 7, 6), "pc": (6.5, 8.5, 8, 5)}
        self.rooms = [Room(k, AGENTS[k], *pos[k]) for k in AGENTS]
        rnd = random.Random(7)
        self.patches = [(rnd.uniform(.5, ILE_W - 1.5), rnd.uniform(.5, ILE_H - 1.5), rnd.uniform(.5, 1.3)) for _ in range(46)]
        self.fleurs = [(rnd.uniform(.4, ILE_W - .4), rnd.uniform(.4, ILE_H - .4),
                        rnd.choice(["#ffd9e8", "#fff3a8", "#ffffff", "#ffb3c7"])) for _ in range(70)]
        self.etoiles = [(rnd.random(), rnd.random() * .4, rnd.uniform(0, 6.28), rnd.uniform(1, 2.2)) for _ in range(46)]
        self.oiseaux = [(rnd.random(), rnd.uniform(.08, .3), rnd.uniform(.012, .03)) for _ in range(3)]
        self.motes = [[rnd.uniform(0, ILE_W), rnd.uniform(0, ILE_H), rnd.uniform(0, 40), rnd.uniform(.3, 1)] for _ in range(22)]
        self.rocs = [(rnd.uniform(0, 1), rnd.uniform(26, 84)) for _ in range(7)]
        self.deco = [("arbre", x, y) for x, y in ((.8, .9), (.8, 4), (20.2, 1), (20.2, 5), (5.4, 9.2), (17.4, 10.6),
                                                  (1.2, 13.8), (19.6, 13.8), (7, 14.4), (12.2, 14.5), (16.6, 13.5), (9.6, .5), (3.2, 8.4))]
        self.deco += [("lampadaire", 9.2, 3.6), ("lampadaire", 11.8, 3.6), ("lampadaire", 9.2, 7.4), ("banc", 1.8, 9.2), ("banc", 5.2, 12.8)]
        self.sc, self.cx, self.cy = self.vue_globale()
        self.prep()
        self.ile_cache, self.ile_cle = None, None
        QShortcut(QKeySequence(Qt.Key_Escape), self).activated.connect(self.retour)
        self.local = bool(getattr(client, "local", False))
        self.statut_txt, self.statut_ok = ("Moteur local prêt", True) if self.local else ("Connexion à Gemini…", None)
        self.test_fini.connect(self.on_test)
        self.test_etape.connect(lambda t: setattr(self, "statut_txt", t))
        QShortcut(QKeySequence("Ctrl+Shift+K"), self).activated.connect(self.changer_cle)
        if not self.local:
            threading.Thread(target=self.tester, daemon=True).start()
        self.t0 = time.perf_counter()
        t = QTimer(self)
        t.setTimerType(Qt.PreciseTimer)
        t.timeout.connect(self.tick)
        t.start(16)

    # ------------------------------------------------------------ caméra
    def vue_globale(self):
        return min(self.width() / 1280, self.height() / 780), 96, 262

    def vue_room(self, r):
        bx = (r.x - r.y + (r.w - r.h) / 2) * TW / 2
        by = (r.x + r.y + (r.w + r.h) / 2) * TH / 2
        sc = min(.62 * self.width() / ((r.w + r.h) * TW / 2),
                 .44 * self.height() / ((r.w + r.h) * TH / 2 + WALL))
        return sc, bx, by - .18 * self.height() / sc

    def aller_cam(self, vue, fa1, fin=None):
        self.cam = dict(s0=self.sc, x0=self.cx, y0=self.cy, s1=vue[0], x1=vue[1], y1=vue[2],
                        f0=self.fa, f1=fa1, t0=time.perf_counter(), fin=fin)

    def prep(self):
        sc = self.sc
        self._a, self._b = TW / 2 * sc, TH / 2 * sc
        self._bx, self._by = self.cx * sc - self.width() / 2, self.cy * sc - self.height() / 2

    def P(self, x, y, z=0):
        return QPointF((x - y) * self._a - self._bx, (x + y) * self._b - z * self.sc - self._by)

    def poly(self, pts):
        a, b, bx, by, sc = self._a, self._b, self._bx, self._by, self.sc
        return QPolygonF([QPointF((q[0] - q[1]) * a - bx, (q[0] + q[1]) * b - (q[2] if len(q) > 2 else 0) * sc - by) for q in pts])

    # ------------------------------------------------------------ connexion Gemini
    def candidats(self, cl):
        return modeles_alternatifs(cl)

    def choisir_reflexion(self, cl, nom):
        """Trouve un réglage qui limite le temps de « réflexion » du modèle (réponses plus rapides)."""
        for code in ("budget0", "MINIMAL", "LOW"):
            try:
                tc = agents.think_depuis(code)
                cl.models.generate_content(model=nom, contents="ok",
                                           config=gtypes.GenerateContentConfig(thinking_config=tc))
                set_think(code)
                return
            except Exception as e:
                if agents.est_quota(str(e)):
                    return                      # quota : on réessaiera au prochain lancement
        set_think("")

    def tester(self):
        """Teste Gemini une seule fois ; ensuite le choix est mémorisé et on n'appelle plus rien au lancement."""
        if reglages_connus():
            self.test_fini.emit(True, "")
            return
        try:
            cl = genai.Client(api_key=self.cle, http_options=gtypes.HttpOptions(timeout=20000))
            ordre = [agents.MODEL]
            derniere = ""
            for essai in range(2):
                for nom in ordre:
                    self.test_etape.emit(f"Test du modèle {nom}…")
                    try:
                        cl.models.generate_content(model=nom, contents="Réponds uniquement par : ok")
                        if nom != agents.MODEL:
                            set_model(nom)
                        self.test_etape.emit("Réglage de la vitesse…")
                        self.choisir_reflexion(cl, nom)
                        self.test_fini.emit(True, "")
                        return
                    except Exception as e:
                        derniere = str(e)
                        log_erreur()
                        if any(x in derniere.lower() for x in ("api key", "api_key", "permission_denied", "401", "403")):
                            self.test_fini.emit(False, derniere)
                            return
                if essai == 0:
                    self.test_etape.emit("Recherche d'un modèle disponible pour ta clé…")
                    ordre = [n for n in self.candidats(cl) if n != agents.MODEL][:4]
                    if not ordre:
                        break
            self.test_fini.emit(False, derniere)
        except Exception as e:
            log_erreur()
            self.test_fini.emit(False, str(e))

    def on_test(self, ok, msg):
        self.statut_ok = ok
        self.statut_txt = f"Gemini connecté ({agents.MODEL})" if ok else "Gemini : " + explique_erreur(msg)


    def changer_cle(self):
        """Ctrl+Maj+K : choisir le moteur IA (local ou Gemini)."""
        m = QMessageBox(self)
        m.setWindowTitle("Moteur IA")
        m.setText("Quel moteur IA utiliser ?\n\n• Local (Ollama) : gratuit, illimité, sans clé, hors ligne.\n"
                  "• Gemini : plus rapide mais limité à ~20 requêtes par jour (offre gratuite).")
        b_loc = m.addButton("Local (Ollama)", QMessageBox.AcceptRole)
        b_gem = m.addButton("Gemini (clé API)", QMessageBox.AcceptRole)
        m.addButton("Annuler", QMessageBox.RejectRole)
        m.exec()
        if m.clickedButton() is b_loc:
            agents.set_moteur("local")
        elif m.clickedButton() is b_gem:
            cle, ok = QInputDialog.getText(self, "Clé API Gemini", "Colle ta clé API Gemini :", QLineEdit.Password)
            if not ok or not cle.strip():
                return
            keyring.set_password("mon_agent", "gemini", cle.strip())
            agents.set_moteur("gemini")
        else:
            return
        QMessageBox.information(self, "Moteur enregistré", "Relance l'application pour l'utiliser.")
        QApplication.quit()

    # ------------------------------------------------------------ navigation
    def ouvrir(self, r):
        if not r.barre:
            r.barre = Barre(self, r, self.client)
        self.focus = r
        for q in self.rooms:
            q.hover = False
        self.setCursor(Qt.ArrowCursor)
        self.aller_cam(self.vue_room(r), 1.0)
        QTimer.singleShot(int(DUREE_ZOOM * 1000 * .55), lambda: self.montrer(r))

    def montrer(self, r):
        if self.focus is r:
            r.barre.glisser(True)
            r.barre.champ.setFocus()
            QTimer.singleShot(450, r.barre.demarrer)

    def retour(self):
        r = self.focus
        if not r or (self.cam and self.cam["f1"] == 0.0):
            return
        r.barre.glisser(False)
        self.aller_cam(self.vue_globale(), 0.0, fin=lambda: setattr(self, "focus", None))

    def resizeEvent(self, _):
        self.sky = None
        if not self.cam:
            self.sc, self.cx, self.cy = self.vue_room(self.focus) if self.focus else self.vue_globale()
        for r in self.rooms:
            if r.barre and r.barre.isVisible():
                r.barre.place()

    def hit(self, r):
        x0, y0, x1, y1 = r.x, r.y, r.x + r.w, r.y + r.h
        return self.poly([(x0, y1, 0), (x0, y1, WALL), (x0, y0, WALL), (x1, y0, WALL), (x1, y0, 0), (x1, y1, 0)])

    def mouseMoveEvent(self, e):
        if self.focus:
            return
        self.prep()
        pt = QPointF(e.position().x(), e.position().y() - self.bob)
        sur = next((r for r in reversed(self.ordre()) if self.hit(r).containsPoint(pt, Qt.OddEvenFill)), None)
        for r in self.rooms:
            if r is sur and not r.hover:
                r.info, r.typed = infos(r), 0.0
            r.hover = r is sur
        self.setCursor(Qt.PointingHandCursor if sur else Qt.ArrowCursor)

    def mousePressEvent(self, e):
        if not self.focus:
            r = next((r for r in self.rooms if r.hover), None)
            if r:
                self.ouvrir(r)

    def leaveEvent(self, _):
        for r in self.rooms:
            r.hover = False

    def ordre(self):
        return sorted(self.rooms, key=lambda r: r.x + r.y + (r.w + r.h) / 2)

    # ------------------------------------------------------------ animation
    def tick(self):
        now = time.perf_counter()
        dt = min(.05, now - self.t0 - self.t) if self.t else .016
        self.t = now - self.t0
        self.phase += dt * 11
        if self.cam:
            c = self.cam
            k = (now - c["t0"]) / DUREE_ZOOM
            e = ease(k)
            self.sc = c["s0"] * (c["s1"] / c["s0"]) ** e
            self.cx = c["x0"] + (c["x1"] - c["x0"]) * e
            self.cy = c["y0"] + (c["y1"] - c["y0"]) * e
            self.fa = c["f0"] + (c["f1"] - c["f0"]) * e
            if k >= 1:
                self.cam = None
                if c["fin"]:
                    c["fin"]()
        self.bob = math.sin(self.t * 1.3) * 3.5 * (1 - self.fa)
        for m in self.motes:
            m[2] += dt * 6 * m[3]
            m[0] += math.sin(self.t * .6 + m[1]) * dt * .15
            if m[2] > 60:
                m[2] = 0
        for r in self.rooms:
            r.hv += ((1.0 if r.hover and not self.focus else 0.0) - r.hv) * min(1, dt * 12)
            r.dwell = r.dwell + dt if r.hover and not self.focus else 0.0
            if r.dwell > .6 and not r.started and self.statut_ok is not False:   # précharge au survol prolongé
                if not r.barre:
                    r.barre = Barre(self, r, self.client)
                r.barre.demarrer()
            if r.hover and r.typed < len(r.info):
                r.typed += dt * 55
            r.wait -= dt
            if r.wait <= 0 and not r.busy and not r.pending:
                r.aller(random.choice(list(r.st)))
                r.wait = random.uniform(2, 4) if r.hover else random.uniform(4, 8)
            dx, dy = r.target.x() - r.pos.x(), r.target.y() - r.pos.y()
            d, v = math.hypot(dx, dy), (2.2 if r.busy or r.hover else 1.5) * dt
            r.marche = d > v
            if r.marche:
                r.pos += QPointF(dx / d * v, dy / d * v)
                r.face = 1 if dx - dy >= 0 else -1
                r.at = None
            else:
                r.pos = QPointF(r.target)
                r.at = getattr(r, "dest", r.cfg["home"])
        self.update()

    # ------------------------------------------------------------ primitives
    def box(self, p, x, y, w, d, h, col, z=0, edge=True):
        p.setPen(QPen(shade(col, .5), 1) if edge else Qt.NoPen)
        p.setBrush(shade(col, .84))
        p.drawPolygon(self.poly([(x, y + d, z), (x + w, y + d, z), (x + w, y + d, z + h), (x, y + d, z + h)]))
        p.setBrush(shade(col, .64))
        p.drawPolygon(self.poly([(x + w, y, z), (x + w, y + d, z), (x + w, y + d, z + h), (x + w, y, z + h)]))
        p.setBrush(shade(col, 1.14))
        p.drawPolygon(self.poly([(x, y, z + h), (x + w, y, z + h), (x + w, y + d, z + h), (x, y + d, z + h)]))

    def glow(self, p, q, rad, col, a):
        g = QRadialGradient(q, rad)
        g.setColorAt(0, alpha(col, a))
        g.setColorAt(1, alpha(col, 0))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawEllipse(q, rad, rad)

    def emoji(self, p, q, taille, texte):
        f = QFont(EMOJI)
        f.setPixelSize(max(8, int(taille)))
        p.setFont(f)
        p.setPen(QColor("white"))
        p.drawText(QRectF(q.x() - taille, q.y() - taille * .8, taille * 2, taille * 1.6), Qt.AlignCenter, texte)

    # ------------------------------------------------------------ ciel & île
    def fond_ciel(self):
        pm = QPixmap(self.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        q = QPainter(pm)
        g = QLinearGradient(0, 0, 0, self.height())
        g.setColorAt(0, QColor("#4f3fa3"))
        g.setColorAt(.5, QColor("#b57fd0"))
        g.setColorAt(1, QColor("#ffc2c0"))
        q.fillRect(self.rect(), g)
        q.end()
        return pm

    def ciel(self, p):
        W, H = self.width(), self.height()
        if self.sky is None:
            self.sky = self.fond_ciel()
        p.drawPixmap(0, 0, self.sky)
        p.setPen(Qt.NoPen)
        for fx, fy, ph, s in self.etoiles:
            p.setBrush(QColor(255, 255, 255, int(60 + 120 * (.5 + .5 * math.sin(self.t * 1.5 + ph)))))
            p.drawEllipse(QPointF(fx * W, fy * H), s, s)
        par = (self.cx - 96) * .05
        for col, pts, k in ((QColor(140, 100, 205, 120), [(0, .8), (.14, .62), (.3, .78), (.5, .58), (.7, .8), (.86, .64), (1, .78)], .6),
                            (QColor(186, 126, 200, 150), [(0, .9), (.2, .76), (.4, .9), (.62, .74), (.82, .9), (1, .8)], 1.0)):
            p.setBrush(col)
            p.drawPolygon(QPolygonF([QPointF(x * W - par * k, y * H) for x, y in pts] + [QPointF(W + 40, H), QPointF(-40, H)]))
        for fx, fy, s in ((.08, .12, 1.3), (.72, .08, 1.0), (.88, .6, .9), (.15, .7, .8), (.45, .05, .7)):
            x, y = ((fx * W + self.t * 9 * s) % (W + 200)) - 100, fy * H
            p.setBrush(QColor(255, 255, 255, 215))
            p.drawRoundedRect(QRectF(x, y, 78 * s, 22 * s), 11 * s, 11 * s)
            p.drawEllipse(QRectF(x + 12 * s, y - 13 * s, 32 * s, 30 * s))
            p.drawEllipse(QRectF(x + 38 * s, y - 8 * s, 28 * s, 24 * s))
            p.setBrush(QColor(210, 185, 235, 90))
            p.drawRoundedRect(QRectF(x + 6 * s, y + 12 * s, 66 * s, 8 * s), 4 * s, 4 * s)
        p.setPen(QPen(QColor(70, 40, 100, 150), 1.6))
        p.setBrush(Qt.NoBrush)
        for fx, fy, v in self.oiseaux:
            x, y = ((fx + self.t * v) % 1.1 - .05) * W, fy * H + math.sin(self.t * 2 + fx * 9) * 6
            ail = 4 + 2.5 * math.sin(self.t * 9 + fx * 20)
            p.drawLine(QPointF(x - 7, y - ail), QPointF(x, y))
            p.drawLine(QPointF(x, y), QPointF(x + 7, y - ail))

    def pixmap_dpr(self):
        pm = QPixmap(self.size() * self.devicePixelRatioF())
        pm.setDevicePixelRatio(self.devicePixelRatioF())
        pm.fill(Qt.transparent)
        return pm

    def ile(self, p):
        cle = (round(self.sc, 4), round(self.cx, 2), round(self.cy, 2), self.width(), self.height())
        if self.ile_cle != cle:
            if self.cam:                         # pendant le zoom : dessin direct (la caméra change à chaque image)
                self.ile_dessin(p)
                self.ile_cache, self.ile_cle = None, None
            else:
                self.ile_cache = self.pixmap_dpr()
                q = QPainter(self.ile_cache)
                q.setRenderHint(QPainter.Antialiasing)
                self.ile_dessin(q)
                q.end()
                self.ile_cle = cle
                p.drawPixmap(0, 0, self.ile_cache)
        else:
            p.drawPixmap(0, 0, self.ile_cache)
        self.ile_anime(p)

    def ile_anime(self, p):
        k = self.sc
        c0x, c0y = 3.0, 11.6
        p.setPen(QPen(QColor(255, 255, 255, 150), 1.4))
        for i in range(4):
            w = .35 + .25 * math.sin(self.t * 1.4 + i * 1.7)
            q = self.P(c0x - 1 + i * .75, c0y - .4 + (i % 2) * .6)
            p.drawLine(q, QPointF(q.x() + 12 * k * (1 + w), q.y()))

    def ile_dessin(self, p):
        T = 58
        k = self.sc
        # ombre portée
        c = self.P(ILE_W / 2, ILE_H / 2, -T - 90)
        self.glow(p, c, 380 * k, QColor(60, 20, 90), 70)
        # roches suspendues sous l'île
        p.setPen(Qt.NoPen)
        for i, (t, prof) in enumerate(self.rocs):
            for edge in (0, 1):
                a, b = (self.P(t * ILE_W * .8, ILE_H, -T), self.P(t * ILE_W * .8 + 2.6, ILE_H, -T)) if edge == 0 else \
                       (self.P(ILE_W, t * ILE_H * .8, -T), self.P(ILE_W, t * ILE_H * .8 + 2.4, -T))
                tip = QPointF((a.x() + b.x()) / 2 + (6 if edge else -6) * k, a.y() + prof * (1.15 if edge == 0 else 1.0) * k)
                p.setBrush(QColor("#4e3322") if edge == 0 else QColor("#3b2619"))
                p.drawPolygon(QPolygonF([a, b, tip]))
        # flancs de terre
        p.setPen(QPen(QColor("#33200f"), 1))
        g = QLinearGradient(self.P(0, ILE_H, 0), self.P(0, ILE_H, -T))
        g.setColorAt(0, QColor("#8a5d3c"))
        g.setColorAt(1, QColor("#5a3a24"))
        p.setBrush(QBrush(g))
        p.drawPolygon(self.poly([(0, ILE_H, 0), (ILE_W, ILE_H, 0), (ILE_W, ILE_H, -T), (0, ILE_H, -T)]))
        g2 = QLinearGradient(self.P(ILE_W, 0, 0), self.P(ILE_W, 0, -T))
        g2.setColorAt(0, QColor("#6d4730"))
        g2.setColorAt(1, QColor("#432b1b"))
        p.setBrush(QBrush(g2))
        p.drawPolygon(self.poly([(ILE_W, 0, 0), (ILE_W, ILE_H, 0), (ILE_W, ILE_H, -T), (ILE_W, 0, -T)]))
        p.setPen(QPen(QColor(40, 24, 12, 90), 1))
        for i in range(1, 8):
            f = i / 8
            p.drawLine(self.P(f * ILE_W, ILE_H, -T * .55), self.P(f * ILE_W + .5, ILE_H, -T * .85))
        # herbe
        g3 = QLinearGradient(self.P(0, 0), self.P(ILE_W, ILE_H))
        g3.setColorAt(0, QColor("#86cf62"))
        g3.setColorAt(1, QColor("#52a246"))
        p.setPen(QPen(QColor("#b9ec8e"), 2))
        p.setBrush(QBrush(g3))
        p.drawPolygon(self.poly([(0, 0), (ILE_W, 0), (ILE_W, ILE_H), (0, ILE_H)]))
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 18))
        for x, y, s in self.patches:
            p.drawPolygon(self.poly([(x, y), (x + s, y), (x + s, y + s), (x, y + s)]))
        # chemins
        p.setBrush(QColor("#ecdcb0"))
        p.drawPolygon(self.poly([(9.4, .8), (11.6, .8), (11.6, 8.8), (9.4, 8.8)]))
        p.drawPolygon(self.poly([(2.0, 8.0), (9.4, 8.0), (9.4, 8.8), (2.0, 8.8)]))
        p.drawPolygon(self.poly([(9.4, 13.4), (11.6, 13.4), (11.6, 14.4), (9.4, 14.4)]))
        p.setBrush(QColor(255, 255, 255, 60))
        for i in range(10):
            p.drawEllipse(self.P(9.7 + (i % 3) * .7, 1.2 + i * .75), 3 * k, 1.6 * k)
        # étang
        c0x, c0y, rx, ry = 3.0, 11.6, 2.3, 1.5
        for scale, col in ((1.18, QColor("#e3d3a4")), (1.0, QColor("#4aa8e0"))):
            pts = [(c0x + math.cos(a / 14 * 6.2832) * rx * scale, c0y + math.sin(a / 14 * 6.2832) * ry * scale) for a in range(14)]
            p.setBrush(col)
            p.drawPolygon(self.poly(pts))
        p.setPen(Qt.NoPen)
        # fleurs
        for x, y, col in self.fleurs:
            q = self.P(x, y)
            p.setBrush(QColor(col))
            p.drawEllipse(q, 1.8 * k + .4, 1.2 * k + .3)

    def item_deco(self, p, genre, x, y):
        q, k = self.P(x, y), max(.6, self.sc)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 42))
        if genre == "arbre":
            p.drawEllipse(q, 18 * k, 8 * k)
            p.setBrush(QColor("#6b4a35"))
            p.drawRect(QRectF(q.x() - 3.5 * k, q.y() - 20 * k, 7 * k, 20 * k))
            sw = math.sin(self.t * 1.1 + x) * 1.6 * k
            for dy, rad, col in ((-26, 19, "#2c7a3b"), (-37, 15, "#3d9a49"), (-47, 10, "#52b35a")):
                p.setBrush(QColor(col))
                p.drawEllipse(QPointF(q.x() + sw * (-dy / 40), q.y() + dy * k), rad * k, rad * .95 * k)
        elif genre == "lampadaire":
            p.drawEllipse(q, 7 * k, 3 * k)
            p.setBrush(QColor("#3a3f58"))
            p.drawRect(QRectF(q.x() - 1.5 * k, q.y() - 42 * k, 3 * k, 42 * k))
            top = QPointF(q.x(), q.y() - 46 * k)
            self.glow(p, top, 34 * k, QColor("#ffe9a8"), 120 + 40 * math.sin(self.t * 2 + x))
            p.setBrush(QColor("#fff4c2"))
            p.drawEllipse(top, 4.5 * k, 4.5 * k)
        elif genre == "banc":
            self.box(p, x - .6, y - .2, 1.2, .4, 6, QColor("#a8744a"), z=6)
            self.box(p, x - .6, y - .2, 1.2, .08, 14, QColor("#8f5f3b"), z=12)
            self.box(p, x - .55, y - .15, .12, .3, 6, QColor("#3a3f58"))
            self.box(p, x + .43, y - .15, .12, .3, 6, QColor("#3a3f58"))

    # ------------------------------------------------------------ mobilier
    def d_plante(self, p, x, y):
        k = max(.6, self.sc)
        self.box(p, x - .2, y - .2, .4, .4, 11, QColor("#c26a4b"))
        q = self.P(x, y, 11)
        sw = math.sin(self.t * 1.2 + x * 3) * 1.4 * k
        for dx, dy, r_, col in ((-5, -9, 8, "#2f8a45"), (5, -11, 8, "#3da255"), (0, -17, 8.5, "#52b866"), (-2, -6, 7, "#47a85a")):
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(col))
            p.drawEllipse(QPointF(q.x() + dx * k + sw * (-dy / 15), q.y() + dy * k), r_ * k, r_ * k)

    def d_lampe(self, p, x, y):
        k = max(.6, self.sc)
        self.box(p, x - .12, y - .12, .24, .24, 3, QColor("#2f3350"))
        self.box(p, x - .03, y - .03, .06, .06, 36, QColor("#2f3350"), z=3, edge=False)
        q = self.P(x, y, 42)
        self.glow(p, q, 38 * k, QColor("#ffe3a0"), 110)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor("#ffeeb8"))
        p.drawPolygon(QPolygonF([QPointF(q.x() - 7 * k, q.y() + 4 * k), QPointF(q.x() + 7 * k, q.y() + 4 * k),
                                 QPointF(q.x() + 4 * k, q.y() - 5 * k), QPointF(q.x() - 4 * k, q.y() - 5 * k)]))

    def d_meuble(self, p, x, y, w, d, col):
        self.box(p, x, y, w, d, 20, QColor(col))
        yf = y + d
        p.setPen(QPen(shade(col, .55), 1))
        for i in range(1, int(w / .55)):
            p.drawLine(self.P(x + i * .55, yf, 1), self.P(x + i * .55, yf, 19))
        for i, cc in enumerate(("#e8605a", "#f0c24a", "#4aa3e8", "#7ed07a", "#b78af0")):
            if x + .15 + i * .22 < x + w - .1:
                self.box(p, x + .15 + i * .22, y + .12, .17, .26, 7 + (i * 3) % 5, QColor(cc), z=20, edge=False)

    def d_classeur(self, p, x, y):
        self.box(p, x, y, .62, .62, 30, QColor("#9aa4bc"))
        yf = y + .62
        p.setPen(QPen(QColor(60, 66, 90), 1))
        for z in (10, 20):
            p.drawLine(self.P(x, yf, z), self.P(x + .62, yf, z))
        p.setBrush(QColor("#e8ecf8"))
        for z in (5, 15, 25):
            p.drawRect(QRectF(self.P(x + .31, yf, z).x() - 4, self.P(x + .31, yf, z).y() - 1, 8, 2.4))

    def d_imprimante(self, p, x, y):
        self.box(p, x, y, .8, .55, 11, QColor("#d9dce8"))
        self.box(p, x + .12, y + .05, .55, .38, 3, QColor("#ffffff"), z=11, edge=False)
        yf = y + .55
        p.setPen(Qt.NoPen)
        led = QColor("#5be07c") if math.sin(self.t * 2 + x) > -.2 else QColor("#27502f")
        p.setBrush(led)
        p.drawEllipse(self.P(x + .65, yf, 6), 2, 2)

    def d_serveur(self, p, x, y):
        self.box(p, x, y, .8, .7, 52, QColor("#303656"))
        yf = y + .7
        for i in range(6):
            z = 6 + i * 7.5
            p.setPen(QPen(QColor(15, 18, 32), 1))
            p.setBrush(QColor("#3e4570"))
            p.drawPolygon(self.poly([(x + .06, yf, z), (x + .74, yf, z), (x + .74, yf, z + 5.5), (x + .06, yf, z + 5.5)]))
            ok = math.sin(self.t * (2 + i * .6) + x * 5 + i) > -.3
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#5ff0a0") if ok else QColor("#4a5d6e"))
            p.drawEllipse(self.P(x + .14, yf, z + 2.8), 1.7, 1.7)
            p.setBrush(QColor("#ffb15a") if (i + int(self.t * 2)) % 4 == 0 else QColor("#5a4a3e"))
            p.drawEllipse(self.P(x + .24, yf, z + 2.8), 1.5, 1.5)

    def d_canape(self, p, x, y, col):
        c = QColor(col)
        self.box(p, x, y, 1.9, .9, 9, c)
        self.box(p, x, y, 1.9, .24, 24, shade(c, .92))
        self.box(p, x, y, .24, .9, 17, shade(c, .85))
        self.box(p, x + 1.66, y, .24, .9, 17, shade(c, .85))

    def d_tapis(self, p, x, y, w, h, col):
        c = QColor(col)
        p.setPen(Qt.NoPen)
        p.setBrush(alpha(shade(c, .8), 190))
        p.drawPolygon(self.poly([(x, y), (x + w, y), (x + w, y + h), (x, y + h)]))
        p.setBrush(alpha(mix(c, QColor("white"), .3), 215))
        p.drawPolygon(self.poly([(x + .2, y + .2), (x + w - .2, y + .2), (x + w - .2, y + h - .2), (x + .2, y + h - .2)]))

    # ------------------------------------------------------------ bureau (poste de travail) & personnage
    def d_bureau(self, p, r, cle):
        _, _, sx, sy = r.st[cle]
        k = max(.6, self.sc)
        self.box(p, sx - .85, sy - .45, 1.7, .9, 16, QColor("#c89a68"))
        self.box(p, sx - .8, sy - .4, .1, .8, 14, QColor("#8a6240"), edge=False)
        self.box(p, sx + .7, sy - .4, .1, .8, 14, QColor("#8a6240"), edge=False)
        # écran
        self.box(p, sx - .09, sy - .12, .18, .1, 4, QColor("#262b42"), z=16, edge=False)
        self.box(p, sx - .4, sy - .22, .8, .07, 15, QColor("#1d2136"), z=20)
        yf = sy - .22 + .07
        actif = r.at == cle and not r.marche
        g = QLinearGradient(self.P(sx, yf, 36), self.P(sx, yf, 22))
        g.setColorAt(0, QColor("#7fd0ff") if actif else QColor("#2e3a58"))
        g.setColorAt(1, QColor("#3b82d8") if actif else QColor("#232c46"))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(g))
        p.drawPolygon(self.poly([(sx - .36, yf, 22), (sx + .36, yf, 22), (sx + .36, yf, 33), (sx - .36, yf, 33)]))
        if actif:
            p.setPen(QPen(QColor(255, 255, 255, 200), max(1, k * .8)))
            for i in range(4):
                z = 30 - i * 2.4
                wd = .18 + .15 * ((math.sin(self.phase * .3 + i * 2) + 1) / 2) + (.1 if i % 2 else 0)
                p.drawLine(self.P(sx - .3, yf, z), self.P(sx - .3 + wd * 1.5, yf, z))
            self.glow(p, self.P(sx, yf + .2, 26), 30 * k, QColor("#7fd0ff"), 55)
        # clavier + tasse
        self.box(p, sx - .32, sy + .08, .64, .2, 1.4, QColor("#e7e9f3"), z=16, edge=False)
        self.box(p, sx + .55, sy + .05, .13, .13, 4.5, QColor("#ffffff"), z=16, edge=False)

    def d_chaise(self, p, r, cle):
        _, _, sx, sy = r.st[cle]
        c = shade(r.color, .55)
        occupe = r.at == cle and not r.marche
        yc = sy + (.52 if occupe else .72)
        self.box(p, sx - .3, yc, .6, .6, 8, c, z=0)
        self.box(p, sx - .3, yc + .5, .6, .1, 24, shade(c, .9), z=0)

    def d_perso(self, p, r):
        q, k = self.P(r.pos.x(), r.pos.y()), max(.8, self.sc * 1.2)
        assis = r.at is not None and not r.marche
        s = math.sin(self.phase)
        if assis:
            q = QPointF(q.x(), q.y() - 4 * k)
            bob = math.sin(self.phase * .5) * .6 * k
        else:
            bob = s * 2.2 * k if r.marche else math.sin(self.phase * .4) * .8 * k
        pas = s * 4.5 * k if r.marche else 0
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 60))
        p.drawEllipse(q, 10 * k, 4.2 * k)
        # jambes
        p.setBrush(QColor("#2b2f48"))
        if assis:
            p.drawRoundedRect(QRectF(q.x() - 6.5 * k, q.y() - 9 * k, 5.5 * k, 9 * k), 2.5 * k, 2.5 * k)
            p.drawRoundedRect(QRectF(q.x() + 1 * k, q.y() - 9 * k, 5.5 * k, 9 * k), 2.5 * k, 2.5 * k)
        else:
            p.drawRoundedRect(QRectF(q.x() - 6 * k + pas, q.y() - 11 * k, 5 * k, 11 * k), 2.5 * k, 2.5 * k)
            p.drawRoundedRect(QRectF(q.x() + 1 * k - pas, q.y() - 11 * k, 5 * k, 11 * k), 2.5 * k, 2.5 * k)
        # buste
        p.setBrush(r.color)
        p.drawRoundedRect(QRectF(q.x() - 8 * k, q.y() - 26 * k + bob, 16 * k, 17 * k), 5 * k, 5 * k)
        p.setBrush(alpha(QColor("white"), 55))
        p.drawRoundedRect(QRectF(q.x() - 8 * k, q.y() - 26 * k + bob, 5 * k, 17 * k), 4 * k, 4 * k)
        # bras
        p.setBrush(shade(r.color, .82))
        if assis:
            ty = math.sin(self.phase * 1.8) * 2.2 * k if (r.busy or True) else 0
            p.drawRoundedRect(QRectF(q.x() - 11 * k, q.y() - 23 * k + bob, 4.5 * k, 11 * k + ty * .2), 2 * k, 2 * k)
            p.drawRoundedRect(QRectF(q.x() + 6.5 * k, q.y() - 23 * k + bob, 4.5 * k, 11 * k - ty * .2), 2 * k, 2 * k)
            p.setBrush(QColor("#f1c9a5"))
            p.drawEllipse(QPointF(q.x() - 9 * k, q.y() - 12 * k + ty * .3), 2.4 * k, 2.4 * k)
            p.drawEllipse(QPointF(q.x() + 9 * k, q.y() - 12 * k - ty * .3), 2.4 * k, 2.4 * k)
        else:
            sw = -pas * .7
            p.drawRoundedRect(QRectF(q.x() - 11.5 * k, q.y() - 24 * k + bob + sw * .3, 4.2 * k, 11 * k), 2 * k, 2 * k)
            p.drawRoundedRect(QRectF(q.x() + 7.3 * k, q.y() - 24 * k + bob - sw * .3, 4.2 * k, 11 * k), 2 * k, 2 * k)
        # tête
        hc = QPointF(q.x(), q.y() - 33 * k + bob)
        p.setBrush(QColor("#f1c9a5"))
        p.drawEllipse(hc, 8.6 * k, 8.6 * k)
        p.setBrush(r.hair)
        if assis:
            p.drawEllipse(hc, 8.9 * k, 8.9 * k)                       # vu de dos
        else:
            p.drawPie(QRectF(hc.x() - 9 * k, hc.y() - 9.4 * k, 18 * k, 18 * k), 20 * 16, 160 * 16)
            p.drawEllipse(QPointF(hc.x() - r.face * 5 * k, hc.y() - 2 * k), 4 * k, 5 * k)
            blink = math.sin(self.phase * .23) > .96
            p.setBrush(QColor("#1d1d28"))
            for dx in (-3.2, 3.2):
                ex = hc.x() + (dx + r.face * 1.8) * k
                p.drawEllipse(QPointF(ex, hc.y() + .6 * k), 1.3 * k, (.3 if blink else 1.7) * k)
        # bulle d'état
        b = r.bulle
        if b:
            f = QFont(EMOJI)
            f.setPixelSize(max(10, int(14 * k)))
            p.setFont(f)
            cy = hc.y() - 21 * k - math.sin(self.phase * .5) * 1.5 * k
            p.setPen(QPen(QColor(255, 255, 255, 230), 1.2))
            p.setBrush(QColor(28, 30, 48, 235))
            p.drawRoundedRect(QRectF(hc.x() - 13 * k, cy - 11 * k, 26 * k, 22 * k), 8 * k, 8 * k)
            p.drawPolygon(QPolygonF([QPointF(hc.x() - 3 * k, cy + 10.5 * k), QPointF(hc.x() + 3 * k, cy + 10.5 * k),
                                     QPointF(hc.x(), cy + 15 * k)]))
            p.setPen(QColor("white"))
            p.drawText(QRectF(hc.x() - 13 * k, cy - 11 * k, 26 * k, 22 * k), Qt.AlignCenter, b)

    # ------------------------------------------------------------ pièce
    def d_decor_mur(self, p, r):
        x0, y0, c = r.x, r.y, r.color
        W, H = r.w, r.h
        z0, z1 = 26, 44
        # fenêtres + lumière au sol
        for u in (W * .13, W * .64):
            p.setPen(QPen(shade(c, .45), 1.2))
            g = QLinearGradient(self.P(x0 + u, y0, z1), self.P(x0 + u, y0, z0))
            g.setColorAt(0, QColor("#e4f4ff"))
            g.setColorAt(1, QColor("#a9d6f5"))
            p.setBrush(QBrush(g))
            p.drawPolygon(self.poly([(x0 + u, y0, z0), (x0 + u + 1.5, y0, z0), (x0 + u + 1.5, y0, z1), (x0 + u, y0, z1)]))
            p.drawLine(self.P(x0 + u + .75, y0, z0), self.P(x0 + u + .75, y0, z1))
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 34))
            p.drawPolygon(self.poly([(x0 + u, y0), (x0 + u + 1.5, y0), (x0 + u + 3.4, y0 + 2.4), (x0 + u + 1.9, y0 + 2.4)]))
        for v in (H * .18, H * .6):
            p.setPen(QPen(shade(c, .45), 1.2))
            g = QLinearGradient(self.P(x0, y0 + v, z1), self.P(x0, y0 + v, z0))
            g.setColorAt(0, QColor("#d6ecff"))
            g.setColorAt(1, QColor("#9ccbee"))
            p.setBrush(QBrush(g))
            p.drawPolygon(self.poly([(x0, y0 + v, z0), (x0, y0 + v + 1.5, z0), (x0, y0 + v + 1.5, z1), (x0, y0 + v, z1)]))
            p.drawLine(self.P(x0, y0 + v + .75, z0), self.P(x0, y0 + v + .75, z1))
        # élément central du mur du fond
        u = W * .4
        if r.cle == "mails":
            q = self.P(x0 + u + .6, y0, 36)
            rad = 9 * max(.6, self.sc)
            p.setPen(QPen(shade(c, .4), 2))
            p.setBrush(QColor("#fffaf0"))
            p.drawEllipse(q, rad, rad)
            a = self.t * .5
            p.setPen(QPen(QColor("#2a2f45"), 1.6))
            p.drawLine(q, QPointF(q.x() + math.sin(a) * rad * .8, q.y() - math.cos(a) * rad * .8))
            p.drawLine(q, QPointF(q.x() + math.sin(a / 12) * rad * .5, q.y() - math.cos(a / 12) * rad * .5))
        else:
            p.setPen(QPen(shade(c, .4), 1.5))
            p.setBrush(QColor("#fbf7ee") if r.cle == "candidatures" else QColor("#10202b"))
            p.drawPolygon(self.poly([(x0 + u, y0, 26), (x0 + u + 1.3, y0, 26), (x0 + u + 1.3, y0, 44), (x0 + u, y0, 44)]))
            p.setPen(QPen(QColor("#9d8cff") if r.cle == "candidatures" else QColor("#5ff0a0"), 1.6))
            pts = [28, 34, 31, 40, 36]
            for i in range(4):
                p.drawLine(self.P(x0 + u + .15 + i * .27, y0, pts[i]), self.P(x0 + u + .15 + (i + 1) * .27, y0, pts[i + 1]))
        # plinthes
        p.setPen(Qt.NoPen)
        p.setBrush(shade(c, .5))
        p.drawPolygon(self.poly([(x0, y0, 0), (x0 + W, y0, 0), (x0 + W, y0, 3), (x0, y0, 3)]))
        p.drawPolygon(self.poly([(x0, y0, 0), (x0, y0 + H, 0), (x0, y0 + H, 3), (x0, y0, 3)]))

    def salle(self, p, r):
        x0, y0, x1, y1, c, hv = r.x, r.y, r.x + r.w, r.y + r.h, r.color, r.hv
        # sol
        g = QLinearGradient(self.P(x0, y0), self.P(x1, y1))
        g.setColorAt(0, mix(c, QColor("#fff7e6"), .72 - .2 * hv))
        g.setColorAt(1, mix(c, QColor("#fff7e6"), .5 - .2 * hv))
        p.setPen(QPen(shade(c, .6), 1))
        p.setBrush(QBrush(g))
        p.drawPolygon(self.poly([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]))
        p.setPen(QPen(QColor(0, 0, 0, 22), 1))
        for i in range(1, int(r.w)):
            p.drawLine(self.P(x0 + i, y0), self.P(x0 + i, y1))
        for j in range(1, int(r.h)):
            p.drawLine(self.P(x0, y0 + j), self.P(x1, y0 + j))
        # murs
        gw = QLinearGradient(self.P(x0, y0, WALL), self.P(x0, y0, 0))
        gw.setColorAt(0, shade(c, 1.05 + .15 * hv))
        gw.setColorAt(1, shade(c, .88 + .15 * hv))
        p.setPen(QPen(shade(c, .5), 1))
        p.setBrush(QBrush(gw))
        p.drawPolygon(self.poly([(x0, y0, 0), (x1, y0, 0), (x1, y0, WALL), (x0, y0, WALL)]))
        gl = QLinearGradient(self.P(x0, y0, WALL), self.P(x0, y0, 0))
        gl.setColorAt(0, shade(c, .84 + .15 * hv))
        gl.setColorAt(1, shade(c, .7 + .15 * hv))
        p.setBrush(QBrush(gl))
        p.drawPolygon(self.poly([(x0, y0, 0), (x0, y1, 0), (x0, y1, WALL), (x0, y0, WALL)]))
        p.setPen(QPen(alpha(QColor("white"), 120), 1.6))
        p.drawLine(self.P(x0, y0, WALL), self.P(x1, y0, WALL))
        p.drawLine(self.P(x0, y0, WALL), self.P(x0, y1, WALL))
        self.d_decor_mur(p, r)
        # tapis (au sol, avant les meubles)
        items = []
        for it in DECOR[r.cle]:
            g_ = it[0]
            if g_ == "tapis":
                self.d_tapis(p, x0 + it[1], y0 + it[2], *it[3:])
            else:
                u, v = it[1], it[2]
                items.append((x0 + u + y0 + v, g_, it))
        for k, (_, nom, sx, sy) in r.st.items():
            items.append((sx + sy, "bureau", k))
            items.append((sx + sy + .55, "chaise", k))
        items.append((r.pos.x() + r.pos.y() + .02, "perso", None))
        for _, genre, it in sorted(items, key=lambda i: i[0]):
            if genre == "bureau":
                self.d_bureau(p, r, it)
            elif genre == "chaise":
                self.d_chaise(p, r, it)
            elif genre == "perso":
                self.d_perso(p, r)
            else:
                u, v = it[1], it[2]
                f = getattr(self, "d_" + genre)
                f(p, x0 + u, y0 + v, *it[3:])
        # surbrillance au survol (halo pulsé)
        if hv > .02:
            pulse = .75 + .25 * math.sin(self.t * 4)
            p.setPen(QPen(QColor(255, 255, 255, int(235 * hv * pulse)), 3))
            p.setBrush(Qt.NoBrush)
            p.drawPolygon(self.hit(r))
        # voile quand un autre bureau est ouvert
        if self.focus is not r and self.fa > .01:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(58, 34, 98, int(165 * self.fa)))
            p.drawPolygon(self.hit(r))

    def etiquette(self, p, r):
        a = self.P(r.x + r.w / 2, r.y, WALL + 16)
        f = QFont("Segoe UI", 10, QFont.DemiBold)
        f.setPixelSize(max(12, int(15 * max(self.sc, .85))))
        p.setFont(f)
        txt = f"{r.cfg['emoji']}  {r.cfg['titre']}"
        w, h = QFontMetrics(f).horizontalAdvance(txt) + 30, f.pixelSize() + 16
        lift = 4 * r.hv
        box = QRectF(a.x() - w / 2, a.y() - h - lift, w, h)
        p.setPen(QPen(QColor(255, 255, 255, 235), 2))
        p.setBrush(shade(r.color, .66 + .2 * r.hv))
        p.drawRoundedRect(box, h / 2, h / 2)
        p.setPen(QColor("white"))
        p.drawText(box, Qt.AlignCenter, txt)
        if r.pending:
            q = QPointF(box.right() - 4, box.top() - 2)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#ff5d73"))
            p.drawEllipse(q, 10, 10)
            p.setPen(QColor("white"))
            p.setFont(QFont("Segoe UI", 11, QFont.Bold))
            p.drawText(QRectF(q.x() - 10, q.y() - 10, 20, 20), Qt.AlignCenter, "!")
        if r.hv > .05:
            al = min(1, r.hv * 1.3)
            bw, bh = 270, 76
            pop = .88 + .12 * al
            bx = max(8, min(self.width() - bw - 8, a.x() - bw / 2))
            by = max(8, box.top() - bh - 16)
            p.save()
            ctr = QPointF(bx + bw / 2, by + bh)
            p.translate(ctr)
            p.scale(pop, pop)
            p.translate(-ctr)
            p.setOpacity(al)
            p.setPen(QPen(QColor(255, 255, 255, 235), 2))
            p.setBrush(QColor(24, 26, 42, 240))
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 14, 14)
            tx = min(max(a.x(), bx + 20), bx + bw - 20)
            p.drawPolygon(QPolygonF([QPointF(tx - 8, by + bh - 1), QPointF(tx + 8, by + bh - 1), QPointF(tx, by + bh + 10)]))
            p.setPen(Qt.NoPen)
            p.drawRect(QRectF(tx - 7, by + bh - 3, 14, 4))
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(QColor(236, 239, 252))
            p.drawText(QRectF(bx + 14, by + 8, bw - 28, bh - 16), Qt.TextWordWrap | Qt.AlignVCenter,
                       r.info[:int(r.typed)] + ("▍" if r.typed < len(r.info) else ""))
            p.restore()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        self.prep()
        self.ciel(p)
        p.translate(0, self.bob)
        self.ile(p)
        elements = [(r.x + r.y + (r.w + r.h) / 2, "salle", r) for r in self.rooms]
        elements += [(x + y, g, (x, y)) for g, x, y in self.deco]
        for _, genre, o in sorted(elements, key=lambda e: e[0]):
            if genre == "salle":
                self.salle(p, o)
            else:
                self.item_deco(p, genre, *o)
        # lucioles
        p.setPen(Qt.NoPen)
        for x, y, z, s in self.motes:
            a = math.sin(z / 60 * 3.14159)
            q = self.P(x, y, z)
            self.glow(p, q, 7 * max(.7, self.sc), QColor("#fff2b0"), 150 * a * s)
        # étiquettes (s'effacent pendant le zoom)
        if self.fa < .98:
            p.setOpacity(1 - ease(self.fa * 1.3))
            for r in sorted(self.rooms, key=lambda r: r.x + r.y):
                self.etiquette(p, r)
            p.setOpacity(1)
        p.translate(0, -self.bob)
        # vignette
        W, H = self.width(), self.height()
        v = QRadialGradient(QPointF(W / 2, H / 2), max(W, H) * .75)
        v.setColorAt(.55, QColor(20, 10, 40, 0))
        v.setColorAt(1, QColor(20, 10, 40, int(60 + 80 * self.fa)))
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(v))
        p.drawRect(self.rect())
        if self.fa < .5:
            p.setOpacity(1 - self.fa * 2)
            if self.statut_ok is False:
                f = QFont("Segoe UI", 10)
                p.setFont(f)
                fm = QFontMetrics(f)
                txt = fm.elidedText(self.statut_txt, Qt.ElideRight, W - 260)
                col = {True: "#5be07c", False: "#ff6b7d", None: "#ffd479"}[self.statut_ok]
                box = QRectF(16, H - 46, fm.horizontalAdvance(txt) + 44, 32)
                p.setPen(QPen(QColor(255, 255, 255, 90), 1))
                p.setBrush(QColor(20, 16, 40, 170))
                p.drawRoundedRect(box, 16, 16)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(col))
                p.drawEllipse(QPointF(box.left() + 17, box.center().y()), 5, 5)
                p.setPen(QColor(240, 242, 252))
                p.drawText(QRectF(box.left() + 30, box.top(), box.width() - 36, box.height()), Qt.AlignVCenter | Qt.AlignLeft, txt)
                p.setPen(QColor(255, 255, 255, 240))
            p.setPen(QColor(255, 255, 255, 240))
            p.setFont(QFont("Segoe UI", 15, QFont.DemiBold))
            p.drawText(QRectF(0, 14, W, 40), Qt.AlignCenter, "Survole un bureau, clique pour entrer")


class Preparation(QDialog):
    """Au premier lancement : met en route le moteur local (Ollama) et télécharge le modèle, sans rien demander."""
    pret = Signal()
    maj = Signal(str, int, bool)        # texte, pourcentage (-1 = inconnu), proposer le téléchargement d'Ollama

    def __init__(self):
        super().__init__()
        self.setWindowTitle("Mon agent IA – préparation")
        self.setMinimumWidth(520)
        self.modele, self.fini, self.gemini, self.stop = "", False, False, False
        self.txt = QLabel("Démarrage du moteur IA local…")
        self.txt.setWordWrap(True)
        self.barre = QProgressBar()
        self.barre.setRange(0, 0)
        self.bt_dl = QPushButton("1. Télécharger Ollama (gratuit)")
        self.bt_dl.hide()
        self.bt_dl.clicked.connect(lambda: QDesktopServices.openUrl(QUrl("https://ollama.com/download/windows")))
        bt_g = QPushButton("Utiliser Gemini à la place")
        bt_g.clicked.connect(self.vers_gemini)
        lay = QVBoxLayout(self)
        lay.addWidget(self.txt)
        lay.addWidget(self.barre)
        lay.addWidget(self.bt_dl)
        lay.addWidget(bt_g)
        self.maj.connect(self.on_maj)
        self.pret.connect(self.accept)
        threading.Thread(target=self.travail, daemon=True).start()

    def vers_gemini(self):
        self.stop, self.gemini = True, True
        self.reject()

    def closeEvent(self, e):
        self.stop = True
        super().closeEvent(e)

    def on_maj(self, texte, pct, install):
        self.txt.setText(texte)
        self.bt_dl.setVisible(install)
        if pct < 0:
            self.barre.setRange(0, 0)
        else:
            self.barre.setRange(0, 100)
            self.barre.setValue(pct)

    def travail(self):
        try:
            dossier = local_llm.dossier_modeles()
            if dossier or not local_llm.ollama_ok():
                # on (re)lance Ollama nous-mêmes pour lui imposer le dossier des modèles (disque D, pas C)
                if os.path.exists(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Ollama", "ollama.exe")):
                    self.maj.emit("Démarrage du moteur IA local…", -1, False)
                    local_llm.arreter_ollama()
                    local_llm.demarrer_ollama(dossier)
            if not local_llm.ollama_ok():
                debut = time.time()
                while not local_llm.ollama_ok() and not self.stop:
                    if time.time() - debut > 8:
                        self.maj.emit("Le moteur IA local (Ollama) n'est pas installé.\n\n"
                                      "Installe-le une seule fois : clique sur le bouton, lance le fichier téléchargé, "
                                      "puis laisse cette fenêtre ouverte. Elle continue toute seule.", -1, True)
                    time.sleep(2)
                if dossier and not self.stop:
                    local_llm.arreter_ollama()
                    local_llm.demarrer_ollama(dossier)
                    time.sleep(3)
            if self.stop:
                return
            self.modele = local_llm.choisir_modele(agents.modele_local())
            if not self.modele:
                cible = local_llm.modele_recommande()
                libre = local_llm.place_libre_go(dossier)
                if libre < 8:
                    raise RuntimeError(f"Pas assez de place ({libre:.1f} Go libres sur {dossier or 'C:'}) : "
                                       "il faut environ 8 Go. Libère de la place puis relance.")
                self.maj.emit(f"Téléchargement du modèle {cible} (une seule fois, quelques Go)…", 0, False)
                local_llm.telecharger(cible, lambda s, p: None if self.stop else self.maj.emit(
                    f"Téléchargement du modèle {cible} : {p}%" if p >= 0 else s, p, False))
                self.modele = local_llm.choisir_modele(cible) or cible
            agents.set_moteur("local", self.modele)
            self.fini = True
            self.pret.emit()
        except Exception as e:
            log_erreur()
            self.maj.emit(f"Erreur : {e}\n\nTu peux réessayer en relançant l'application.", -1, False)


def lettre_en_pdf(texte, chemin):
    """Met en page une lettre (texte brut) en PDF A4 sur UNE seule page : la taille du texte et les marges
    diminuent progressivement jusqu'à ce que tout tienne. Aucune bibliothèque supplémentaire."""
    paragraphes = [p.strip() for p in re.split(r"\n\s*\n", texte.strip()) if p.strip()]
    reglages = [(11, 16, 135, 25, 22), (10.5, 13, 128, 22, 18), (10, 11, 122, 20, 16), (9.5, 9, 118, 18, 14),
                (9, 7, 114, 16, 12), (8.5, 6, 110, 15, 10)]
    for taille, espace, interligne, mlat, mhaut in reglages:
        corps = []
        for i, p in enumerate(paragraphes):
            h = html.escape(p).replace("\n", "<br>")
            gras = "font-weight:600;" if i == 0 and p.lower().startswith("objet") else ""
            corps.append(f'<p align="justify" style="margin-top:0px; margin-bottom:{espace}px; '
                         f'line-height:{interligne}%; {gras}">{h}</p>')
        ecr = QPdfWriter(chemin)
        ecr.setPageSize(QPageSize(QPageSize.A4))
        ecr.setPageMargins(QMarginsF(mlat, mhaut, mlat, mhaut), QPageLayout.Millimeter)
        ecr.setTitle("Lettre de motivation")
        doc = QTextDocument()
        f = QFont("Calibri", 1)
        f.setPointSizeF(taille)
        f.setStyleHint(QFont.SansSerif)
        doc.setDefaultFont(f)
        doc.setHtml("".join(corps))
        doc.documentLayout().setPaintDevice(ecr)           # mise en page à la résolution du PDF, comme à l'impression
        doc.setPageSize(QSizeF(ecr.width(), ecr.height()))
        if doc.pageCount() <= 1 or taille == reglages[-1][0]:
            doc.print_(ecr)
            return doc.pageCount() <= 1
    return False                                  # vraiment trop long : la lettre déborde malgré tout


def chemin_icone():
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, "icon.png")


def main():
    if sys.platform == "win32":
        try:   # sans ça, Windows regroupe la fenêtre sous l'icône de Python dans la barre des tâches
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("baptiste.monagent.ia")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setWindowIcon(QIcon(chemin_icone()))
    app.setStyleSheet(STYLE)
    psutil.cpu_percent()
    if agents.moteur() == "local":
        dlg = Preparation()
        if dlg.exec() != QDialog.Accepted:
            if not dlg.gemini:
                sys.exit()
            agents.set_moteur("gemini")
        else:
            set_model(dlg.modele, durable=False)
            f = Campus(local_llm.LocalClient(), "")
            f.show()
            sys.exit(app.exec())
    cle = keyring.get_password("mon_agent", "gemini")
    if not cle:
        cle, ok = QInputDialog.getText(None, "Clé API Gemini", "Colle ta clé API Gemini :", QLineEdit.Password)
        if not ok or not cle.strip():
            sys.exit()
        cle = cle.strip()
        keyring.set_password("mon_agent", "gemini", cle)
    f = Campus(genai.Client(api_key=cle, http_options=gtypes.HttpOptions(timeout=30000)), cle)
    f.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
