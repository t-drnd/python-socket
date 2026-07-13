# Chat Socket Python

Serveur de chat TCP multi-clients (threads Python) avec pseudos, rôles, salons et messages privés.

## 1. Prérequis

- Python 3.10+
- Dépendances : `pip install -r requirements.txt` (python-dotenv)

## 2. Configuration

Copie `.env.example` en `.env` et renseigne un mot de passe admin :

```
cp .env.example .env
```

```
ADMIN_PASSWORD=ton_mot_de_passe_secret
# SERVER_HOST=127.0.0.1   (optionnel ; le serveur écoute sur 0.0.0.0 par défaut, mets une IP LAN ici pour t'y connecter depuis une autre machine)
# SERVER_PORT=5050        (optionnel)
```

`ADMIN_PASSWORD` est un secret partagé : n'importe quel client qui le fournit à la connexion devient **admin** pour ce pseudo (tant que le serveur tourne). Tous les autres se connectent en simple `user`. Ne partage pas ce mot de passe, et ne commit jamais le `.env` (déjà ignoré par `.gitignore`).

## 3. Lancer le serveur

```
python3 server.py
```

Le serveur écoute sur `SERVER_HOST:SERVER_PORT` (`0.0.0.0` par défaut, donc accessible en local ET depuis le réseau) et affiche les connexions/déconnexions dans le terminal. Il n'y a plus de comptes persistants : pseudos, rôles et bannissements ne vivent qu'en mémoire, le temps que le serveur tourne.

## 4. Lancer un client

Deux façons de se connecter, au choix (elles parlent au même serveur et peuvent être mélangées) :

### Client terminal

```
python3 client.py
```

Demande un pseudo (3-20 caractères : lettres, chiffres, `_`) et, en option, un mot de passe admin (laisse vide si tu n'es pas admin). Pas de mot de passe requis pour se connecter normalement, juste un pseudo pas déjà pris par quelqu'un de connecté.

### Client graphique (Tkinter)

```
python3 gui_client.py
```

Une fenêtre s'ouvre : renseigne ton pseudo (et le mot de passe admin si besoin) puis clique sur « Se connecter ». Une fois dans le chat :
- **Colonne de gauche** : liste des salons (clic pour rejoindre, bouton pour en créer un) et liste des utilisateurs du salon courant.
- **Centre** : fil de discussion et champ de saisie. Le menu déroulant à gauche du champ choisit le destinataire — laisse-le sur « 🌐 Salon » pour parler à tout le monde, ou sélectionne un pseudo (en cliquant dessus dans la liste des utilisateurs, ou directement dans le menu) pour lui envoyer un message privé.
- **Colonne de droite** : liste des commandes disponibles selon ton rôle ; cliquer dessus pré-remplit le champ de saisie.

Dans les deux cas, tu arrives dans le salon `general` et peux discuter avec tout le monde qui s'y trouve.

## 5. Commandes disponibles

Tape `/help` en jeu pour retrouver cette liste.

### Tout le monde

| Commande | Effet |
|---|---|
| `<texte>` (sans `/`) | envoie un message dans ton salon actuel |
| `/nick <nom>` | change ton pseudo (garde ton rôle, tant que le nouveau pseudo est libre) |
| `/msg <user> <texte>` | message privé, reçu même si l'autre est dans un autre salon |
| `/time` | affiche l'heure du serveur |
| `/ping` | mesure l'aller-retour (latence) avec le serveur |
| `/clear` | efface ton terminal (purement local, rien n'est envoyé au serveur) |
| `/rooms` | liste les salons existants et leur nombre de membres |
| `/users` | liste les utilisateurs présents dans ton salon actuel |
| `/create <salon>` | crée un nouveau salon |
| `/join <salon>` | rejoint un salon existant |
| `/leave` | revient au salon `general` |
| `/quit` | se déconnecte proprement |

### Modérateur et plus

| Commande | Effet |
|---|---|
| `/kick <user>` | déconnecte un utilisateur (il peut se reconnecter) |
| `/mute <user> [secondes]` | empêche d'écrire (durée illimitée si omise) |
| `/unmute <user>` | annule le mute |

### Admin uniquement

| Commande | Effet |
|---|---|
| `/ban <user>` / `/unban <user>` | bannit/débannit un pseudo (bloque la connexion tant que banni, et tant que le serveur tourne) |
| `/setmodo <user>` / `/remmodo <user>` | promeut/rétrograde modérateur |
| `/setadmin <user>` / `/remadmin <user>` | promeut/rétrograde admin |

Règle commune à toutes ces commandes : on ne peut jamais agir sur quelqu'un d'un rôle égal ou supérieur au sien (un modérateur ne peut pas kick un admin, un admin ne peut pas se bannir lui-même, etc.).

## 6. Fonctionnement interne

### Architecture

- **Threads** : le serveur accepte les connexions dans une boucle et lance un thread par client (`server.py:handle_client`). Un thread séparé (« reaper ») déconnecte les clients inactifs. Côté client (terminal ou graphique), un thread lit en continu ce qu'envoie le serveur pendant que le thread principal gère la saisie (clavier ou interface Tkinter) — c'est ce qui permet de recevoir un message privé ou une notification pendant que tu écris.
- **Protocole** : chaque message échangé est un objet JSON suivi d'un `\n` (voir `protocol.py`). Ça évite d'avoir à parser des chaînes de caractères à la main et gère proprement les commandes, messages privés, etc.
- **État partagé** (`state.py`) : la liste des clients connectés, des salons, des rôles et des bannissements vit en mémoire, protégée par un verrou (`threading.Lock`) pour éviter les accès concurrents incohérents entre threads. Tout est réinitialisé à chaque redémarrage du serveur — il n'y a pas de fichier de comptes.
- **Commandes** (`commands.py`) : un dispatcher associe chaque `/commande` à une fonction, avec vérification du rôle avant exécution.

### Fichiers

```
protocol.py    framing JSON partagé serveur/client
state.py       sessions clients + salons + rôles + bannissements (mémoire, thread-safe)
commands.py    dispatch des commandes + permissions par rôle
server.py      boucle d'acceptation, thread par client, timeout, anti-flood
client.py      client terminal : connexion, thread de lecture + saisie clavier
gui_client.py  client graphique Tkinter : même protocole, fenêtre avec salons/utilisateurs/commandes
.env           ADMIN_PASSWORD, config hôte/port (ignoré par git)
```

### Sécurité (« cybersécu »)

- Plus de mots de passe utilisateur à protéger : seul `ADMIN_PASSWORD` est un secret, jamais stocké en clair sur disque (uniquement dans `.env`, ignoré par git) ni loggé.
- Aucune donnée n'est désérialisée avec `eval`/`exec`/`pickle` : uniquement du JSON.
- Longueur de message limitée et caractères de contrôle filtrés (anti-injection basique).
- Limitation de débit (rate limiting) : un client qui envoie trop de messages en peu de temps reçoit un avertissement, puis est déconnecté en cas de flood répété.
- Un client qui plante ou se déconnecte brutalement (exception réseau) est proprement retiré de l'état partagé sans affecter les autres clients ni le serveur.
- Les messages d'erreur envoyés aux clients restent génériques (pas de détails internes/stack traces).

## 7. Résilience

Chaque thread client est isolé dans un `try/except` : une déconnexion, une erreur réseau ou un message mal formé ne fait tomber que ce client, jamais le serveur ni les autres utilisateurs.
