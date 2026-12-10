# Mon agent IA

Application de bureau Windows : un **campus isométrique** où chaque bureau est un agent IA personnel.
Survole un bureau pour voir ce que fait l'agent, clique pour zoomer et lui parler.

![Le campus](docs/campus.png)

## Les trois agents

| Agent | Ce qu'il fait |
|---|---|
| 📬 **Mails** | Rédige des mails (adresse, objet, thème : l'IA écrit le texte), trie et résume la boîte Gmail. Confirmation obligatoire avant tout envoi. |
| 🖥️ **Analyse du PC** | Diagnostic en **lecture seule** : état du système, processus gourmands, ports ouverts, programmes au démarrage. |
| 🗂️ **Candidatures** | Lettres de motivation (export PDF 1 page ou copie du texte), suivi des candidatures, relances par mail, analyse d'offres. |

## Points techniques

- **Python + PySide6** : rendu isométrique entièrement dessiné avec `QPainter`, caméra animée, petits personnages animés.
- **IA locale par défaut (Ollama)** : gratuite, sans limite de requêtes, sans clé, hors ligne. Les données restent sur le PC.
  Option **Gemini** (clé API) via `Ctrl + Maj + K`.
- **Appel d'outils** : les agents utilisent des fonctions Python (Gmail, système, base SQLite) appelées par le modèle.
- **Garde-fous** : confirmation avant envoi, accès Gmail via OAuth, aucune écriture sur le PC dans l'agent d'analyse,
  contrôle quand le modèle affirme avoir envoyé un mail sans l'avoir fait.
- **Robustesse** : bascule automatique entre modèles, gestion des quotas et des erreurs, réglages mémoire adaptés.

## Installation

1. Installer [Python](https://www.python.org/downloads/) et [Ollama](https://ollama.com/download).
2. Dans le dossier du projet :

```powershell
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
py main.py
```

Au premier lancement, l'appli télécharge un modèle local (quelques Go, une seule fois).

### Gmail (optionnel)

Crée ton propre client OAuth « application de bureau » dans Google Cloud (API Gmail activée),
télécharge `credentials.json` et place-le dans `C:\Users\<toi>\.mon_agent\`.
**Ne publie jamais** `credentials.json` ni `token.json`.

## Fichiers

- `main.py` : interface, animations, parcours des agents
- `agents.py` : agents, outils (Gmail, système, candidatures), mémoire
- `local_llm.py` : moteur IA local (Ollama)
- `diagnostic.py` : test des modèles Gemini disponibles

## Statut

Projet personnel en cours d'amélioration.
