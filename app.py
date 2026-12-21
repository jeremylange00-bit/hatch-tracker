"""
1337 Tracker – zeigt eure Hatches live, schickt Windows-Benachrichtigungen
und trackt deinen Pet-Index. Daten kommen von der API von powerfulstudio.xyz.

Start:   py app.py        (oder die fertige HatchTracker.exe)
Daten:   %APPDATA%\\HatchTracker   (Einstellungen, Hatch-Verlauf, Zwischenspeicher)
"""
import json
import math
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta, timezone

# 8.2: Nach einem Auto-Update erbt die neue exe manchmal Zertifikat-Pfade (SSL_CERT_FILE ...) aus dem schon gelöschten
# Temp-Ordner der alten exe -> jede HTTPS-Anfrage scheitert mit URLError. Kaputte Pfade hier sofort entfernen.
def _zertifikate_reparieren():
    meipass = getattr(sys, "_MEIPASS", "")
    for k in ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
        v = os.environ.get(k)
        if v and (not os.path.exists(v) or ("_MEI" in v and meipass and not v.startswith(meipass))):
            del os.environ[k]
    eigen = os.path.join(meipass, "certifi", "cacert.pem") if meipass else ""
    if eigen and os.path.exists(eigen) and "SSL_CERT_FILE" not in os.environ:
        os.environ["SSL_CERT_FILE"] = eigen
_zertifikate_reparieren()


# 8.4: Manchen Windows-PCs fehlen Stammzertifikate im Windows-Speicher (Browser laden sie bei Bedarf nach, Python nicht)
# -> "unable to get issuer certificate". Darum: Windows-Zertifikate UND die mitgelieferte certifi-Liste zusammen verwenden.
import ssl


def _https_kontext(*args, **kwargs):
    kontext = ssl.create_default_context(*args, **kwargs)   # Windows-Speicher (inkl. Virenscanner-Zertifikate)
    try:
        import certifi
        kontext.load_verify_locations(certifi.where())
    except Exception:
        pass
    return kontext


ssl._create_default_https_context = _https_kontext

VERSION = "10.41.31"   # bei jedem Update erhöhen (z.B. 1.1), sonst merkt das Auto-Update nichts

# ---- Auto-Update über GitHub ----
# Hier dein GitHub-Repo eintragen, z.B. "deinname/hatch-tracker". Leer = kein Auto-Update.
# Neue Version veröffentlichen: VERSION erhöhen, exe bauen, auf GitHub ein Release mit dem Tag
# "v1.1" anlegen und die HatchTracker.exe dort hochladen. Alle Programme finden es dann von selbst.
UPDATE_REPO = "jeremylange00-bit/hatch-tracker"
UPDATE_INTERVALL = 10 * 60   # 10.19: alle 10 Minuten nach Updates schauen (vorher 6 Stunden)
# Rangliste: der Discord-Bot schreibt sie in ein öffentliches GitHub-Gist dieses Accounts.
DATEN_BESITZER = UPDATE_REPO.split("/")[0] if UPDATE_REPO else ""
RANGLISTE_INTERVALL = 120
BELOHNUNG_ERLAUBT = [3207312200]   # nur diese Roblox-IDs dürfen Belohnungen festlegen (Itz_0xy)
SYNC_INTERVALL = 60                # so oft gleichen die Tracker die Wochen-Hatches über das Gist ab
GIST_DATEI = "1337_woche.json"
SPIELE_TEILE = ("bingo", "rangliste", "rad", "advent", "admin", "blackjack", "battle", "crash", "schiffe", "turm")   # Teile von spiele.json im Gist
# Egg Battles: Ereignisse {"<id>": [raum, typ, uid, daten, zeit]}. Der Ablauf wird daraus in der Oberfläche berechnet.
BATTLE_TYPEN = ("erstellt", "beitritt", "abbruch", "bereit", "bot")
CRASH_TYPEN = ("einsatz", "cashout")
TURM_TYPEN = ("erstellt", "beitritt", "abbruch", "start", "wahl", "kauf", "bereit")   # Pet-Kampf (Turmverteidigung)
SCHIFFE_TYPEN = ("erstellt", "beitritt", "abbruch", "flotte", "schuss", "aufgabe", "zeitsieg")   # Schiffe versenken   # Crash: Einsatz für eine Runde / Auszahlen während des Flugs

# Blackjack: Gewinn 1:1, Blackjack 3:2, Unentschieden = Einsatz zurück. Dealer zieht bis 17 (auch bei weicher 17).
# Verdoppeln mit den ersten zwei Karten, kein Teilen. 6 Kartendecks, jede Runde neu gemischt.
BJ_ARTEN = ("einsatz", "verdoppeln", "blackjack", "gewinn", "push", "verloren")

# Adventskalender: Free Spins pro Türchen (1. bis 24. Dezember). Ein Free Spin = 1 Ticket Einsatz, der nichts kostet.
# Zusammen 66 Free Spins, Nikolaus (6.) und Heiligabend (24.) gibt es extra viele.
ADVENT_SPINS = {1: 2, 2: 1, 3: 3, 4: 2, 5: 1, 6: 5, 7: 2, 8: 3, 9: 1, 10: 2, 11: 4, 12: 2,
                13: 3, 14: 1, 15: 2, 16: 3, 17: 2, 18: 4, 19: 1, 20: 3, 21: 2, 22: 3, 23: 4, 24: 10}

# Glücksräder: jedes Feld ist gleich groß, also gleich wahrscheinlich. Im Schnitt verliert man Tickets (reines Glück).
#   Bronze: Erwartungswert ~0,79   Silber: ~0,75   Gold: ~0,84 (fast immer x0, aber x15 möglich)
GLUECKSRAEDER = {
    "bronze": {"name": "Bronze-Rad", "jackpot": 3,
               "felder": [0, 1, 0.5, 2, 0, 0.5, 1, 0, 3, 0.5, 0, 1]},
    "silber": {"name": "Silber-Rad", "jackpot": 5,
               "felder": [0, 0.5, 0, 1, 0, 2, 0, 0.5, 0, 0, 5, 0]},
    "gold":   {"name": "Gold-Rad", "jackpot": 15,
               "felder": [0, 0, 1, 0, 0, 0, 2, 0, 0, 0, 0, 15, 0, 0, 0, 0, 3, 0, 0, 0, 0, 0, 0, 0, 0]},
}     # Dateiname im Gist (daran erkennt der Tracker sein Gist)

# ===== Punktesystem der Rangliste (gleich wie früher im Discord-Bot) =====
PUNKTE_NORMAL = {"Normal": 1, "Golden": 2, "Toxic": 3, "Galaxy": 4}
PUNKTE_TABELLEN = {
    "ultimate": {"Normal": 500, "Golden": 1000, "Toxic": 1500, "Galaxy": 2000},
    "mysterious": {"Normal": 100, "Golden": 200, "Toxic": 300, "Galaxy": 500},
    "supreme": {"Normal": 25, "Golden": 50, "Toxic": 100, "Galaxy": 200},
    "divine": {"Normal": 5, "Golden": 10, "Toxic": 15, "Galaxy": 20},
}
NICHT_GEWERTET = {"exclusive", "eternal"}
PETS_OHNE_PUNKTE = {"the admin"}   # zu leicht zu bekommen – zählt nicht für die Rangliste
SHINY_FAKTOR = 2
# 10.26: Supremes und Ultimates mit Prozentwert bringen mehr Punkte, je höher der Prozentwert der Pet-Art ist:
# Punkte × Prozent ÷ Bezugswert (Supreme 100 %, Ultimate 400 %) – ein 200%-Supreme bringt also doppelt so viel wie ein 100%-Supreme.
PROZENT_BEZUG = {"supreme": 100, "ultimate": 400}
SYSTEM_REIHENFOLGE = ["ultimate", "mysterious", "supreme", "divine", "secret"]
RESET_WOCHENTAG, RESET_STUNDE, RESET_MINUTE = 4, 19, 59   # Freitag 19:59 (Uhrzeit des PCs)   # so oft wird nachgeschaut (zusätzlich bei jedem Start)
BASIS = "https://public-api.powerfulstudio.xyz/rcu/v1"
TOKEN_SEITE = "https://rcu.powerfulstudio.xyz"
DATEN_ORDNER = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "HatchTracker")

FEED_INTERVALL = 10          # Sekunden zwischen Abfragen des Hatch-Feeds
INDEX_INTERVALL = 300        # Sekunden zwischen Abfragen des Index
PETS_NEU_LADEN = 1800        # Sekunden, nach denen die Pet-Liste neu geladen wird
MAX_VERLAUF = 500            # so viele eigene Hatches werden gespeichert

# Werte wie im Spiel (gleich wie im Discord-Bot)
WERT_TIER_FAKTOR = {1: 1, 2: 2, 3: 4, 4: 8, 5: 16}
WERT_SHINY_FAKTOR = 1.5
PROZENT_TIER_FAKTOR = {1: 1, 2: 1.1, 3: 1.25, 4: 1.5}
PROZENT_SHINY_FAKTOR = 1.25
# Belohnungs-Pets, deren % bei jedem anders ist (die API kennt sie nicht): Roblox-ID -> {Pet: %}
PERSOENLICHE_WERTE = {
    3207312200: {"Clan Tutel": 166, "Space Tutel": 270, "Powerful Tutel": 273, "The Egg": 275, "Quest Tutel": 120},  # Itz_0xy
    4425374515: {"Clan Tutel": 185, "Space Tutel": 270, "Powerful Tutel": 142, "The Egg": 275, "Quest Tutel": 120,
                 "Chocolate Tutel": 170},  # carhifi
    9614286542: {"Clan Tutel": 151, "Space Tutel": 265, "Powerful Tutel": 287, "The Egg": 225, "Santa Tutel": 182,
                 "Quest Tutel": 120},  # ShishaMaschine
}
TIER_NAMEN = {1: "Normal", 2: "Golden", 3: "Toxic", 4: "Galaxy", 5: "Rainbow"}
SUFFIXE = [(10.0 ** (36 + 3 * i), k) for i, k in reversed(list(enumerate(
    ["Ud", "DD", "tdD", "qdD", "QnD", "sxD", "SpD", "OcD", "NvD", "Vgn", "UVg", "DVg", "TVg", "qtV", "QnV",
     "SeV", "SPG", "OVG", "NVG", "TGN", "UTG", "DTG", "tsTG", "qtTG", "QnTG", "ssTG", "SpTG", "OcTG", "NoTG", "QdDR"])))] + [
    (1e33, "De"), (1e30, "No"), (1e27, "Oc"), (1e24, "Sp"), (1e21, "Sx"), (1e18, "Qi"),
    (1e15, "Qa"), (1e12, "T"), (1e9, "B"), (1e6, "M"), (1e3, "K")]

STANDARD_CONFIG = {
    "user_id": None, "name": "", "anzeige": "", "avatar": None, "token": "", "alle_melden": False,
    "github_token": "", "teams_stapeln": False, "bewegung": True,
    "benachrichtigen": ["ultimate", "mysterious", "supreme", "exclusive", "divine", "secret"],
    "index_benachrichtigen": True, "ton": True,
    "spiele": {},   # Merkzettel der Minispiele (z.B. welches Bingo schon gefeiert wurde)
}


# ---------------------------------------------------------------- Hilfen
def pfad(name):
    os.makedirs(DATEN_ORDNER, exist_ok=True)
    return os.path.join(DATEN_ORDNER, name)


def lade_json(name, standard):
    try:
        with open(pfad(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return standard


def speichere_json(name, daten):
    tmp = pfad(name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(daten, f, ensure_ascii=False)
    os.replace(tmp, pfad(name))


class ApiFehler(Exception):
    def __init__(self, status, text="", warte=None):
        super().__init__(f"HTTP {status} {text}".strip())
        self.status = status
        self.warte = warte


def fehler_kurz(e):   # 8.3: genauer Grund statt nur "URLError" (z.B. Zertifikat, Firewall, DNS, Zeitüberschreitung)
    grund = getattr(e, "reason", None) or e
    text = str(grund)
    t = text.lower()
    if "certificate" in t or "ssl" in t:
        hinweis = "Zertifikat/SSL – Virenscanner mit HTTPS-Prüfung?"
    elif "10013" in t or "zugriff" in t or "forbidden by its access" in t or "access permissions" in t:
        hinweis = "von Firewall/Virenscanner blockiert"
    elif "getaddrinfo" in t or "11001" in t or "11002" in t or "name or service" in t:
        hinweis = "DNS – Adresse nicht gefunden"
    elif "timed out" in t or "10060" in t or isinstance(grund, TimeoutError):
        hinweis = "Zeitüberschreitung"
    elif "10061" in t or "refused" in t or "proxy" in t:
        hinweis = "Verbindung abgelehnt/Proxy"
    else:
        hinweis = type(e).__name__
    return f"{hinweis}: {text[:120]}"


def http_json(url, token=None, daten=None, timeout=25, methode=None, kopf_extra=None):
    kopf = {"User-Agent": f"HatchTracker/{VERSION}", "Accept": "application/json"}
    if token:
        kopf["X-Access-Token"] = token
    if kopf_extra:
        kopf.update(kopf_extra)
    body = None
    if daten is not None:
        body = json.dumps(daten).encode("utf-8")
        kopf["Content-Type"] = "application/json"
    anfrage = urllib.request.Request(url, data=body, headers=kopf, method=methode)
    try:
        with urllib.request.urlopen(anfrage, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        warte = None
        if e.code == 429:
            try:
                warte = float(e.headers.get("Retry-After", 60))
            except (TypeError, ValueError):
                warte = 60.0
        raise ApiFehler(e.code, e.reason, warte)


def gross_zahl(n):
    for grenze, s in SUFFIXE:
        if n >= grenze:
            w = n / grenze
            t = f"{w:.1f}" if w >= 10 else f"{w:.2f}"
            return (t.rstrip("0").rstrip(".") if "." in t else t) + s
    t = f"{n:.2f}".rstrip("0").rstrip(".")
    return t or "0"


STATS_ZEILEN = [
    ("totalRebirths", "Rebirths", "zahl"), ("clicksPerTap", "Clicks per Tap", "zahl"), ("totalClicks", "Total Clicks", "zahl"),
    ("totalGems", "Gems", "zahl"), ("eggsOpened", "Eggs opened", "zahl"), ("exclusiveEggsOpened", "Exclusive Eggs", "ganz"),
    ("timePlayed", "Spielzeit", "zeit"), ("robuxSpent", "Robux spent", "ganz"), ("tradeTokensSpent", "Trade Tokens spent", "ganz"),
    ("auraRolls", "Aura Rolls", "zahl"), ("bestAuraRoll", "Best Aura Roll", "zahl"), ("dungeonBestStage", "Dungeon Stage", "ganz"),
    ("dungeonDamage", "Dungeon Damage", "zahl"), ("ancientWheelSpins", "Ancient Wheel Spins", "ganz"),
    ("ancientTicketsUsed", "Ancient Tickets", "zahl"), ("potionsUsed", "Potions used", "zahl"), ("chestsOpened", "Chests opened", "ganz"),
    ("fallingStarsCollected", "Falling Stars", "zahl"), ("fruitsCollected", "Fruits", "zahl"), ("treesDestroyed", "Trees destroyed", "zahl"),
    ("tapOrbsUsed", "Tap Orbs used", "ganz"), ("profileCreateTime", "Dabei seit", "datum"),
]


def stats_zeilen(st):
    """[(Schlüssel, Name, Rohwert, Text)] für die Profil-Übersicht."""
    zeilen = []
    for key, label, art in STATS_ZEILEN:
        v = st.get(key)
        if not isinstance(v, (int, float)) or isinstance(v, bool):
            continue
        if art == "zeit":
            text = f"{int(v) // 3600:,} h"
        elif art == "ganz":
            text = f"{int(v):,}"
        elif art == "datum":
            text = datetime.fromtimestamp(v / 1000, timezone.utc).strftime("%d.%m.%Y")
            v = -v   # früher dabei = "mehr"
        else:
            text = gross_zahl(v) if v >= 1000 else f"{v:,.0f}"
        zeilen.append([key, label, v, text])
    return zeilen


try:
    from sonder_bilder import SONDER_BILDER
except ImportError:
    SONDER_BILDER = {}


def slug(name):
    return name.lower().replace(" ", "")


def lade_konten():
    """Liest konten.json (Name, Roblox-ID, Token der Gruppe). Liegt sie neben der exe, wird sie
    einmal nach %APPDATA%\\HatchTracker kopiert, damit sie auch nach Updates da ist."""
    ordner = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
    neben = os.path.join(ordner, "konten.json")
    if os.path.exists(neben):
        try:
            with open(neben, encoding="utf-8") as f:
                daten = json.load(f)
            speichere_json("konten.json", daten)
        except Exception:
            traceback.print_exc()
    daten = lade_json("konten.json", {})
    konten = []
    for k in daten.get("konten") or []:
        try:
            konten.append({"id": int(k["id"]), "name": str(k.get("name") or k["id"]), "token": str(k.get("token") or "")})
        except Exception:
            pass
    alts = {}
    for a in daten.get("alts") or []:
        try:
            alts[int(a["id"])] = int(a["main"])
        except Exception:
            pass
    return konten, alts, str(daten.get("github_token") or "")


def lade_firebase():
    """Firebase-Zugang aus konten.json: "firebase_url" und "firebase_secret" (Datenbank-Secret)."""
    daten = lade_json("konten.json", {})
    url = str(daten.get("firebase_url") or "").strip().rstrip("/")
    geheim = str(daten.get("firebase_secret") or "").strip()
    return (url, geheim) if url.startswith("https://") and geheim else (None, None)


# ---------------------------------------------------------------- Kern
class Tracker:
    def __init__(self):
        self.lock = threading.RLock()
        self.config = {**STANDARD_CONFIG, **lade_json("einstellungen.json", {})}
        self.konten, self.alts, self.gh_gruppe = lade_konten()  # Accounts, Alt-Accounts, GitHub-Token der Gruppe
        self.fb_url, self.fb_geheim = lade_firebase()           # Firebase für Spiele/Tickets (live), sonst GitHub
        self.profile = lade_json("profile.json", {})           # "uid" -> {"name", "anzeige", "avatar"}
        verlauf = lade_json("hatches.json", {})
        if isinstance(verlauf, list):                          # alte Version: nur ein Account
            verlauf = {str(self.config.get("user_id")): verlauf} if self.config.get("user_id") else {}
        self.verlauf = verlauf                                 # "uid" -> Hatches, neueste zuerst
        self.pets = lade_json("pets_cache.json", {})
        self.bilder = lade_json("bilder_cache.json", {})       # Asset-ID -> Bild-URL
        self.index = set(lade_json("index.json", []))
        self.index_neu = lade_json("index_neu.json", [])       # zuletzt neu hinzugekommen
        self.index_zeit = None
        self.gesehen = set()
        self.feed_bereit = False
        self.status = {"feed": "startet ...", "feed_ok": None, "index": "", "pets": "", "fehler": ""}
        self.version = {"hatches": 1, "index": 1, "bilder": 1, "config": 1, "pets": 1, "spieler": 1}
        self.spieler = {}            # "uid" -> {"teams": {...}, "stats": {...}, "zeit": ...}
        self.belohnung = lade_json("belohnung_cache.json", {})
        self.gist_id = lade_json("gist.json", {}).get("id")
        self.manuell_reset = lade_json("reset_cache.json", {})   # {"zeit": ISO, "von": Name} – Reset per Knopf
        self.rangliste_status = ""
        self.woche = lade_json("woche_cache.json", [])      # Hatches der Woche von allen Trackern
        self.rangliste = {}                                  # wird aus self.woche berechnet
        self.sync_jetzt = threading.Event()
        self.version["rangliste"] = 1
        self.version["spiele"] = 1
        self.bj_spiele = {}   # laufende Blackjack-Hände (nur im Speicher)
        self.battle_schnell_bis = 0   # bis wann alle 3 s abgeglichen wird (Battle-Seite offen)
        self.sync_info = {}
        self.version["sync"] = 1
        self.fb_spiegel = {}            # was Firebase gerade hat
        self.fb_jetzt = threading.Event()
        self.fb_info = {"verbunden": False}
        self.zeit_offset = 0            # ms, die meine Uhr hinter der Serveruhr liegt
        self.spiele_hochgeladen = (None, 0)   # (Inhalt, Zeitpunkt) meines letzten Uploads
        self.sync_uploads = []                # Zeitpunkte der Uploads (für die Anzeige)
        self.spiele_sperre = threading.Lock()
        # Über das Gist mit allen geteilt (Schlüssel "<woche>@<ab>", ab = Zählbeginn in ms, ändert sich beim Reset-Knopf):
        #   bingo:     {"<uid>": Reihen}
        #   rangliste: {"<uid>": [Punkte, Hatches]}  -> Wochen-Verlauf der Rangliste und Tickets
        self.spiele_stand = lade_json("spiele_stand.json", {})
        for teil in SPIELE_TEILE:
            if not isinstance(self.spiele_stand.get(teil), dict):
                self.spiele_stand[teil] = {}
        self._sp_snap, self._sp_basis = None, 0   # zuletzt an die Oberfläche geschickter Spiele-Stand (für kleine Änderungs-Pakete)
        self._sp_speichern = threading.Event()
        threading.Thread(target=self._schleife_spiele_speichern, daemon=True).start()
        self.spieler_jetzt = threading.Event()
        self.pets_zeit = 0
        self.feed_pause_bis = 0
        self.api_pause_bis = 0
        self.bild_warteschlange = []
        self.index_jetzt = threading.Event()
        self.update = {"verfuegbar": False, "version": "", "notizen": "", "url": "", "status": "",
                       "fortschritt": 0, "laeuft": False, "geprueft": None}
        self.version["update"] = 1
        self.fenster = None

    # ------------------------------------------------ Hilfen
    def spiele_speichern_bald(self):
        """Spiele-Stand nicht bei jedem Klick komplett auf die Platte schreiben, sondern gebündelt im Hintergrund."""
        self._sp_speichern.set()

    def _schleife_spiele_speichern(self):
        while True:
            self._sp_speichern.wait()
            time.sleep(1.5)
            self._sp_speichern.clear()
            try:
                with self.lock:
                    text = json.dumps(self.spiele_stand)
                speichere_json("spiele_stand.json", json.loads(text))
            except Exception:
                traceback.print_exc()

    def spiele_paket(self, basis):
        """Nur die Änderungen seit dem letzten Paket (bei passender Basis), sonst alles. Muss unter self.lock laufen."""
        neu_snap = {}
        for teil, v in self.spiele_stand.items():
            neu_snap[teil] = dict(v) if teil == "turm" and isinstance(v, dict) else json.dumps(v, sort_keys=True)
        alt, delta = self._sp_snap, None
        if alt is not None and basis == self._sp_basis:
            delta = {}
            for teil, nv in neu_snap.items():
                av = alt.get(teil)
                if isinstance(nv, dict):
                    if not isinstance(av, dict):
                        delta[teil] = {"voll": json.loads(json.dumps(nv))}
                        continue
                    plus = {k: e for k, e in nv.items() if av.get(k) is not e}
                    weg = [k for k in av if k not in nv]
                    if plus or weg:
                        delta[teil] = {"plus": json.loads(json.dumps(plus)), "weg": weg}
                elif nv != av:
                    delta[teil] = {"voll": json.loads(nv)}
        self._sp_snap = neu_snap
        self._sp_basis += 1
        return delta

    def stoss(self, *teile):
        with self.lock:
            for t in teile:
                self.version[t] += 1
        if "spiele" in teile and getattr(self, "fb_jetzt", None):
            self.fb_jetzt.set()   # Firebase: Änderungen sofort hochladen

    def token(self):
        uid = self.config.get("user_id")
        for k in self.konten:
            if k["id"] == uid and k["token"]:
                return k["token"]
        return (self.config.get("token") or "").strip()

    def token_fuer(self, uid):
        for k in self.konten:
            if k["id"] == uid and k["token"]:
                return k["token"]
        if uid == self.config.get("user_id"):
            return (self.config.get("token") or "").strip()
        return ""

    def beobachtet(self):
        """Alle Accounts, deren Hatches angezeigt werden: die aus konten.json, sonst nur der eigene."""
        ids = [k["id"] for k in self.konten]
        uid = self.config.get("user_id")
        if uid and uid not in ids:
            ids.insert(0, uid)
        return ids

    def lade_profile(self):
        geaendert = False
        for uid in self.beobachtet():
            p = self.profile.get(str(uid)) or {}
            if p.get("avatar") and p.get("name") and p.get("koerper"):
                continue
            try:
                d = http_json(f"https://users.roblox.com/v1/users/{uid}")
                self.profile[str(uid)] = {"name": d["name"], "anzeige": d.get("displayName") or d["name"],
                                          "avatar": self.avatar_url(uid), "koerper": self.avatar_url(uid, "avatar")}
                geaendert = True
            except Exception:
                pass
        if geaendert:
            speichere_json("profile.json", self.profile)
            self.stoss("config")

    def rar(self, name):
        return ((self.pets.get(name) or {}).get("rarity") or "").lower()

    def wert(self, name, tier, shiny):
        m = (self.pets.get(name) or {}).get("multipliers") or {}
        prozent = m.get("percent")
        if prozent:
            f = PROZENT_TIER_FAKTOR.get(tier)
            if f is None:
                return ""
            if shiny:
                f *= PROZENT_SHINY_FAKTOR
            return f"{math.floor(prozent * f + 1e-9)}%"
        basis = m.get("base")
        f = WERT_TIER_FAKTOR.get(tier)
        if not basis or f is None:
            return ""
        if shiny:
            f *= WERT_SHINY_FAKTOR
        return gross_zahl(basis * f)

    def asset_id(self, name, tier=1):
        if name not in self.pets and name in SONDER_BILDER:
            return "sonder:" + name   # eigenes Bild (Belohnungs-Pets, die nicht in der API stehen)
        bilder = (self.pets.get(name) or {}).get("images") or []
        wahl = None
        if 1 <= tier <= len(bilder) and bilder[tier - 1]:
            wahl = bilder[tier - 1]
        else:
            wahl = next((b for b in bilder if b), None)
        return wahl.replace("rbxassetid://", "") if wahl else None

    def wuensche_bild(self, ids):
        with self.lock:
            for i in ids:
                if i and not i.startswith("sonder:") and i not in self.bilder and i not in self.bild_warteschlange:
                    self.bild_warteschlange.append(i)

    # ------------------------------------------------ Benachrichtigung
    def melde(self, titel, text):
        try:
            from plyer import notification
            icon = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icon.ico")
            notification.notify(title=titel, message=text[:250], app_name="1337 Tracker", timeout=8,
                                **({"app_icon": icon} if os.path.exists(icon) else {}))
        except Exception:
            print("Benachrichtigung nicht möglich:", titel, text)
        if self.config.get("ton"):
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass

    # ------------------------------------------------ Pet-Liste
    def lade_pets(self):
        for token in (self.token() or None, None):
            try:
                daten = http_json(f"{BASIS}/directories/pets", token)
                eintraege = daten.get("entries") or {}
                if eintraege:
                    with self.lock:
                        self.pets = eintraege
                        self.pets_zeit = time.time()
                        self.status["pets"] = f"{len(eintraege)} Pets"
                    speichere_json("pets_cache.json", eintraege)
                    self.wuensche_bild([self.asset_id(n) for n in eintraege])
                    self.stoss("pets", "index", "hatches")
                    return True
            except ApiFehler as e:
                if e.status == 429:
                    self.api_pause_bis = time.time() + (e.warte or 60)
                self.status["pets"] = f"Pet-Liste: Fehler {e.status}"
            except Exception as e:
                self.status["pets"] = f"Pet-Liste: {e}"
        self.pets_zeit = time.time() - PETS_NEU_LADEN + 60   # in 1 Minute nochmal
        return False

    # ------------------------------------------------ Feed
    def feed_runde(self):
        if time.time() < self.feed_pause_bis:
            return
        try:
            daten = http_json(f"{BASIS}/pet-hatches")
        except ApiFehler as e:
            if e.status == 429:
                self.feed_pause_bis = time.time() + (e.warte or 60)
                self.status["feed"] = f"API-Limit, Pause {int(e.warte or 60)} s"
            else:
                self.status["feed"] = f"Fehler {e.status}"
            return
        except Exception as e:
            self.status["feed"] = f"keine Verbindung ({fehler_kurz(e)})"
            return
        self.status["feed"] = "verbunden"
        self.status["feed_ok"] = time.time()
        hatches = daten.get("petHatches") or []
        ids = set(self.beobachtet()) | set(self.alts)
        eigen = self.config.get("user_id")
        neu = []
        for h in reversed(hatches):  # älteste zuerst
            hid = h.get("id")
            if hid in self.gesehen:
                continue
            self.gesehen.add(hid)
            if h.get("userId") in ids:
                neu.append(h)
        erster_lauf = not self.feed_bereit
        self.feed_bereit = True
        if not neu:
            return
        with self.lock:
            for h in neu:
                uid = self.alts.get(h["userId"], h["userId"])   # Alt-Accounts zählen für ihren Main
                liste = self.verlauf.setdefault(str(uid), [])
                if any(e["id"] == h["id"] for e in liste):
                    continue
                item = h.get("item") or {}
                eintrag = {
                    "id": h["id"], "name": item.get("name", "?"), "tier": int(item.get("tier") or 1),
                    "shiny": bool(item.get("shiny")), "egg": h.get("eggName") or "",
                    "chance": h.get("chance"), "serial": h.get("serial"), "zeit": h.get("createdAt"),
                    "eggsOpened": h.get("eggsOpened"),
                }
                if h["userId"] != uid:
                    eintrag["alt"] = h["userId"]
                liste.insert(0, eintrag)
                del liste[MAX_VERLAUF:]
                self.wuensche_bild([self.asset_id(eintrag["name"], eintrag["tier"])])
                melden = uid == eigen or self.config.get("alle_melden")
                if not erster_lauf and melden and self.rar(eintrag["name"]) in self.config.get("benachrichtigen", []):
                    self.melde_hatch(eintrag, None if uid == eigen else uid)
            speichere_json("hatches.json", self.verlauf)
        self.stoss("hatches")
        self.sync_jetzt.set()   # neue Hatches gleich mit den anderen teilen

    def melde_hatch(self, e, fremd=None):
        rar = self.rar(e["name"]).capitalize()
        stufe = TIER_NAMEN.get(e["tier"], "")
        art = " ".join(t for t in ("Shiny" if e["shiny"] else "", "" if stufe == "Normal" else stufe) if t)
        titel = f"🔥 {rar} {art} {e['name']}".replace("  ", " ")
        if fremd:
            titel = f"{(self.profile.get(str(fremd)) or {}).get('anzeige') or fremd}: " + titel
        teile = []
        if e.get("chance"):
            teile.append(f"1/{int(round(1 / e['chance'])):,}")
        if e.get("serial"):
            teile.append(f"Serial #{e['serial']}")
        w = self.wert(e["name"], e["tier"], e["shiny"])
        if w:
            teile.append(w)
        self.melde(titel, " · ".join(teile) or "Neuer Hatch!")

    # ------------------------------------------------ Index
    def index_runde(self):
        uid, token = self.config.get("user_id"), self.token()
        if not uid or not token:
            self.status["index"] = "Token fehlt (Einstellungen)" if uid else ""
            return
        if time.time() < self.api_pause_bis:
            return
        try:
            daten = http_json(f"{BASIS}/players/{uid}?include=index", token)
        except ApiFehler as e:
            if e.status == 429:
                self.api_pause_bis = time.time() + (e.warte or 60)
                self.status["index"] = "API-Limit, versuche es gleich nochmal"
            elif e.status in (401, 403):
                self.status["index"] = "Token ungültig oder gehört nicht zu diesem Account"
            else:
                self.status["index"] = f"Fehler {e.status}"
            return
        except Exception as e:
            self.status["index"] = f"keine Verbindung ({fehler_kurz(e)})"
            return
        neu_liste = daten.get("index")
        if not isinstance(neu_liste, list):
            self.status["index"] = "Die API hat keinen Index geliefert"
            return
        neu = set(neu_liste)
        with self.lock:
            dazu = sorted(neu - self.index) if self.index else []
            hatte_vorher = bool(self.index)
            self.index = neu
            self.index_zeit = time.time()
            self.status["index"] = "aktuell"
            if dazu:
                jetzt = datetime.now(timezone.utc).isoformat()
                self.index_neu = ([{"eintrag": d, "zeit": jetzt} for d in dazu] + self.index_neu)[:100]
                speichere_json("index_neu.json", self.index_neu)
            speichere_json("index.json", sorted(neu))
        self.stoss("index")
        if dazu and hatte_vorher and self.config.get("index_benachrichtigen"):
            namen = [self.index_text(d) for d in dazu[:4]]
            mehr = f" (+{len(dazu) - 4} weitere)" if len(dazu) > 4 else ""
            self.melde(f"📘 {len(dazu)} neu im Index", ", ".join(namen) + mehr)

    def index_text(self, eintrag):
        teile = eintrag.split(":")
        name = self.slug_zu_name(teile[0]) or teile[0]
        tier = int(teile[1]) if len(teile) > 1 and teile[1].isdigit() else 1
        shiny = len(teile) > 2 and teile[2] == "s"
        art = " ".join(t for t in ("Shiny" if shiny else "", "" if tier == 1 else TIER_NAMEN.get(tier, "")) if t)
        return f"{art} {name}".strip()

    def slug_zu_name(self, s):
        if getattr(self, "_slug_cache_n", 0) != len(self.pets):
            self._slug_cache = {slug(n): n for n in self.pets}
            self._slug_cache_n = len(self.pets)
        return self._slug_cache.get(s)

    # ------------------------------------------------ Bilder
    def bilder_runde(self):
        with self.lock:
            paket = self.bild_warteschlange[:100]
        if not paket:
            return
        try:
            url = ("https://thumbnails.roblox.com/v1/assets?" +
                   urllib.parse.urlencode({"assetIds": ",".join(paket), "size": "150x150", "format": "Png",
                                           "returnPolicy": "PlaceHolder"}))
            daten = http_json(url)
        except Exception:
            time.sleep(5)
            return
        with self.lock:
            for d in daten.get("data") or []:
                if d.get("state") == "Completed" and d.get("imageUrl"):
                    self.bilder[str(d.get("targetId"))] = d["imageUrl"]
            self.bild_warteschlange = [i for i in self.bild_warteschlange if i not in paket]
            speichere_json("bilder_cache.json", self.bilder)
        self.stoss("bilder")

    # ------------------------------------------------ Auto-Update
    @staticmethod
    def _versions_tupel(text):
        teile = []
        for t in (text or "").lstrip("vV").split("."):
            zahl = "".join(z for z in t if z.isdigit())
            teile.append(int(zahl) if zahl else 0)
        return tuple(teile)

    def update_pruefen(self):
        if not UPDATE_REPO:
            self.update["status"] = "Auto-Update ist nicht eingerichtet."
            self.stoss("update")
            return
        try:
            d = http_json(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest")
        except ApiFehler as e:
            self.update["status"] = "Noch keine Version veröffentlicht." if e.status == 404 else f"Update-Prüfung: Fehler {e.status}"
            self.stoss("update")
            return
        except Exception as e:
            self.update["status"] = f"Update-Prüfung nicht möglich ({fehler_kurz(e)})"
            self.stoss("update")
            return
        neu = d.get("tag_name") or ""
        exe = next((a for a in d.get("assets") or [] if (a.get("name") or "").lower().endswith(".exe")), None)
        self.update["geprueft"] = time.time()
        self.update["neueste"] = neu.lstrip("vV")
        self.update["neueste_notizen"] = (d.get("body") or "")[:12000]
        if self._versions_tupel(neu) > self._versions_tupel(VERSION) and exe:
            if self.update.get("version") != neu.lstrip("vV"):   # 10.19: Windows-Meldung, sobald eine neue Version da ist
                try:
                    self.melde("Update verfügbar", f"Version {neu.lstrip('vV')} ist da – der Tracker aktualisiert sich gleich selbst.")
                except Exception:
                    pass
            self.update.update({"verfuegbar": True, "version": neu.lstrip("vV"), "notizen": (d.get("body") or "")[:12000],
                                "url": exe["browser_download_url"], "status": f"Version {neu.lstrip('vV')} ist verfügbar."})
        else:
            self.update.update({"verfuegbar": False, "status": f"Du hast die neueste Version ({VERSION})."})
        self.stoss("update")

    def update_installieren(self):
        """Lädt die neue exe, ersetzt die laufende und startet neu."""
        if self.update["laeuft"] or not self.update["verfuegbar"]:
            return
        if not getattr(sys, "frozen", False):
            self.update["status"] = "Automatisch geht das nur in der exe. Hol dir die neue Version von GitHub."
            self.stoss("update")
            return
        self.update["laeuft"] = True
        alt = sys.executable
        # Erst in den Temp-Ordner laden: dort darf man immer schreiben (der Programm-Ordner kann geschützt sein,
        # z.B. durch "Überwachten Ordnerzugriff" von Windows oder unter C:\Programme)
        temp = tempfile.gettempdir()
        neu = os.path.join(temp, f"HatchTracker_update_{self.update['version']}.exe")
        try:
            if os.path.exists(neu):
                os.remove(neu)
        except OSError:
            neu = os.path.join(temp, f"HatchTracker_update_{self.update['version']}_{os.getpid()}.exe")
        try:
            anfrage = urllib.request.Request(self.update["url"], headers={"User-Agent": f"HatchTracker/{VERSION}"})
            with urllib.request.urlopen(anfrage, timeout=60) as r, open(neu, "wb") as f:
                gesamt = int(r.headers.get("Content-Length") or 0)
                geladen = 0
                while True:
                    block = r.read(256 * 1024)
                    if not block:
                        break
                    f.write(block)
                    geladen += len(block)
                    if gesamt:
                        self.update["fortschritt"] = int(100 * geladen / gesamt)
                        self.update["status"] = f"Lade Version {self.update['version']} ... {self.update['fortschritt']}%"
                        self.stoss("update")
            if os.path.getsize(neu) < 1_000_000:
                raise RuntimeError("Download unvollständig")
        except Exception as e:
            self.update.update({"laeuft": False, "status": f"Download fehlgeschlagen: {e} – lade die neue Version von GitHub und ersetze die alte exe."})
            self.stoss("update")
            try:
                os.remove(neu)
            except OSError:
                pass
            return
        # Kleines Hilfsskript: wartet bis das Programm zu ist, tauscht die exe und startet sie neu.
        # Klappt das Kopieren nicht (z.B. Virenscanner hält die alte exe noch fest), wird es 15x wiederholt;
        # danach wird einmal mit Admin-Rechten kopiert (Windows fragt nach).
        skript = os.path.join(temp, "hatchtracker_update.bat")
        log = os.path.join(temp, "hatchtracker_update.log")
        admin = os.path.join(temp, "hatchtracker_update_admin.bat")
        pid = os.getpid()
        # Die exe besteht aus zwei Prozessen: dem PyInstaller-Startprogramm (Eltern) und Python (wir).
        # Auf beide warten, sonst startet die neue exe, während das alte Startprogramm noch aufräumt.
        eltern = os.getppid() if hasattr(os, "getppid") else pid
        with open(admin, "w", encoding="utf-8") as f:
            f.write("@echo off\r\nchcp 65001 >nul\r\n" f'copy /y "{neu}" "{alt}" >nul\r\n')
        with open(skript, "w", encoding="utf-8") as f:
            f.write(
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                'set "S=%SystemRoot%\\System32"\r\n'
                f'set "LOG={log}"\r\n'
                'echo Update gestartet %date% %time% > "%LOG%"\r\n'
                f'echo exe: {alt} >> "%LOG%"\r\n'
                # 10.16.5: nur kurz warten, bis Python (das Fenster) zu ist – nicht mehr auf das Aufräumen des Startprogramms
                "set warten=0\r\n"
                ":warte_py\r\n"
                f'"%S%\\tasklist.exe" /FI "PID eq {pid}" /NH | "%S%\\find.exe" " {pid} " >nul\r\n'
                "if errorlevel 1 goto schnell\r\n"
                "set /a warten+=1\r\n"
                "if %warten% geq 10 goto schnell\r\n"
                '"%S%\\ping.exe" -n 2 127.0.0.1 >nul\r\n'
                "goto warte_py\r\n"
                # Schnellweg: Eine laufende exe darf man unter Windows umbenennen. Alte exe zur Seite schieben,
                # neue an ihren Platz kopieren, sofort starten. Die alte Datei löscht die neue Version später.
                ":schnell\r\n"
                'echo %time% Fenster zu (gewartet: %warten%) >> "%LOG%"\r\n'
                f'set "ALT={alt}.%RANDOM%.alt"\r\n'
                f'move /y "{alt}" "%ALT%" >nul 2>&1\r\n'
                "if errorlevel 1 goto langsam\r\n"
                'echo %time% alte exe umbenannt >> "%LOG%"\r\n'
                f'copy /y "{neu}" "{alt}" >nul 2>&1\r\n'
                "if not errorlevel 1 goto fertig\r\n"
                'echo %time% Kopieren fehlgeschlagen, stelle alte exe wieder her >> "%LOG%"\r\n'
                f'move /y "%ALT%" "{alt}" >nul 2>&1\r\n'
                # Langsamer Weg wie bisher: warten bis alles zu ist, dann überschreiben
                ":langsam\r\n"
                'echo %time% langsamer Weg >> "%LOG%"\r\n'
                "set warten=0\r\n"
                ":warte\r\n"
                f'"%S%\\tasklist.exe" /FI "PID eq {pid}" /NH | "%S%\\find.exe" " {pid} " >nul\r\n'
                "if not errorlevel 1 goto noch_da\r\n"
                f'"%S%\\tasklist.exe" /FI "PID eq {eltern}" /NH | "%S%\\find.exe" /I "HatchTracker" >nul\r\n'
                "if errorlevel 1 goto tauschen_start\r\n"
                ":noch_da\r\n"
                "set /a warten+=1\r\n"
                f'if %warten% geq 20 "%S%\\taskkill.exe" /F /PID {pid} /PID {eltern} >nul 2>&1\r\n'
                '"%S%\\ping.exe" -n 2 127.0.0.1 >nul\r\n'
                "goto warte\r\n"
                ":tauschen_start\r\n"
                'echo %time% alte exe beendet (gewartet: %warten%) >> "%LOG%"\r\n'
                '"%S%\\ping.exe" -n 2 127.0.0.1 >nul\r\n'
                "set versuche=0\r\n"
                ":tauschen\r\n"
                f'copy /y "{neu}" "{alt}" >nul 2>&1\r\n'
                "if not errorlevel 1 goto fertig\r\n"
                'echo %time% Kopieren fehlgeschlagen >> "%LOG%"\r\n'
                "set /a versuche+=1\r\n"
                'if %versuche% lss 15 ("%S%\\ping.exe" -n 2 127.0.0.1 >nul & goto tauschen)\r\n'
                f"\"%S%\\WindowsPowerShell\\v1.0\\powershell.exe\" -NoProfile -Command \"Start-Process -FilePath '{admin}' -Verb RunAs -Wait\"\r\n"
                ":fertig\r\n"
                'echo %time% kopiert >> "%LOG%"\r\n'
                f'del "{neu}" >nul 2>&1\r\n'
                f'del "{admin}" >nul 2>&1\r\n'
                'echo %time% starte neue exe >> "%LOG%"\r\n'
                f'start "" "{alt}"\r\n'
                'del "%~f0"\r\n'
            )
        self.update["status"] = "Starte neu ..."
        self.stoss("update")
        # Nur CREATE_NO_WINDOW: das Skript bekommt eine eigene, unsichtbare Konsole
        # (zusammen mit DETACHED_PROCESS ignoriert Windows das und jedes Unterprogramm öffnet ein schwarzes Fenster)
        flags = 0x08000000 | 0x00000200  # CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP
        # Saubere Umgebung: Ohne das erbt die neue exe die PyInstaller-Variablen der alten und sucht deren
        # (dann schon gelöschten) Temp-Ordner -> "Failed to load Python DLL ... _MEI...\python3xx.dll"
        # 8.5: PATH nicht komplett verwerfen (enthält evtl. den _MEI-Ordner) – sonst findet das Skript tasklist/ping nicht
        umgebung = {}
        for k, v in os.environ.items():
            ku = k.upper()
            if ku.startswith(("_PYI", "_MEI")) or ku in ("SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE"):
                continue
            if ku == "PATH":
                v = os.pathsep.join(p for p in v.split(os.pathsep) if "_MEI" not in p)
            elif "_MEI" in v:
                continue
            umgebung[k] = v
        sysdir = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")
        umgebung["PATH"] = os.pathsep.join([sysdir, os.path.join(sysdir, "WindowsPowerShell", "v1.0"), umgebung.get("PATH", "")])
        umgebung.setdefault("SystemRoot", os.path.dirname(sysdir))
        umgebung["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
        subprocess.Popen(["cmd", "/c", skript], creationflags=flags, close_fds=True, env=umgebung,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.8)
        # Sofort beenden. fenster.destroy() kann hier hängen bleiben, dann würde das Skript ewig warten.
        os._exit(0)

    def _schleife_update(self):
        time.sleep(5)
        while True:
            try:
                self.update_pruefen()
            except Exception:
                traceback.print_exc()
            time.sleep(UPDATE_INTERVALL)

    # ------------------------------------------------ Schleifen
    def starte(self):
        threading.Thread(target=self._schleife_update, daemon=True).start()
        threading.Thread(target=self._schleife_feed, daemon=True).start()
        threading.Thread(target=self._schleife_index, daemon=True).start()
        threading.Thread(target=self._schleife_bilder, daemon=True).start()
        threading.Thread(target=self._schleife_spieler, daemon=True).start()
        threading.Thread(target=self._schleife_rangliste, daemon=True).start()
        threading.Thread(target=self._schleife_battle, daemon=True).start()
        if self.fb_url:
            self._fb_status(verbunden=False, fehler="")
            threading.Thread(target=self._schleife_fb_empfang, daemon=True).start()
            threading.Thread(target=self._schleife_fb_senden, daemon=True).start()

    def _schleife_feed(self):
        try:
            self.lade_profile()
        except Exception:
            traceback.print_exc()
        while True:
            try:
                if time.time() - self.pets_zeit > PETS_NEU_LADEN and time.time() >= self.api_pause_bis:
                    self.lade_pets()
                self.feed_runde()
            except Exception:
                traceback.print_exc()
            time.sleep(FEED_INTERVALL)

    def _schleife_index(self):
        time.sleep(3)
        while True:
            try:
                self.index_runde()
            except Exception:
                traceback.print_exc()
            self.index_jetzt.wait(INDEX_INTERVALL)
            self.index_jetzt.clear()

    # ------------------------------------------------ Teams + Profile (alle Accounts mit Token)
    def spieler_runde(self):
        for uid in self.beobachtet():
            token = self.token_fuer(uid)
            if not token:
                continue
            if time.time() < self.api_pause_bis:
                return
            try:
                d = http_json(f"{BASIS}/players/{uid}?include=equippedPetTeams,stats", token)
            except ApiFehler as e:
                if e.status == 429:
                    self.api_pause_bis = time.time() + (e.warte or 60)
                    return
                continue
            except Exception:
                continue
            teams = d.get("equippedPetTeams") or {}
            ids = [self.asset_id(p.get("name", ""), int(p.get("tier") or 1)) for liste in teams.values() for p in liste]
            self.wuensche_bild(ids)
            with self.lock:
                self.spieler[str(uid)] = {"teams": teams, "stats": d.get("stats") or {}, "zeit": time.time()}
            self.stoss("spieler")
            time.sleep(4)   # Abfragen verteilen

    def team_gruppen(self, liste, uid=None):
        """Jedes ausgerüstete Pet einzeln, sortiert wie im Spiel: erst %, dann Zahlenwert, dann der Rest."""
        aus = []
        for p in liste:
            name, tier, shiny, n = p.get("name", "?"), int(p.get("tier") or 1), bool(p.get("shiny")), 1
            m = (self.pets.get(name) or {}).get("multipliers") or {}
            wert = self.wert(name, tier, shiny)
            eigen = (PERSOENLICHE_WERTE.get(uid) or {}).get(name)
            if eigen:
                wert, sortierung = f"{eigen:g}%", (0, -eigen)
            elif m.get("percent"):
                f = PROZENT_TIER_FAKTOR.get(tier, 0) * (PROZENT_SHINY_FAKTOR if shiny else 1)
                sortierung = (0, -(m["percent"] * f))
            elif m.get("base"):
                f = WERT_TIER_FAKTOR.get(tier, 0) * (WERT_SHINY_FAKTOR if shiny else 1)
                sortierung = (1, -(m["base"] * f))
            else:
                sortierung = (2, 0)
            spezial = self.spezial(name, tier, shiny)
            aus.append({"name": name, "tier": tier, "shiny": shiny, "anzahl": n, "rar": self.rar(name),
                        "wert": wert, "bild": self.asset_id(name, tier), "spezial": spezial, "_s": sortierung})
        aus.sort(key=lambda e: (e["_s"], e["name"]))
        for e in aus:
            e.pop("_s")
        return aus

    # ------------------------------------------------ Rangliste: alle Tracker teilen sich ein Gist
    def gh_token(self):
        return (self.gh_gruppe or self.config.get("github_token") or "").strip()

    def gh(self, url, methode=None, daten=None):
        return http_json(url, methode=methode, daten=daten, kopf_extra={
            "Authorization": f"Bearer {self.gh_token()}", "Accept": "application/vnd.github+json"})

    @staticmethod
    def letzter_reset(jetzt=None):
        jetzt = jetzt or datetime.now().astimezone()
        termin = jetzt.replace(hour=RESET_STUNDE, minute=RESET_MINUTE, second=0, microsecond=0)
        termin -= timedelta(days=(jetzt.weekday() - RESET_WOCHENTAG) % 7)
        if termin > jetzt:
            termin -= timedelta(days=7)
        return termin

    def _gist_finden(self):
        """Sucht das Gist mit GIST_DATEI unter den Gists des Tokens, sonst wird es angelegt."""
        if self.gist_id:
            return self.gist_id
        for g in self.gh("https://api.github.com/gists?per_page=100"):
            if GIST_DATEI in (g.get("files") or {}):
                self.gist_id = g["id"]
                break
        if not self.gist_id:
            g = self.gh("https://api.github.com/gists", methode="POST", daten={
                "description": "1337 Tracker – Hatches der Woche", "public": False,
                "files": {GIST_DATEI: {"content": "[]"}, "belohnung.json": {"content": "{}"}}})
            self.gist_id = g["id"]
        speichere_json("gist.json", {"id": self.gist_id})
        return self.gist_id

    def _gist_datei(self, dateien, name, standard):
        f = dateien.get(name)
        if not f:
            return standard
        inhalt = f.get("content")
        if f.get("truncated") or inhalt is None:
            anfrage = urllib.request.Request(f["raw_url"], headers={"Authorization": f"Bearer {self.gh_token()}",
                                                                   "User-Agent": f"HatchTracker/{VERSION}"})
            with urllib.request.urlopen(anfrage, timeout=30) as r:
                inhalt = r.read().decode("utf-8")
        try:
            return json.loads(inhalt or "null") or standard
        except ValueError:
            return standard

    def zaehlt_ab(self):
        """Ab wann gezählt wird: letzter Freitag-Reset oder ein späterer Reset per Knopf."""
        seit = self.letzter_reset()
        try:
            m = datetime.fromisoformat((self.manuell_reset or {}).get("zeit", "").replace("Z", "+00:00"))
            if m > seit:
                seit = m
        except ValueError:
            pass
        return seit

    def eigene_wochen_hatches(self, seit):
        """Alle Hatches, die DIESER Tracker seit dem Reset gesehen hat (kurz gespeichert)."""
        aus = []
        for uid, liste in self.verlauf.items():
            for e in liste:
                try:
                    zeit = datetime.fromisoformat((e.get("zeit") or "").replace("Z", "+00:00"))
                except ValueError:
                    continue
                if zeit >= seit:
                    aus.append({"i": e["id"], "u": int(uid), "n": e["name"], "t": e["tier"], "s": 1 if e["shiny"] else 0,
                                "r": e.get("serial"), "z": e["zeit"], "e": e.get("egg") or ""})
        return aus

    def rangliste_runde(self):
        if not self.gh_token():
            self.rangliste_status = "kein GitHub-Token in konten.json"
            self.stoss("rangliste")
            return
        try:
            gid = self._gist_finden()
            g = self.gh(f"https://api.github.com/gists/{gid}")
        except ApiFehler as e:
            if e.status == 404:
                self.gist_id = None
                speichere_json("gist.json", {})
            self.rangliste_status = "GitHub-Token ungültig" if e.status in (401, 403) else f"GitHub: Fehler {e.status}"
            self.stoss("rangliste")
            return
        except Exception as e:
            self.rangliste_status = f"keine Verbindung ({fehler_kurz(e)})"
            self.stoss("rangliste")
            return
        dateien = g.get("files") or {}
        fern = self._gist_datei(dateien, GIST_DATEI, [])
        belohnung = self._gist_datei(dateien, "belohnung.json", {})
        self.manuell_reset = self._gist_datei(dateien, "reset.json", {})
        speichere_json("reset_cache.json", self.manuell_reset)
        try:
            self._spiele_abgleichen(gid, dateien)
        except Exception as e:
            print("Spiele nicht abgeglichen:", e)
            code = getattr(e, "status", None)
            self.sync_info = {**(self.sync_info or {}), "fehler": (f"GitHub antwortet mit Fehler {code}" if code else f"{type(e).__name__}: {e}")[:200],
                              "fehler_zeit": datetime.now(timezone.utc).isoformat()}
            self.stoss("sync")
        seit = self.zaehlt_ab()

        def aktuell(e):
            try:
                return datetime.fromisoformat(e["z"].replace("Z", "+00:00")) >= seit
            except (KeyError, ValueError, AttributeError):
                return False

        zusammen = {e["i"]: e for e in fern if isinstance(e, dict) and e.get("i") and aktuell(e)}
        fehlte = [e for e in self.eigene_wochen_hatches(seit) if e["i"] not in zusammen]
        for e in fehlte:
            zusammen[e["i"]] = e
        # Nur schreiben, wenn sich etwas geändert hat (neue Hatches oder alte aus der Vorwoche raus)
        if fehlte or len(zusammen) != len(fern):
            try:
                self.gh(f"https://api.github.com/gists/{gid}", methode="PATCH", daten={"files": {GIST_DATEI: {
                    "content": json.dumps(sorted(zusammen.values(), key=lambda e: e["z"]), separators=(",", ":"))}}})
            except Exception as e:
                print("Gist konnte nicht geschrieben werden:", e)
        woche = sorted(zusammen.values(), key=lambda e: e["z"], reverse=True)
        with self.lock:
            self.woche, self.belohnung = woche, belohnung or {}
            self.rangliste = self.berechne_rangliste(woche)
            self.rangliste_status = "aktuell"
        self.wochenstand_merken()
        with self.lock:
            # Hatches, die andere Tracker gesehen haben, auch in den Hatch-Spalten zeigen
            neu_gesehen = False
            for e in woche:
                liste = self.verlauf.setdefault(str(e["u"]), [])
                if not any(x["id"] == e["i"] for x in liste):
                    liste.append({"id": e["i"], "name": e["n"], "tier": e["t"], "shiny": bool(e["s"]), "egg": e.get("e", ""),
                                  "chance": None, "serial": e.get("r"), "zeit": e["z"]})
                    neu_gesehen = True
            if neu_gesehen:
                for liste in self.verlauf.values():
                    liste.sort(key=lambda x: x.get("zeit") or "", reverse=True)
                    del liste[MAX_VERLAUF:]
                speichere_json("hatches.json", self.verlauf)
        speichere_json("woche_cache.json", woche)
        speichere_json("belohnung_cache.json", self.belohnung)
        for sp in self.rangliste.get("spieler") or []:
            self.wuensche_bild([self.asset_id(sp.get("best_name", ""), int(sp.get("best_tier") or 1))])
        self.stoss("rangliste", *(["hatches"] if neu_gesehen else []))

    def spezial(self, name, tier, shiny):
        """Event-Währung eines Pets (z. B. Christmas Candies) – wächst mit der Stufe wie der Grundwert."""
        sp = ((self.pets.get(name) or {}).get("multipliers") or {}).get("special") or {}
        if not sp.get("name") or not sp.get("amount"):
            return None
        f = WERT_TIER_FAKTOR.get(tier, 1) * (WERT_SHINY_FAKTOR if shiny else 1)
        return {"name": sp["name"], "wert": gross_zahl(sp["amount"] * f), "roh": sp["amount"] * f}

    def prozent_basis(self, name):
        """Prozentwert der Pet-Art (ohne Golden/Toxic/Galaxy/Shiny), z. B. 200 – oder None."""
        p = ((self.pets.get(name) or {}).get("multipliers") or {}).get("percent")
        return round(p) if p else None

    def punkte(self, rar, stufe, shiny, name=None):
        if rar in NICHT_GEWERTET:
            return 0
        p = PUNKTE_TABELLEN.get(rar, PUNKTE_NORMAL).get(stufe, 1)
        pz = self.prozent_basis(name) if name and rar in PROZENT_BEZUG else None
        if pz:
            p = round(p * pz / PROZENT_BEZUG[rar])
        return p * SHINY_FAKTOR if shiny else p

    def berechne_rangliste(self, woche):
        stat = {}
        for e in woche:
            rar = self.rar(e["n"])
            if rar in NICHT_GEWERTET or not rar or (e["n"] or "").strip().lower() in PETS_OHNE_PUNKTE:
                continue
            stufe = TIER_NAMEN.get(e["t"], "Normal")
            p = self.punkte(rar, stufe, bool(e["s"]), e["n"])
            d = stat.setdefault(e["u"], {"punkte": 0, "gesamt": 0, "divine": 0, "kombis": {}, "pets": {}, "best": None, "serials": {}})
            d["punkte"] += p
            d["gesamt"] += 1
            if rar == "divine":
                d["divine"] += 1
            k = d["kombis"].setdefault((rar, stufe), [0, 0, 0])
            k[0] += 1
            k[2] += p
            if e["s"]:
                k[1] += 1
            if rar in ("ultimate", "mysterious", "supreme"):   # für die Punkte-Aufschlüsselung: einzeln je Pet
                pe = d["pets"].setdefault((e["n"], e["t"], bool(e["s"])), [0, p, rar])
                pe[0] += 1
            kandidat = (p, e["n"], stufe, bool(e["s"]), rar, e["t"])
            if d["best"] is None or kandidat[:2] > d["best"][:2]:
                d["best"] = kandidat
            if e.get("r"):
                sk = (e["n"], e["t"], bool(e["s"]))
                d["serials"][sk] = min(e["r"], d["serials"].get(sk, e["r"]))
        rpos = {r: i for i, r in enumerate(SYSTEM_REIHENFOLGE)}
        spos = {s: i for i, s in enumerate(["Rainbow", "Galaxy", "Toxic", "Golden", "Normal"])}
        spieler = []
        for platz, (uid, d) in enumerate(sorted(stat.items(), key=lambda x: (x[1]["punkte"], x[1]["gesamt"]), reverse=True)):
            prof = self.profile.get(str(uid)) or {}
            p, name, stufe, shiny, rar, tier = d["best"]
            spieler.append({
                "platz": platz, "uid": uid, "name": prof.get("name") or str(uid), "anzeige": prof.get("anzeige") or prof.get("name") or str(uid),
                "avatar_url": prof.get("avatar"), "punkte": f"{d['punkte']:,}", "punkte_roh": d["punkte"], "gesamt": d["gesamt"], "divine": d["divine"],
                "kombis": [[r_, s_, n_, sh_, pk_] for (r_, s_), (n_, sh_, pk_) in sorted(d["kombis"].items(),
                           key=lambda kv: (rpos.get(kv[0][0], 99), spos.get(kv[0][1], 99)))],
                "pets": [{"name": n_, "tier": t_, "stufe": TIER_NAMEN.get(t_, "Normal"), "shiny": sh_, "rar": r_, "n": c_, "pkt": pk_,
                          "wert": self.wert(n_, t_, sh_), "pz": self.prozent_basis(n_) if r_ in PROZENT_BEZUG else None, "bild": self.asset_id(n_, t_)}
                         for (n_, t_, sh_), (c_, pk_, r_) in sorted(d["pets"].items(), key=lambda kv: -kv[1][0] * kv[1][1])[:40]],
                "best_name": name, "best_stufe": stufe, "best_shiny": shiny, "best_rar": rar, "best_tier": tier,
                "best_punkte": f"{p:,}", "best_wert": self.wert(name, tier, shiny), "best_exist": None,
                "serial": d["serials"].get((name, tier, shiny)),
            })
        regeln = [[r_, [PUNKTE_TABELLEN.get(r_, PUNKTE_NORMAL).get(s_, "-") for s_ in PUNKTE_NORMAL]] for r_ in SYSTEM_REIHENFOLGE]
        return {"stand": datetime.now(timezone.utc).isoformat(),
                "naechster_reset": (self.letzter_reset() + timedelta(days=7)).isoformat(),
                "zaehlt_ab": self.zaehlt_ab().isoformat(),
                "manuell_reset": self.manuell_reset if self.zaehlt_ab() > self.letzter_reset() else None,
                "regeln": regeln, "stufen": list(PUNKTE_NORMAL), "shiny_faktor": SHINY_FAKTOR, "prozent_bezug": PROZENT_BEZUG,
                "prozent_werte": {r_: sorted({round(p_["multipliers"]["percent"]) for p_ in self.pets.values()
                                              if (p_.get("rarity") or "").lower() == r_ and ((p_.get("multipliers") or {}).get("percent"))})
                                  for r_ in PROZENT_BEZUG},
                "spieler": spieler}

    @staticmethod
    def _rad_mischen(ziel, quelle):
        """Glücksrad-Drehungen: nur dazunehmen, nie ändern. {"<uid>": {"<id>": [rad, einsatz, gewinn, zeit]}}"""
        neu = False
        for uid, drehungen in (quelle or {}).items():
            if not isinstance(drehungen, dict):
                continue
            z = ziel.setdefault(str(uid), {})
            for did, d in drehungen.items():
                if did in z or len(str(did)) > 40:
                    continue
                try:
                    rad, einsatz, gewinn, zeit = d[:4]
                    frei = 1 if len(d) > 4 and d[4] else 0
                    if rad not in GLUECKSRAEDER:
                        continue
                    einsatz, gewinn = int(einsatz), int(gewinn)
                    if einsatz < 1 or gewinn < 0 or gewinn > einsatz * GLUECKSRAEDER[rad]["jackpot"] or (frei and einsatz != 1):
                        continue
                except (TypeError, ValueError):
                    continue
                z[str(did)] = [rad, einsatz, gewinn, str(zeit)[:40]] + ([1] if frei else [])
                neu = True
        return neu

    @staticmethod
    def _advent_mischen(ziel, quelle):
        """Geöffnete Türchen: {"<uid>": {"2026-12-06": Free Spins}} – nur dazunehmen."""
        neu = False
        for uid, tueren in (quelle or {}).items():
            if not isinstance(tueren, dict):
                continue
            z = ziel.setdefault(str(uid), {})
            for tag, spins in tueren.items():
                try:
                    jahr, monat, t = (int(x) for x in str(tag).split("-"))
                    if monat != 12 or t not in ADVENT_SPINS or int(spins) != ADVENT_SPINS[t]:
                        continue
                except (TypeError, ValueError):
                    continue
                if str(tag) not in z:
                    z[str(tag)] = ADVENT_SPINS[t]
                    neu = True
        return neu

    @staticmethod
    def _admin_mischen(ziel, quelle):
        """Vom Admin vergebene Tickets: {"<id>": [uid, betrag, grund, zeit, von]} – nur dazunehmen, nie ändern."""
        neu = False
        for did, d in (quelle or {}).items():
            if did in ziel or len(str(did)) > 40:
                continue
            try:
                uid, betrag, grund, zeit, von = d
                betrag = int(betrag)
                if not betrag or abs(betrag) > 1_000_000:
                    continue
            except (TypeError, ValueError):
                continue
            ziel[str(did)] = [str(uid), betrag, str(grund)[:80], str(zeit)[:40], str(von)[:40]]
            neu = True
        return neu

    def admin_tickets(self, uids, betrag, grund):
        """Nur Itz_0xy: Tickets an Spieler vergeben (negativ = abziehen, z.B. zum Korrigieren)."""
        import secrets
        if self.config.get("user_id") not in BELOHNUNG_ERLAUBT:
            return {"ok": False, "fehler": "Nur Itz_0xy darf Tickets vergeben."}
        try:
            betrag = int(betrag)
        except (TypeError, ValueError):
            return {"ok": False, "fehler": "Ungültige Anzahl."}
        if not betrag or abs(betrag) > 1_000_000:
            return {"ok": False, "fehler": "Gib eine Anzahl zwischen 1 und 1.000.000 ein (mit Minus zum Abziehen)."}
        uids = [str(u) for u in (uids or []) if str(u).isdigit()]
        if not uids:
            return {"ok": False, "fehler": "Wähle mindestens einen Spieler."}
        zeit = datetime.now(timezone.utc).isoformat()
        with self.lock:
            for uid in uids:
                self.spiele_stand["admin"][secrets.token_hex(6)] = [uid, betrag, str(grund or "").strip()[:80], zeit,
                                                                     str(self.config.get("name") or "Admin")[:40]]
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.sync_jetzt.set()
        return {"ok": True, "anzahl": len(uids)}

    def admin_reset(self, teil):
        """10.3: Nur Admin: Historie/Rekorde eines Spiels ausblenden (Tickets bleiben). Als Eintrag im Admin-Teil verteilt."""
        import secrets
        if self.config.get("user_id") not in BELOHNUNG_ERLAUBT:
            return {"ok": False, "fehler": "Nur der Admin darf zurücksetzen."}
        teil = str(teil or "")
        if teil not in ("rad", "blackjack", "battle", "crash", "schiffe", "turm"):
            return {"ok": False, "fehler": "Unbekanntes Spiel."}
        zeit = datetime.now(timezone.utc).isoformat()
        with self.lock:
            self.spiele_stand["admin"][secrets.token_hex(6)] = ["reset:" + teil, 1, "Historie zurückgesetzt", zeit, str(self.config.get("name") or "Admin")[:40]]
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.sync_jetzt.set()
        return {"ok": True}

    # ------------------------------------------------ Firebase (live)
    # Pfad /spiele/<teil>/... spiegelt spiele_stand. Empfangen: offene Verbindung (Server-Sent Events).
    # Senden: nur was Firebase noch nicht hat, als ein gesammeltes Update.
    FB_TIEFE = {"rad": 3, "blackjack": 3, "advent": 3, "bingo": 3, "rangliste": 3, "admin": 2, "battle": 2, "crash": 2, "schiffe": 2, "turm": 2}

    def _fb_anfrage(self, pfad, methode="GET", daten=None, timeout=30):
        url = f"{self.fb_url}/{pfad}.json?auth={urllib.parse.quote(self.fb_geheim)}"
        body = json.dumps(daten, separators=(",", ":")).encode() if daten is not None else None
        anfrage = urllib.request.Request(url, data=body, method=methode, headers={"Content-Type": "application/json",
                                                                                 "User-Agent": f"HatchTracker/{VERSION}"})
        with urllib.request.urlopen(anfrage, timeout=timeout) as r:
            return json.loads(r.read().decode() or "null")

    @staticmethod
    def _fb_norm(x):
        """So, wie Firebase es speichert: leere Listen/Objekte und null fallen weg."""
        if isinstance(x, dict):
            d = {k: Tracker._fb_norm(v) for k, v in x.items()}
            return {k: v for k, v in d.items() if v not in (None, [], {})}
        if isinstance(x, list):
            return [None if Tracker._fb_norm(v) in ({}, []) else Tracker._fb_norm(v) for v in x]   # leere Einträge -> null
        return x

    def serverzeit(self):
        """Jetzt in Firebase-Serverzeit (eigene PC-Uhr korrigiert), damit alle Tracker gleich rechnen."""
        return datetime.fromtimestamp(time.time() + self.zeit_offset / 1000, timezone.utc)

    def _fb_uhr_messen(self):
        """Abweichung der eigenen Uhr von der Firebase-Serveruhr messen (in ms)."""
        try:
            t0 = time.time()
            ts = self._fb_anfrage(f"uhr/{self.config.get('user_id') or 'x'}", "PUT", {".sv": "timestamp"}, timeout=10)
            t1 = time.time()
            if isinstance(ts, (int, float)):
                self.zeit_offset = int(ts - (t0 + t1) / 2 * 1000)
                with self.lock:
                    self.version["sync"] += 1
        except Exception as e:
            print("Uhr nicht gemessen:", e)

    def _fb_flach(self, stand):
        """{"rad/123/abc": [...], "bingo/2026-12-04@1/123": 2, ...} – Blätter bis zur Tiefe des Teils."""
        aus = {}
        def gehe(wert, pfad, rest):
            if rest == 0 or not isinstance(wert, dict):
                aus["/".join(pfad)] = self._fb_norm(wert)
                return
            if not wert:
                aus["/".join(pfad + ["_"])] = 0   # leeres Objekt (z.B. Stand direkt nach dem Reset)
                return
            for k, v in wert.items():
                gehe(v, pfad + [str(k)], rest - 1)
        for teil, tiefe in self.FB_TIEFE.items():
            for k, v in (stand.get(teil) or {}).items():
                gehe(v, [teil, str(k)], tiefe - 2)
        return aus

    def _fb_setzen(self, pfad, daten):
        teile = [p for p in pfad.split("/") if p]
        if not teile:
            self.fb_spiegel = daten if isinstance(daten, dict) else {}
            return
        z = self.fb_spiegel
        for p in teile[:-1]:
            if not isinstance(z.get(p), dict):
                z[p] = {}
            z = z[p]
        if daten is None:
            z.pop(teile[-1], None)
        else:
            z[teile[-1]] = daten

    def _fb_uebernehmen(self):
        """Firebase-Spiegel in den lokalen Stand mischen."""
        with self.lock:
            spiegel = json.loads(json.dumps(self.fb_spiegel))
            # Firebase macht aus Listen mit Lücken Objekte {"0": .., "1": ..}: zurückwandeln
            def listen(x):
                if isinstance(x, dict):
                    if x and all(k.isdigit() for k in x) and len(x) * 2 > max(int(k) for k in x) + 1:
                        return [listen(x.get(str(i))) for i in range(max(int(k) for k in x) + 1)]
                    return {k: listen(v) for k, v in x.items()}
                if isinstance(x, list):
                    return [listen(v) for v in x]
                return x
            spiegel = {t: (v if t in ("bingo", "rangliste") else listen(v)) for t, v in spiegel.items()}
            neu = self._spiele_mischen(self.spiele_stand, spiegel)
            if neu:
                self.spiele_speichern_bald()
        if neu:
            with self.lock:
                for t in ("spiele",):
                    self.version[t] += 1
        return neu

    def _fb_hochladen(self):
        with self.lock:
            lokal = self._fb_flach(self.spiele_stand)
            fern = self._fb_flach(self.fb_spiegel)
        neu = {p: v for p, v in lokal.items() if fern.get(p) != v}
        # Platzhalter für leere Stände nur, wenn Firebase unter diesem Schlüssel noch gar nichts hat
        neu = {p: v for p, v in neu.items() if not (p.endswith("/_") and any(q.startswith(p[:-1]) for q in fern))}
        if not neu:
            return 0
        paare = list(neu.items())
        for i in range(0, len(paare), 400):   # in Häppchen
            self._fb_anfrage("spiele", "PATCH", dict(paare[i:i + 400]))
        with self.lock:
            for p, v in neu.items():
                self._fb_setzen(p, v)
        self.fb_info["hochgeladen"] = self.fb_info.get("hochgeladen", 0) + len(neu)
        return len(neu)

    def _fb_status(self, **werte):
        self.fb_info.update(werte)
        self.sync_info = {"modus": "firebase", **self.fb_info}
        with self.lock:
            self.version["sync"] += 1

    def _schleife_fb_empfang(self):
        """Offene Verbindung: Firebase schickt jede Änderung sofort (Server-Sent Events)."""
        warten = 2
        while True:
            try:
                url = f"{self.fb_url}/spiele.json?auth={urllib.parse.quote(self.fb_geheim)}"
                anfrage = urllib.request.Request(url, headers={"Accept": "text/event-stream", "User-Agent": f"HatchTracker/{VERSION}"})
                with urllib.request.urlopen(anfrage, timeout=90) as r:
                    self._fb_status(verbunden=True, fehler="", seit=datetime.now(timezone.utc).isoformat())
                    threading.Thread(target=self._fb_uhr_messen, daemon=True).start()
                    warten = 2
                    ereignis = None
                    for roh in r:
                        zeile = roh.decode("utf-8").rstrip("\r\n")
                        if zeile.startswith("event:"):
                            ereignis = zeile[6:].strip()
                        elif zeile.startswith("data:") and ereignis in ("put", "patch"):
                            d = json.loads(zeile[5:].strip())
                            with self.lock:
                                if ereignis == "put":
                                    self._fb_setzen(d.get("path") or "/", d.get("data"))
                                else:
                                    basis = (d.get("path") or "/").rstrip("/")
                                    for k, v in (d.get("data") or {}).items():
                                        self._fb_setzen(f"{basis}/{k}", v)
                            self._fb_uebernehmen()
                            self.fb_jetzt.set()   # evtl. fehlt Firebase noch etwas von mir
                            self._fb_status(letztes=datetime.now(timezone.utc).isoformat())
                        elif zeile.startswith("data:") and ereignis in ("cancel", "auth_revoked"):
                            raise RuntimeError("Firebase hat die Verbindung abgelehnt (Secret falsch?)")
            except urllib.error.HTTPError as e:
                self._fb_status(verbunden=False, fehler=f"Firebase antwortet mit Fehler {e.code}" + (" – Secret oder Adresse falsch?" if e.code in (401, 403, 404) else ""))
            except Exception as e:
                self._fb_status(verbunden=False, fehler=f"Verbindung unterbrochen ({fehler_kurz(e)})")
            time.sleep(warten)
            warten = min(60, warten * 2)

    def _schleife_fb_senden(self):
        time.sleep(3)
        while True:
            self.fb_jetzt.wait(20)
            self.fb_jetzt.clear()
            time.sleep(0.3)   # kurz sammeln
            try:
                n = self._fb_hochladen()
                if n:
                    self._fb_status(fehler="", gesendet=datetime.now(timezone.utc).isoformat())
            except urllib.error.HTTPError as e:
                self._fb_status(fehler=f"Hochladen: Firebase-Fehler {e.code}")
                time.sleep(5)
            except Exception as e:
                self._fb_status(fehler=f"Hochladen fehlgeschlagen ({fehler_kurz(e)})")
                time.sleep(5)

    # ------------------------------------------------ Egg Battles
    @staticmethod
    def _battle_mischen(ziel, quelle):
        neu = False
        for eid, d in (quelle or {}).items():
            if eid in ziel or len(str(eid)) > 40:
                continue
            try:
                raum, typ, uid, daten, zeit = d
                if daten is None:
                    daten = {}   # Firebase speichert leere Objekte nicht -> kommt als null zurück
                if typ not in BATTLE_TYPEN or len(str(raum)) > 24 or not isinstance(daten, dict) or len(json.dumps(daten)) > 8000:
                    continue
            except (TypeError, ValueError):
                continue
            ziel[str(eid)] = [str(raum), typ, str(uid), daten, str(zeit)[:40]]
            neu = True
        return neu

    def battle_ereignis(self, raum, typ, daten):
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if typ not in BATTLE_TYPEN:
            return {"ok": False, "fehler": "Unbekannte Aktion."}
        daten = daten if isinstance(daten, dict) else {}
        if typ == "erstellt":
            daten["seed"] = secrets.token_hex(8)   # Zufall für die Eier, wird hier erzeugt
        eintrag = [str(raum)[:24], typ, str(uid), daten, self.serverzeit().isoformat()]
        if len(json.dumps(daten)) > 8000:
            return {"ok": False, "fehler": "Zu viele Daten."}
        with self.lock:
            self.spiele_stand["battle"][secrets.token_hex(6)] = eintrag
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.battle_schnell_bis = time.time() + 30
        if not self.fb_url:
            threading.Thread(target=self.spiele_runde, daemon=True).start()   # sofort hochladen
        return {"ok": True}

    # ------------------------------------------------ Crash
    # Die Runden selbst (Startzeit, Crash-Punkt) rechnet jeder Tracker gleich aus – hier landen nur Einsätze und Auszahlungen.
    @staticmethod
    def _crash_mischen(ziel, quelle):
        neu = False
        for eid, d in (quelle or {}).items():
            if eid in ziel or len(str(eid)) > 40:
                continue
            try:
                runde, typ, uid, daten, zeit = d
                if typ not in CRASH_TYPEN or len(str(runde)) > 24 or not isinstance(daten, dict) or len(json.dumps(daten)) > 500:
                    continue
            except (TypeError, ValueError):
                continue
            ziel[str(eid)] = [str(runde), typ, str(uid), daten, str(zeit)[:40]]
            neu = True
        return neu

    def crash_ereignis(self, runde, typ, daten):
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if typ not in CRASH_TYPEN or not isinstance(daten, dict):
            return {"ok": False, "fehler": "Unbekannte Aktion."}
        if len(json.dumps(daten)) > 500:
            return {"ok": False, "fehler": "Zu viele Daten."}
        eid = secrets.token_hex(6)
        eintrag = [str(runde)[:24], typ, str(uid), daten, self.serverzeit().isoformat()]
        with self.lock:
            self.spiele_stand["crash"][eid] = eintrag
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.battle_schnell_bis = time.time() + 60   # ohne Firebase: schneller abgleichen, solange gespielt wird
        if not self.fb_url:
            threading.Thread(target=self.spiele_runde, daemon=True).start()
        return {"ok": True, "id": eid, "eintrag": eintrag}

    # ------------------------------------------------ Schiffe versenken (Ereignis-Log wie bei Egg Battles)
    @staticmethod
    def _schiffe_mischen(ziel, quelle):
        neu = False
        for eid, d in (quelle or {}).items():
            if eid in ziel or len(str(eid)) > 40:
                continue
            try:
                raum, typ, uid, daten, zeit = d
                if daten is None:
                    daten = {}
                if typ not in SCHIFFE_TYPEN or len(str(raum)) > 24 or not isinstance(daten, dict) or len(json.dumps(daten)) > 2000:
                    continue
            except (TypeError, ValueError):
                continue
            ziel[str(eid)] = [str(raum), typ, str(uid), daten, str(zeit)[:40]]
            neu = True
        return neu

    @staticmethod
    def _turm_mischen(ziel, quelle):
        neu = False
        for eid, d in (quelle or {}).items():
            if eid in ziel or len(str(eid)) > 40:
                continue
            try:
                raum, typ, uid, daten, zeit = d
                if daten is None:
                    daten = {}
                if typ not in TURM_TYPEN or len(str(raum)) > 24 or not isinstance(daten, dict) or len(json.dumps(daten)) > 2000:
                    continue
            except (TypeError, ValueError):
                continue
            ziel[str(eid)] = [str(raum), typ, str(uid), daten, str(zeit)[:40]]
            neu = True
        return neu

    def turm_ereignis(self, raum, typ, daten):
        return self._ereignis("turm", TURM_TYPEN, raum, typ, daten)

    def _ereignis(self, teil, typen, raum, typ, daten):
        """Gemeinsamer Weg für Raum-Spiele: Ereignis mit Serverzeit ins Log, sofort hochladen."""
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if typ not in typen:
            return {"ok": False, "fehler": "Unbekannte Aktion."}
        daten = daten if isinstance(daten, dict) else {}
        if typ == "erstellt":
            daten["seed"] = secrets.token_hex(8)
        if len(json.dumps(daten)) > 2000:
            return {"ok": False, "fehler": "Zu viele Daten."}
        eid = secrets.token_hex(6)
        eintrag = [str(raum)[:24], typ, str(uid), daten, self.serverzeit().isoformat()]
        with self.lock:
            self.spiele_stand[teil][eid] = eintrag
        self.spiele_speichern_bald()
        self.stoss("spiele")
        self.battle_schnell_bis = time.time() + 60
        if not self.fb_url:
            threading.Thread(target=self.spiele_runde, daemon=True).start()
        return {"ok": True, "id": eid, "eintrag": eintrag}

    def schiffe_ereignis(self, raum, typ, daten):
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if typ not in SCHIFFE_TYPEN:
            return {"ok": False, "fehler": "Unbekannte Aktion."}
        daten = daten if isinstance(daten, dict) else {}
        if typ == "erstellt":
            daten["seed"] = secrets.token_hex(8)
        if len(json.dumps(daten)) > 2000:
            return {"ok": False, "fehler": "Zu viele Daten."}
        eid = secrets.token_hex(6)
        eintrag = [str(raum)[:24], typ, str(uid), daten, self.serverzeit().isoformat()]
        with self.lock:
            self.spiele_stand["schiffe"][eid] = eintrag
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.battle_schnell_bis = time.time() + 60
        if not self.fb_url:
            threading.Thread(target=self.spiele_runde, daemon=True).start()
        return {"ok": True, "id": eid, "eintrag": eintrag}

    def spiele_runde(self):
        """Nur spiele.json abgleichen (leicht, für den schnellen Battle-Abgleich)."""
        if not self.gh_token():
            return
        with self.spiele_sperre:
            try:
                gid = self._gist_finden()
                g = self.gh(f"https://api.github.com/gists/{gid}")
                self._spiele_abgleichen(gid, g.get("files") or {})
            except Exception as e:
                print("Spiele-Abgleich:", e)
                code = getattr(e, "status", None)
                text = f"GitHub antwortet mit Fehler {code}" if code else f"{type(e).__name__}: {e}"
                if code in (403, 429):
                    text += " – zu viele Anfragen, GitHub bremst gerade aus"
                self.sync_info = {**(self.sync_info or {}), "fehler": text[:200], "fehler_zeit": datetime.now(timezone.utc).isoformat()}
                self.stoss("sync")

    def _schleife_battle(self):
        """Spiele-Daten (Tickets, Drehungen, Battles ...) alle 15 s abgleichen, bei offener Battle-Seite alle 3 s.
        Mit Firebase: einmal die alten Daten aus GitHub übernehmen, danach läuft alles live über Firebase."""
        if self.fb_url:
            time.sleep(4)
            self.spiele_runde()
            return
        letzte = 0
        while True:
            time.sleep(3)
            if time.time() < self.battle_schnell_bis or time.time() - letzte >= 15:
                letzte = time.time()
                self.spiele_runde()

    # ------------------------------------------------ Blackjack
    @staticmethod
    def _bj_mischen(ziel, quelle):
        """{"<uid>": {"<id>": [hand, einsatz, auszahlung, art, zeit, info]}} – nur dazunehmen."""
        neu = False
        for uid, eintraege in (quelle or {}).items():
            if not isinstance(eintraege, dict):
                continue
            z = ziel.setdefault(str(uid), {})
            for eid, d in eintraege.items():
                if eid in z or len(str(eid)) > 40:
                    continue
                try:
                    hand, einsatz, auszahlung, art, zeit, info = d
                    einsatz, auszahlung = int(einsatz), int(auszahlung)
                    if art not in BJ_ARTEN or not (0 <= einsatz <= 10_000_000) or not (0 <= auszahlung <= 25_000_000):
                        continue
                except (TypeError, ValueError):
                    continue
                z[str(eid)] = [str(hand)[:20], einsatz, auszahlung, art, str(zeit)[:40], str(info)[:60]]
                neu = True
        return neu

    @staticmethod
    def _bj_wert(karten):
        wert, asse = 0, 0
        for k in karten:
            r = k[:-1]
            if r == "A":
                wert, asse = wert + 11, asse + 1
            else:
                wert += 10 if r in ("J", "Q", "K", "10") else int(r)
        while wert > 21 and asse:
            wert, asse = wert - 10, asse - 1
        return wert, asse > 0   # (Wert, weich?)

    def _bj_buchen(self, uid, hand, einsatz, auszahlung, art, info=""):
        import secrets
        with self.lock:
            self.spiele_stand["blackjack"].setdefault(str(uid), {})[secrets.token_hex(6)] = [
                hand, int(einsatz), int(auszahlung), art, datetime.now(timezone.utc).isoformat(), info[:60]]
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.sync_jetzt.set()

    def _bj_zustand(self, s):
        fertig = s["fertig"]
        dealer = s["dealer"] if fertig else s["dealer"][:1] + ["??"]
        return {"ok": True, "hand": s["id"], "spieler": s["spieler"], "dealer": dealer,
                "spieler_wert": self._bj_wert(s["spieler"])[0],
                "dealer_wert": self._bj_wert(s["dealer"] if fertig else s["dealer"][:1])[0],
                "einsatz": s["einsatz"], "fertig": fertig, "ergebnis": s.get("ergebnis"), "auszahlung": s.get("auszahlung", 0),
                "kann_verdoppeln": not fertig and len(s["spieler"]) == 2 and s["guthaben"] >= s["einsatz"] * 2 and not s.get("verdoppelt")}

    def _bj_ende(self, s, ergebnis):
        s["fertig"] = True
        s["ergebnis"] = ergebnis
        faktor = {"blackjack": 2.5, "gewinn": 2, "push": 1, "verloren": 0}[ergebnis]
        s["auszahlung"] = int(s["einsatz"] * faktor)
        sw, dw = self._bj_wert(s["spieler"])[0], self._bj_wert(s["dealer"])[0]
        self._bj_buchen(s["uid"], s["id"], 0, s["auszahlung"], ergebnis, f"{sw} gegen {dw}")
        self.bj_spiele.pop(s["uid"], None)

    def bj_start(self, einsatz, guthaben):
        import random
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if str(uid) in self.bj_spiele:
            return self._bj_zustand(self.bj_spiele[str(uid)])   # laufende Hand weiterspielen
        try:
            einsatz, guthaben = int(einsatz), int(guthaben)
        except (TypeError, ValueError):
            return {"ok": False, "fehler": "Ungültiger Einsatz."}
        if einsatz < 1:
            return {"ok": False, "fehler": "Setz mindestens 1 Ticket."}
        if einsatz > guthaben:
            return {"ok": False, "fehler": "So viele Tickets hast du nicht."}
        stapel = [r + f for r in ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K") for f in "♠♥♦♣"] * 6
        random.SystemRandom().shuffle(stapel)
        s = {"id": secrets.token_hex(5), "uid": str(uid), "einsatz": einsatz, "guthaben": guthaben, "stapel": stapel, "fertig": False}
        s["spieler"] = [stapel.pop(), stapel.pop()]
        s["dealer"] = [stapel.pop(), stapel.pop()]
        s["spieler"], s["dealer"] = [s["spieler"][0], s["spieler"][1]], [s["dealer"][0], s["dealer"][1]]
        self.bj_spiele[str(uid)] = s
        self._bj_buchen(uid, s["id"], einsatz, 0, "einsatz")
        sbj = self._bj_wert(s["spieler"])[0] == 21
        dbj = self._bj_wert(s["dealer"])[0] == 21
        if sbj or dbj:   # Blackjack wird sofort aufgedeckt
            self._bj_ende(s, "push" if sbj and dbj else "blackjack" if sbj else "verloren")
        return self._bj_zustand(s)

    def bj_aktuell(self):
        s = self.bj_spiele.get(str(self.config.get("user_id") or ""))
        return self._bj_zustand(s) if s else {"ok": False}

    def bj_aktion(self, aktion):
        uid = str(self.config.get("user_id") or "")
        s = self.bj_spiele.get(uid)
        if not s:
            return {"ok": False, "fehler": "Keine laufende Hand."}
        if aktion == "verdoppeln":
            if not self._bj_zustand(s)["kann_verdoppeln"]:
                return {"ok": False, "fehler": "Verdoppeln geht nur mit den ersten zwei Karten und genug Tickets."}
            self._bj_buchen(uid, s["id"], s["einsatz"], 0, "verdoppeln")
            s["einsatz"] *= 2
            s["verdoppelt"] = True
            s["spieler"].append(s["stapel"].pop())
            if self._bj_wert(s["spieler"])[0] > 21:
                self._bj_ende(s, "verloren")
                return self._bj_zustand(s)
            aktion = "halten"
        if aktion == "karte":
            s["spieler"].append(s["stapel"].pop())
            w = self._bj_wert(s["spieler"])[0]
            if w > 21:
                self._bj_ende(s, "verloren")
            elif w == 21:
                aktion = "halten"   # bei 21 automatisch halten
            if s["fertig"] or aktion != "halten":
                return self._bj_zustand(s)
        if aktion == "halten":
            while True:   # Dealer zieht bis 17, auch bei weicher 17
                dw, weich = self._bj_wert(s["dealer"])
                if dw < 17 or (dw == 17 and weich):
                    s["dealer"].append(s["stapel"].pop())
                else:
                    break
            sw, dw = self._bj_wert(s["spieler"])[0], self._bj_wert(s["dealer"])[0]
            self._bj_ende(s, "gewinn" if dw > 21 or sw > dw else "push" if sw == dw else "verloren")
            return self._bj_zustand(s)
        return {"ok": False, "fehler": "Unbekannte Aktion."}

    def freispiele(self, uid):
        """Noch übrige Free Spins: geöffnete Türchen minus schon benutzte Free Spins."""
        bekommen = sum(int(v) for v in (self.spiele_stand["advent"].get(str(uid)) or {}).values())
        benutzt = sum(1 for d in (self.spiele_stand["rad"].get(str(uid)) or {}).values() if len(d) > 4 and d[4])
        return max(0, bekommen - benutzt)

    def advent_oeffnen(self, tag):
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        try:
            tag = int(tag)
        except (TypeError, ValueError):
            return {"ok": False, "fehler": "Ungültiges Türchen."}
        heute = datetime.now()
        if heute.month != 12 or tag not in ADVENT_SPINS:
            return {"ok": False, "fehler": "Der Adventskalender läuft vom 1. bis 24. Dezember."}
        if tag > heute.day:
            return {"ok": False, "fehler": f"Türchen {tag} geht erst am {tag}. Dezember auf."}
        schluessel = f"{heute.year}-12-{tag:02d}"
        with self.lock:
            tueren = self.spiele_stand["advent"].setdefault(str(uid), {})
            if schluessel in tueren:
                return {"ok": False, "fehler": "Das Türchen ist schon offen."}
            tueren[schluessel] = ADVENT_SPINS[tag]
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.sync_jetzt.set()
        return {"ok": True, "spins": ADVENT_SPINS[tag], "frei": self.freispiele(uid)}

    @staticmethod
    def _wert(teil, v):
        """Bringt einen Wert in die richtige Form (oder None, wenn er kaputt ist)."""
        try:
            if teil == "bingo":
                return max(0, min(8, int(v)))
            p, h = v
            return [max(0, int(p)), max(0, int(h))]
        except (TypeError, ValueError):
            return None

    @classmethod
    def _mischen(cls, teil, ziel, quelle):
        """Nimmt von beiden Seiten jeweils den höheren Stand. Gibt True zurück, wenn sich ziel verändert hat."""
        neu = False
        for schluessel, werte in (quelle or {}).items():
            if not isinstance(werte, dict) or len(str(schluessel)) > 60:
                continue
            if str(schluessel) not in ziel:   # auch ein leerer Stand zählt (z.B. direkt nach dem Reset-Knopf)
                ziel[str(schluessel)] = {}
                neu = True
            z = ziel[str(schluessel)]
            for uid, v in werte.items():
                if uid == "_":
                    continue   # Platzhalter für leere Stände (Firebase speichert keine leeren Objekte)
                v = cls._wert(teil, v)
                if v is None:
                    continue
                alt = cls._wert(teil, z.get(str(uid), 0 if teil == "bingo" else [0, 0]))
                if v > alt:
                    z[str(uid)] = v
                    neu = True
        return neu

    def _spiele_mischen(self, ziel, quelle):
        """Mischt einen kompletten Spiele-Stand (alle Teile) in ziel. True, wenn sich ziel verändert hat."""
        neu = False
        for teil in SPIELE_TEILE:
            q = quelle.get(teil) if isinstance(quelle.get(teil), dict) else {}
            z = ziel.setdefault(teil, {})
            mischen = {"rad": self._rad_mischen, "advent": self._advent_mischen, "admin": self._admin_mischen,
                       "blackjack": self._bj_mischen, "battle": self._battle_mischen, "crash": self._crash_mischen, "schiffe": self._schiffe_mischen, "turm": self._turm_mischen}.get(teil) or (lambda zz, qq, t=teil: self._mischen(t, zz, qq))
            neu |= mischen(z, q)
        return neu

    def _spiele_abgleichen(self, gid, dateien):
        """Jeder Tracker schreibt NUR seine eigene Datei spiele_<uid>.json (so überschreibt keiner den anderen).
        Gelesen werden alle spiele*.json zusammen (auch die alte gemeinsame spiele.json)."""
        uid = self.config.get("user_id")
        eigene = f"spiele_{uid}.json" if uid and not self.fb_url else None   # mit Firebase nur noch lesen (Übernahme alter Daten)
        quellen = [n for n in dateien if n == "spiele.json" or (n.startswith("spiele_") and n.endswith(".json"))]
        hier_neu, eigen_fern = False, {}
        info = {}
        for name in quellen:
            fern = self._gist_datei(dateien, name, {})
            if not isinstance(fern, dict):
                continue
            i = fern.get("_info") if isinstance(fern.get("_info"), dict) else {}
            info[name] = {"version": i.get("version") or ("4.5 oder älter" if name == "spiele.json" else "?"), "name": i.get("name", ""),
                          "zeit": i.get("zeit", ""), "eintraege": sum(len(v) if isinstance(v, dict) else 0 for k, v in fern.items() if k in SPIELE_TEILE)}
            if name == eigene:
                eigen_fern = fern
            with self.lock:
                hier_neu |= self._spiele_mischen(self.spiele_stand, fern)
        with self.lock:
            pruef = json.loads(json.dumps(eigen_fern))
            dort_neu = self._spiele_mischen(pruef, self.spiele_stand)   # fehlt in meiner Datei etwas?
            stand = json.loads(json.dumps(self.spiele_stand))
        if hier_neu:
            speichere_json("spiele_stand.json", stand)
            self.stoss("spiele")
        # Nur hochladen, wenn ich wirklich etwas Neues habe (seit meinem letzten Upload). Sieht es auf GitHub so aus,
        # als fehle etwas, das ich schon hochgeladen habe, liegt das oft nur an einer kurz veralteten Antwort von GitHub:
        # dann erst nach 2 Minuten nochmal hochladen. So gibt es keine Upload-Flut (GitHub bremst sonst aus).
        inhalt_hash = hash(json.dumps({t: stand[t] for t in SPIELE_TEILE}, sort_keys=True))
        jetzt = time.time()
        if eigene and dort_neu and inhalt_hash == self.spiele_hochgeladen[0] and jetzt - self.spiele_hochgeladen[1] < 120:
            dort_neu = False
        if eigene and dort_neu and jetzt - self.spiele_hochgeladen[1] < 5:
            dort_neu = False   # höchstens alle 5 s
        if eigene and dort_neu:
            self.spiele_hochgeladen = (inhalt_hash, jetzt)
            stand["_info"] = {"version": VERSION, "name": self.config.get("name") or "", "zeit": datetime.now(timezone.utc).isoformat()}
            self.gh(f"https://api.github.com/gists/{gid}", methode="PATCH", daten={"files": {
                eigene: {"content": json.dumps(stand, separators=(",", ":"))}}})
            info[eigene] = {**info.get(eigene, {}), **stand["_info"], "eintraege": sum(len(stand[t]) for t in SPIELE_TEILE)}
            self.sync_uploads = [z for z in self.sync_uploads if jetzt - z < 3600] + [jetzt]
        if self.fb_url:
            return   # Status kommt von Firebase
        self.sync_info = {"zeit": datetime.now(timezone.utc).isoformat(), "dateien": info, "fehler": "",
                          "uploads_stunde": len([z for z in self.sync_uploads if jetzt - z < 3600]), "gist": gid}
        self.stoss("sync")

    def wochen_schluessel(self):
        """z.B. "2026-12-04@1796410740000" – gleich auf jedem Tracker."""
        return f"{self.letzter_reset().astimezone(timezone.utc).date().isoformat()}@{int(self.zaehlt_ab().timestamp() * 1000)}"

    def wochenstand_merken(self):
        """Punkte dieser Woche für den Rangliste-Verlauf und die Tickets festhalten."""
        werte = {str(sp["uid"]): [int(sp.get("punkte_roh") or 0), int(sp.get("gesamt") or 0)]
                 for sp in (self.rangliste or {}).get("spieler") or []}
        with self.lock:
            neu = self._mischen("rangliste", self.spiele_stand["rangliste"], {self.wochen_schluessel(): werte})
            if neu:
                speichere_json("spiele_stand.json", self.spiele_stand)
        if neu:
            self.stoss("spiele")

    def rad_drehen(self, rad, einsatz, guthaben, frei=False):
        """Dreht ein Glücksrad. Der Zufall kommt von hier (nicht aus der Oberfläche).
        frei=True: Free Spin aus dem Adventskalender (1 Ticket Einsatz, kostet nichts)."""
        import secrets
        uid = self.config.get("user_id")
        if not uid:
            return {"ok": False, "fehler": "Wähle zuerst deinen Account."}
        if rad not in GLUECKSRAEDER:
            return {"ok": False, "fehler": "Unbekanntes Rad."}
        if frei:
            with self.lock:
                if self.freispiele(uid) < 1:
                    return {"ok": False, "fehler": "Du hast keine Free Spins mehr."}
            einsatz = guthaben = 1
        try:
            einsatz, guthaben = int(einsatz), int(guthaben)
        except (TypeError, ValueError):
            return {"ok": False, "fehler": "Ungültiger Einsatz."}
        if einsatz < 1:
            return {"ok": False, "fehler": "Setz mindestens 1 Ticket."}
        if einsatz > guthaben:
            return {"ok": False, "fehler": "So viele Tickets hast du nicht."}
        felder = GLUECKSRAEDER[rad]["felder"]
        feld = secrets.randbelow(len(felder))
        mult = felder[feld]
        gewinn = int(einsatz * mult)   # abgerundet
        did = secrets.token_hex(6)
        with self.lock:
            self.spiele_stand["rad"].setdefault(str(uid), {})[did] = [rad, einsatz, gewinn, datetime.now(timezone.utc).isoformat()] + ([1] if frei else [])
            speichere_json("spiele_stand.json", self.spiele_stand)
        self.stoss("spiele")
        self.sync_jetzt.set()
        return {"ok": True, "feld": feld, "mult": mult, "gewinn": gewinn, "einsatz": einsatz, "id": did, "frei": bool(frei)}

    def bingo_melden(self, eintraege):
        with self.lock:
            neu = self._mischen("bingo", self.spiele_stand["bingo"], eintraege or {})
            if neu:
                speichere_json("spiele_stand.json", self.spiele_stand)
        if neu:
            self.stoss("spiele")
            self.sync_jetzt.set()
        return neu

    def rangliste_zuruecksetzen(self):
        """Nur Itz_0xy: Rangliste für alle leeren. Alles vor diesem Moment zählt diese Woche nicht mehr."""
        if self.config.get("user_id") not in BELOHNUNG_ERLAUBT:
            return {"ok": False, "fehler": "Nur Itz_0xy darf die Rangliste zurücksetzen."}
        if not self.gh_token():
            return {"ok": False, "fehler": "Es ist kein GitHub-Token eingetragen (konten.json)."}
        inhalt = {"zeit": datetime.now(timezone.utc).isoformat(), "von": self.config.get("name")}
        try:
            gid = self._gist_finden()
            self.gh(f"https://api.github.com/gists/{gid}", methode="PATCH", daten={"files": {
                "reset.json": {"content": json.dumps(inhalt)}, GIST_DATEI: {"content": "[]"}}})
        except ApiFehler as e:
            return {"ok": False, "fehler": "GitHub-Token ungültig oder ohne Recht „gist“" if e.status in (401, 403, 404) else f"Fehler {e.status}"}
        except Exception as e:
            return {"ok": False, "fehler": f"keine Verbindung ({fehler_kurz(e)})"}
        with self.lock:
            self.manuell_reset = inhalt
            self.woche = []
            self.rangliste = self.berechne_rangliste([])
        speichere_json("reset_cache.json", inhalt)
        speichere_json("woche_cache.json", [])
        self.wochenstand_merken()   # neuer, leerer Wochenstand: Punkte/Tickets von vor dem Reset zählen nicht mehr
        self.stoss("rangliste")
        self.sync_jetzt.set()
        return {"ok": True}

    def belohnung_speichern(self, belohnung):
        if self.config.get("user_id") not in BELOHNUNG_ERLAUBT:
            return {"ok": False, "fehler": "Nur Itz_0xy darf Belohnungen festlegen."}
        if not self.gh_token():
            return {"ok": False, "fehler": "Es ist kein GitHub-Token eingetragen (konten.json oder Einstellungen)."}
        inhalt = {"platz": {"1": str(belohnung.get("1") or "").strip()[:30]},
                  "notiz": str(belohnung.get("notiz") or "").strip()[:200],
                  "von": self.config.get("name"), "zeit": datetime.now(timezone.utc).isoformat()}
        try:
            gid = self._gist_finden()
            self.gh(f"https://api.github.com/gists/{gid}", methode="PATCH",
                    daten={"files": {"belohnung.json": {"content": json.dumps(inhalt, ensure_ascii=False)}}})
        except ApiFehler as e:
            return {"ok": False, "fehler": "GitHub-Token ungültig oder ohne Recht „gist“" if e.status in (401, 403, 404) else f"Fehler {e.status}"}
        except Exception as e:
            return {"ok": False, "fehler": f"keine Verbindung ({fehler_kurz(e)})"}
        with self.lock:
            self.belohnung = inhalt
        speichere_json("belohnung_cache.json", inhalt)
        self.stoss("rangliste")
        return {"ok": True}

    def _schleife_rangliste(self):
        time.sleep(6)
        while True:
            try:
                self.rangliste_runde()
            except Exception:
                traceback.print_exc()
            self.sync_jetzt.wait(SYNC_INTERVALL)
            if self.sync_jetzt.is_set():
                self.sync_jetzt.clear()
                time.sleep(5)   # kurz sammeln, falls mehrere Hatches auf einmal kommen

    def _schleife_spieler(self):
        time.sleep(8)
        while True:
            try:
                self.spieler_runde()
            except Exception:
                traceback.print_exc()
            self.spieler_jetzt.wait(300)
            self.spieler_jetzt.clear()

    def _schleife_bilder(self):
        while True:
            try:
                self.bilder_runde()
            except Exception:
                traceback.print_exc()
            time.sleep(1.5)

    # ------------------------------------------------ Einstellungen
    def suche_spieler(self, eingabe):
        eingabe = (eingabe or "").strip()
        if not eingabe:
            raise ValueError("Bitte Roblox-Namen oder ID eingeben.")
        if eingabe.isdigit():
            d = http_json(f"https://users.roblox.com/v1/users/{eingabe}")
            return int(d["id"]), d["name"], d.get("displayName") or d["name"]
        d = http_json("https://users.roblox.com/v1/usernames/users",
                      daten={"usernames": [eingabe], "excludeBannedUsers": False})
        treffer = (d.get("data") or [])
        if not treffer:
            raise ValueError(f"Roblox-Spieler „{eingabe}“ nicht gefunden.")
        t = treffer[0]
        return int(t["id"]), t["name"], t.get("displayName") or t["name"]

    def avatar_url(self, uid, art="avatar-headshot"):
        """art: "avatar-headshot" (Kopf) oder "avatar" (ganzer Körper, 10.5.4 für die Adventure-Karte)"""
        try:
            d = http_json(f"https://thumbnails.roblox.com/v1/users/{art}?" +
                          urllib.parse.urlencode({"userIds": uid, "size": "150x150", "format": "Png"}))
            return (d.get("data") or [{}])[0].get("imageUrl")
        except Exception:
            return None


# ---------------------------------------------------------------- Schnittstelle für die Oberfläche
class Api:
    def __init__(self, tracker):
        self._t = tracker

    def daten(self, versionen):
        """Liefert nur, was sich seit den übergebenen Versionen geändert hat."""
        t = self._t
        versionen = dict(versionen or {})
        antwort = {"version": dict(t.version), "status": dict(t.status)}
        # 10.16.4: Beim Start zuerst nur das Leichte schicken (Konten, Hatches, Rangliste ...), damit die
        # Oberfläche sofort aufgeht. Die großen Teile kommen beim nächsten Abruf (Version -1 = noch nicht geholt).
        leicht = versionen.pop("leicht", False)
        if leicht:
            _update_log("Oberfläche bereit, Konten werden geschickt")
            for k in ("spiele", "pets", "bilder", "index", "spieler"):
                versionen[k] = t.version.get(k)
                antwort["version"][k] = -1
        with t.lock:
            if versionen.get("config") != t.version["config"]:
                c = dict(t.config)
                c.pop("token", None)
                c["hat_github"] = bool(c.pop("github_token", ""))
                c["gruppen_github"] = bool(t.gh_gruppe)
                c["darf_belohnen"] = c.get("user_id") in BELOHNUNG_ERLAUBT
                c["hat_token"] = bool(t.token())
                antwort["config"] = c
                antwort["konten"] = [
                    {"id": uid, **(t.profile.get(str(uid)) or {}),
                     "name": (t.profile.get(str(uid)) or {}).get("name") or next((k["name"] for k in t.konten if k["id"] == uid), str(uid)),
                     "gruppe": any(k["id"] == uid for k in t.konten), "eigen": uid == t.config.get("user_id")}
                    for uid in t.beobachtet()
                ]
                antwort["gruppe"] = [{"id": k["id"], "name": k["name"]} for k in t.konten]
            if versionen.get("pets") != t.version["pets"]:
                antwort["pets"] = [
                    {"name": n, "slug": slug(n), "rar": (i.get("rarity") or "").lower(),
                     "kat": i.get("category") or "", "stufen": sum(1 for b in (i.get("images") or []) if b) or 1,
                     "bild": self._t.asset_id(n),
                     # Bilder der weiteren Stufen (Golden, Toxic, Galaxy …) für den Index
                     "bilder": [(b or "").replace("rbxassetid://", "") for b in (i.get("images") or [])][1:] or None}
                    for n, i in t.pets.items()
                ]
            if versionen.get("hatches") != t.version["hatches"]:
                antwort["hatches"] = {
                    str(uid): [{**e, "rar": t.rar(e["name"]), "wert": t.wert(e["name"], e["tier"], e["shiny"]),
                                "spezial": t.spezial(e["name"], e["tier"], e["shiny"]), "bild": t.asset_id(e["name"], e["tier"])}
                               for e in (t.verlauf.get(str(uid)) or [])[:60]]
                    for uid in t.beobachtet()
                }
            if versionen.get("index") != t.version["index"]:
                antwort["index"] = sorted(t.index)
                antwort["index_neu"] = [{**n, "text": t.index_text(n["eintrag"])} for n in t.index_neu[:30]]
                antwort["index_zeit"] = t.index_zeit
            if versionen.get("sync") != t.version["sync"]:
                antwort["sync"] = dict(t.sync_info or {})
                antwort["zeit_offset"] = t.zeit_offset
            if versionen.get("spiele") != t.version["spiele"]:
                with t.lock:
                    delta = t.spiele_paket(versionen.get("spiele_basis"))
                    if delta is None:
                        antwort["spiele"] = json.loads(json.dumps(t.spiele_stand))
                    else:
                        antwort["spiele_delta"] = delta
                antwort["raeder"] = GLUECKSRAEDER
                antwort["advent"] = ADVENT_SPINS
            if versionen.get("rangliste") != t.version["rangliste"]:
                rang = dict(t.rangliste or {})
                rang.setdefault("zaehlt_ab", t.zaehlt_ab().isoformat())   # auch schon vor dem ersten Abgleich (Reset-Knopf beachten)
                rang["spieler"] = [{**sp, "bild": t.asset_id(sp.get("best_name", ""), int(sp.get("best_tier") or 1))}
                                   for sp in rang.get("spieler") or []]
                antwort["rangliste"] = {"daten": rang, "belohnung": t.belohnung or {}, "status": t.rangliste_status}
            if versionen.get("spieler") != t.version["spieler"]:
                antwort["spieler"] = {}
                for uid, d in t.spieler.items():
                    st = d.get("stats") or {}
                    antwort["spieler"][uid] = {
                        "zeit": d.get("zeit"),
                        "teams": {name: t.team_gruppen(liste, int(uid)) for name, liste in (d.get("teams") or {}).items()},
                        "teamgroesse": {name: len(liste) for name, liste in (d.get("teams") or {}).items()},
                        "stats": stats_zeilen(st),
                        "rarities": {k: v for k, v in (st.get("rarities") or {}).items()},
                        "eier": [(n, v, gross_zahl(v) if v >= 1000 else str(int(v))) for n, v in sorted(
                            ((n, v) for n, v in (st.get("eggs") or {}).items() if isinstance(v, (int, float))),
                            key=lambda e: -e[1])[:8]],
                    }
            if versionen.get("bilder") != t.version["bilder"]:
                antwort["bilder"] = {**t.bilder, **{"sonder:" + n: u for n, u in SONDER_BILDER.items()}}
            if versionen.get("update") != t.version["update"]:
                antwort["update"] = {**t.update, "aktuell": VERSION, "eingerichtet": bool(UPDATE_REPO),
                                     "exe": bool(getattr(sys, "frozen", False))}
        antwort["version"]["spiele_basis"] = "neu" if leicht else t._sp_basis   # leicht: beim nächsten Mal alles voll schicken
        return antwort

    def speichere(self, eingabe):
        t = self._t
        konto = str(eingabe.get("konto") or "manuell")
        gruppe = next((k for k in t.konten if str(k["id"]) == konto), None)
        try:
            if gruppe:
                uid, name, anzeige = t.suche_spieler(str(gruppe["id"]))
            else:
                uid, name, anzeige = t.suche_spieler(eingabe.get("spieler"))
        except ValueError as e:
            return {"ok": False, "fehler": str(e)}
        except Exception as e:
            return {"ok": False, "fehler": f"Roblox nicht erreichbar ({type(e).__name__})."}
        with t.lock:
            neuer_spieler = uid != t.config.get("user_id")
            t.config.update({
                "user_id": uid, "name": name, "anzeige": anzeige, "avatar": t.avatar_url(uid),
                "benachrichtigen": list(eingabe.get("benachrichtigen") or []),
                "index_benachrichtigen": bool(eingabe.get("index_benachrichtigen")),
                "ton": bool(eingabe.get("ton")), "alle_melden": bool(eingabe.get("alle_melden")),
            })
            if not gruppe and eingabe.get("token"):
                t.config["token"] = eingabe["token"].strip()
            if eingabe.get("github_token") and uid in BELOHNUNG_ERLAUBT:
                t.config["github_token"] = eingabe["github_token"].strip()
            if neuer_spieler:
                t.index, t.index_neu = set(), []
                speichere_json("index.json", [])
                speichere_json("index_neu.json", [])
            speichere_json("einstellungen.json", t.config)
        threading.Thread(target=t.lade_profile, daemon=True).start()
        t.stoss("config", "hatches", "index")
        t.index_jetzt.set()
        return {"ok": True, "name": name, "anzeige": anzeige}

    def update_pruefen(self):
        threading.Thread(target=self._t.update_pruefen, daemon=True).start()
        return True

    def update_installieren(self):
        threading.Thread(target=self._t.update_installieren, daemon=True).start()
        return True

    def rangliste_aktualisieren(self):
        self._t.sync_jetzt.set()
        return True

    def belohnung_speichern(self, belohnung):
        return self._t.belohnung_speichern(belohnung or {})

    def rangliste_zuruecksetzen(self):
        return self._t.rangliste_zuruecksetzen()

    def bingo_melden(self, eintraege):
        return self._t.bingo_melden(eintraege)

    def rad_drehen(self, rad, einsatz, guthaben, frei=False):
        return self._t.rad_drehen(rad, einsatz, guthaben, bool(frei))

    def advent_oeffnen(self, tag):
        return self._t.advent_oeffnen(tag)

    def admin_tickets(self, uids, betrag, grund):
        return self._t.admin_tickets(uids, betrag, grund)

    def admin_reset(self, teil):
        return self._t.admin_reset(teil)

    def bj_start(self, einsatz, guthaben):
        return self._t.bj_start(einsatz, guthaben)

    def bj_aktion(self, aktion):
        return self._t.bj_aktion(aktion)

    def bj_aktuell(self):
        return self._t.bj_aktuell()

    def battle_ereignis(self, raum, typ, daten):
        return self._t.battle_ereignis(raum, typ, daten)

    def crash_ereignis(self, runde, typ, daten):
        return self._t.crash_ereignis(runde, typ, daten)

    def schiffe_ereignis(self, raum, typ, daten):
        return self._t.schiffe_ereignis(raum, typ, daten)

    def turm_ereignis(self, raum, typ, daten):
        return self._t.turm_ereignis(raum, typ, daten)

    def battle_ping(self):
        """Battle-Seite ist offen (oder man wartet in einem Raum): schnell abgleichen."""
        self._t.battle_schnell_bis = time.time() + 20
        return True

    def battle_melden(self, titel, text):
        self._t.melde(str(titel)[:60], str(text)[:200])
        return True

    def spiel_merken(self, schluessel, wert):
        """Minispiele merken sich hier kleine Dinge (bleibt nach dem Neustart erhalten)."""
        t = self._t
        with t.lock:
            spiele = dict(t.config.get("spiele") or {})
            spiele[str(schluessel)[:80]] = wert
            if len(spiele) > 200:   # alte Einträge wegwerfen
                spiele = dict(list(spiele.items())[-200:])
            t.config["spiele"] = spiele
            speichere_json("einstellungen.json", t.config)
        return True

    def einstellung(self, name, wert):
        """Kleine Einstellungen direkt aus der Oberfläche (ohne Speichern-Knopf)."""
        if name not in ("teams_stapeln", "bewegung"):
            return False
        t = self._t
        with t.lock:
            t.config[name] = bool(wert)
            speichere_json("einstellungen.json", t.config)
        return True

    def spieler_aktualisieren(self):
        self._t.spieler_jetzt.set()
        return True

    def index_aktualisieren(self):
        self._t.index_jetzt.set()
        return True

    def test_benachrichtigung(self):
        self._t.melde("🔥 Test: Secret Golden Flower Griffin", "1/99,999 · Serial #943 · 8.8De")
        return True

    def bilder_anfordern(self, ids):
        self._t.wuensche_bild([str(i) for i in ids or [] if i])
        return True

    def link(self, url):
        if url.startswith("https://"):
            webbrowser.open(url)
        return True


def _icon_arg():
    """Fenster-Icon (1337), liegt neben app.py bzw. in der exe."""
    icon = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "icon.ico")
    try:
        import inspect
        import webview
        kann = "icon" in inspect.signature(webview.start).parameters   # erst ab pywebview 6
    except Exception:
        kann = False
    return {"icon": icon} if kann and os.path.exists(icon) else {}


def _update_log(text):
    """10.16.4: Zeitstempel ins Update-Log (%TEMP%\\hatchtracker_update.log), falls gerade ein Update lief."""
    try:
        log = os.path.join(tempfile.gettempdir(), "hatchtracker_update.log")
        if os.path.exists(log) and time.time() - os.path.getmtime(log) < 600:
            with open(log, "a", encoding="utf-8") as f:
                f.write(f"{time.strftime('%H:%M:%S')} {text}\n")
    except Exception:
        pass


def _alte_exe_aufraeumen():
    """10.16.5: Beim Update zur Seite geschobene alte exe-Dateien löschen (sobald das alte Programm ganz zu ist)."""
    if not getattr(sys, "frozen", False):
        return
    import glob
    for _ in range(12):
        reste = glob.glob(sys.executable + ".*.alt")
        for d in reste:
            try:
                os.remove(d)
            except OSError:
                pass
        if not glob.glob(sys.executable + ".*.alt"):
            return
        time.sleep(10)


def main():
    _update_log(f"neue Version {VERSION} läuft (Python gestartet)")
    threading.Thread(target=_alte_exe_aufraeumen, daemon=True).start()
    import webview
    from ui import HTML
    try:
        from logo_daten import LOGO
    except ImportError:
        LOGO = ""
    tracker = Tracker()
    tracker.starte()
    # WebView2 nimmt per html= nur bis 2 MB an (mit Logo + Item-Grafiken sind wir drüber) -> als Datei laden
    seite = pfad("oberflaeche.html")
    # 10.16: Logo als eigene Datei -> erscheint sofort, die Seite ist ~0,75 MB kleiner
    try:
        if LOGO.startswith("data:") and "," in LOGO:
            import base64
            with open(pfad("logo.gif"), "wb") as f:
                f.write(base64.b64decode(LOGO.split(",", 1)[1]))
    except Exception:
        traceback.print_exc()
    with open(seite, "w", encoding="utf-8") as f:
        f.write(HTML.replace("%%LOGO%%", ""))
    tracker.fenster = webview.create_window(f"1337 Tracker {VERSION}", url=seite, js_api=Api(tracker),
                                            width=1280, height=820, min_size=(900, 600), background_color="#000000")
    _update_log("Fenster wird geöffnet")
    webview.start(debug="--debug" in sys.argv, **_icon_arg())


if __name__ == "__main__":
    main()
