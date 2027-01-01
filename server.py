import base64
from collections import defaultdict, deque
import hashlib
import hmac
import io
import json
import os
import sqlite3
import re
import datetime
import random
import difflib
import secrets
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from google import genai
from google.genai import types
from morfologia import analizza_voce, coniuga_verbo

os.chdir(os.path.dirname(os.path.abspath(__file__)))

app = FastAPI(title="teIGa API", docs_url=None, redoc_url=None, openapi_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

_RATE_BUCKETS = defaultdict(deque)
_RATE_LOCK = threading.Lock()


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "")
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _controlla_rate_limit(request: Request, gruppo: str, max_req: int, finestra_sec: int):
    ip = _client_ip(request)
    chiave = f"{gruppo}:{ip}"
    ora = time.time()
    limite_inf = ora - finestra_sec
    with _RATE_LOCK:
        if len(_RATE_BUCKETS) > 1000:
            scadute = [k for k, dq in _RATE_BUCKETS.items() if not dq or dq[-1] < ora - 3600]
            for k in scadute:
                del _RATE_BUCKETS[k]
        dq = _RATE_BUCKETS[chiave]
        while dq and dq[0] < limite_inf:
            dq.popleft()
        if len(dq) >= max_req:
            raise HTTPException(
                status_code=429,
                detail="Troppe richieste ravvicinate. Attendi qualche secondo e riprova.",
            )
        dq.append(ora)


def _hash_password(pwd: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", pwd.encode("utf-8"), salt.encode("utf-8"), 120000)
    return f"pbkdf2_sha256$120000${salt}${dk.hex()}"


def _verifica_password(pwd_inserita: str, valore_db: str):
    if not valore_db:
        return False, False
    if valore_db.startswith("pbkdf2_sha256$"):
        try:
            _, iters_s, salt, hex_hash = valore_db.split("$", 3)
            dk = hashlib.pbkdf2_hmac("sha256", pwd_inserita.encode("utf-8"), salt.encode("utf-8"), int(iters_s))
            return hmac.compare_digest(dk.hex(), hex_hash), False
        except (ValueError, TypeError):
            return False, False
    return hmac.compare_digest(valore_db, pwd_inserita), True


if not os.path.exists("esempi_wiki.json"):
    raise RuntimeError("Manca esempi_wiki.json! Esegui prima: python prepara_dati.py")

with open("esempi_wiki.json", "r", encoding="utf-8") as f:
    ESEMPI_WIKI = json.load(f)
for item in ESEMPI_WIKI:
    item["peso"] = 2

if os.path.exists("miei_esempi.json"):
    try:
        with open("miei_esempi.json", "r", encoding="utf-8") as f:
            MIEI_ESEMPI = json.load(f)
        for item in MIEI_ESEMPI:
            item["peso"] = 1 if item.get("titolo") == "Nuovo Dizionario (.docx)" else 5
        ESEMPI_WIKI.extend(MIEI_ESEMPI)
        print(f">>> Caricati {len(MIEI_ESEMPI)} esempi extra.", flush=True)
    except Exception as e:
        print(f">>> Avviso miei_esempi.json: {e}", flush=True)

if os.path.exists("metafore.json"):
    try:
        with open("metafore.json", "r", encoding="utf-8") as f:
            METAFORE = json.load(f)
        for item in METAFORE:
            item["peso"] = 3
        ESEMPI_WIKI.extend(METAFORE)
        print(f">>> Caricate {len(METAFORE)} metafore e modi di dire.", flush=True)
    except Exception as e:
        print(f">>> Avviso metafore.json: {e}", flush=True)

PROVERBI_FRISONI = []
if os.path.exists("proverbi_frisoni.json"):
    try:
        with open("proverbi_frisoni.json", "r", encoding="utf-8") as f:
            PROVERBI_FRISONI = json.load(f)
        print(f">>> Caricati {len(PROVERBI_FRISONI)} proverbi Frisoni (1910).", flush=True)
    except Exception as e:
        print(f">>> Avviso proverbi_frisoni.json: {e}", flush=True)

PAROLE_GATTO = ["belìn", "móssa", "mossa", "mèrda", "càsso", "casso", "cû", "balle", "cogge", "cógge"]
if os.path.exists("parole_del_gatto.json"):
    try:
        with open("parole_del_gatto.json", "r", encoding="utf-8") as f:
            PAROLE_GATTO = [str(w).strip().lower() for w in json.load(f) if str(w).strip()]
        print(f">>> Caricate {len(PAROLE_GATTO)} parole del gatto.", flush=True)
    except Exception as e:
        print(f">>> Avviso parole_del_gatto.json: {e}", flush=True)

FRASI_LETTURA = []
if os.path.exists("frasi_lettura_pronte.json"):
    try:
        with open("frasi_lettura_pronte.json", "r", encoding="utf-8") as f:
            raw_fl = json.load(f)
        for idx, item in enumerate(raw_fl, 1):
            lij = (item.get("zen") or item.get("lij") or "").strip()
            if lij:
                FRASI_LETTURA.append({
                        "id": int(item.get("id", idx)),
                        "lij": lij,
                        "it": (item.get("it") or "").strip(),
                        "es": (item.get("es") or "").strip(),
                        "fr": (item.get("fr") or "").strip(),
                        "en": (item.get("en") or "").strip(),
                    })
        print(f">>> Caricate {len(FRASI_LETTURA)} frasi di lettura.", flush=True)
    except Exception as e:
        print(f">>> Avviso frasi_lettura_pronte.json: {e}", flush=True)

if not FRASI_LETTURA:
    for idx, ex in enumerate(ESEMPI_WIKI[:600], 1):
        lij = (ex.get("lij") or "").strip()
        if 18 <= len(lij) <= 200:
            FRASI_LETTURA.append({"id": idx, "lij": lij, "it": (ex.get("it") or "").strip()})

VERBI_CONIUGATI = {}
if os.path.exists("verbi_coniugati.json"):
    try:
        with open("verbi_coniugati.json", "r", encoding="utf-8") as f:
            VERBI_CONIUGATI = json.load(f)
        print(f">>> Caricati {len(VERBI_CONIUGATI)} verbi coniugati.", flush=True)
    except Exception as e:
        print(f">>> Avviso verbi_coniugati.json: {e}", flush=True)

TABELLE_VERBI = {}
if os.path.exists("tabelle_verbi_bampi.json"):
    try:
        with open("tabelle_verbi_bampi.json", "r", encoding="utf-8") as f:
            TABELLE_VERBI = json.load(f)
        print(f">>> Caricate {len(TABELLE_VERBI)} tabelle verbi complete.", flush=True)
    except Exception as e:
        print(f">>> Avviso tabelle_verbi_bampi.json: {e}", flush=True)

with open("glossario.json", "r", encoding="utf-8") as f:
    GLOSSARIO_TIG = json.load(f)

GLOSSARIO_EXTRA = {}
if os.path.exists("mio_glossario.json"):
    try:
        with open("mio_glossario.json", "r", encoding="utf-8") as f:
            GLOSSARIO_EXTRA = json.load(f)
        print(f">>> Caricati {len(GLOSSARIO_EXTRA)} lemmi extra.", flush=True)
    except Exception as e:
        print(f">>> Avviso mio_glossario.json: {e}", flush=True)

SOGLIA_VOTO_BASSO = int(os.environ.get("SOGLIA_VOTO_BASSO", "6"))
REGOLE_EXTRA = []
TRADUZIONI_BOCCIATE = []
GRAFIE_CORRETTE_FISSATE = {}
FRASI_SEGNALATE_IDS = set()
PRIORITA_FONTE = {"SezioneSegreta": 0, "TIG": 1, "Extra": 2}
_COOLDOWN_MODELLI = {}
_TRAD_CACHE = {}
_TRAD_CACHE_LOCK = threading.Lock()
_PONTE_IT_CACHE = {}


def _svuota_trad_cache():
    with _TRAD_CACHE_LOCK:
        _TRAD_CACHE.clear()

STOPWORDS_IT = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "di", "a", "da", "in", "con", "su",
    "per", "tra", "fra", "e", "o", "ma", "che", "è", "sono", "ha", "hanno", "si", "del", "della",
    "dei", "delle", "al", "alla", "nel", "nella", "dal", "dalla", "col", "sul", "sulla", "non", "più", "come", "dove",
    "l", "c", "d", "n", "s", "t", "m", "v", "all", "dell", "nell", "sull", "dall", "quest", "quell",
    "mi", "ti", "ci", "vi", "me", "te", "se", "ne", "li"
}
STOPWORDS_LIJ = {
    "o", "a", "i", "e", "un", "n", "na", "de", "da", "in", "con",
    "pe", "into", "inta", "inte", "do", "di", "che", "l", "gh", "ch", "d", "s", "t", "no", "ma"
}

IRREGOLARI_IT = {
    "sono": ["essere"], "sei": ["essere"], "siamo": ["essere"], "siete": ["essere"],
    "ero": ["essere"], "eri": ["essere"], "era": ["essere"], "eravamo": ["essere"], "eravate": ["essere"], "erano": ["essere"],
    "fui": ["essere"], "fosti": ["essere"], "fu": ["essere"], "fummo": ["essere"], "foste": ["essere"], "furono": ["essere"],
    "saro": ["essere"], "sarai": ["essere"], "sara": ["essere"], "saremo": ["essere"], "sarete": ["essere"], "saranno": ["essere"],
    "sarei": ["essere"], "saresti": ["essere"], "sarebbe": ["essere"], "saremmo": ["essere"], "sareste": ["essere"], "sarebbero": ["essere"],
    "sia": ["essere"], "siamo_cong": ["essere"], "siate": ["essere"], "siano": ["essere"], "fossi": ["essere"], "fosse": ["essere"], "fossimo": ["essere"], "fossero": ["essere"],
    "stato": ["essere", "stare"], "stata": ["essere", "stare"], "stati": ["essere", "stare"], "state": ["essere", "stare"],
    "sto": ["stare"], "stai": ["stare"], "sta": ["stare"], "stiamo": ["stare"], "state_v": ["stare"], "stanno": ["stare"],
    "stia": ["stare"], "stiano": ["stare"], "stavo": ["stare"], "stava": ["stare"], "stavano": ["stare"],
    "stetti": ["stare"], "stette": ["stare"], "stettero": ["stare"], "staro": ["stare"], "starai": ["stare"], "stara": ["stare"], "starei": ["stare"], "starebbe": ["stare"],
    "ho": ["avere"], "hai": ["avere"], "ha": ["avere"], "abbiamo": ["avere"], "avete": ["avere"], "hanno": ["avere"],
    "avevo": ["avere"], "avevi": ["avere"], "aveva": ["avere"], "avevamo": ["avere"], "avevano": ["avere"], "avuto": ["avere"],
    "ebbi": ["avere"], "avesti": ["avere"], "ebbe": ["avere"], "avemmo": ["avere"], "ebbero": ["avere"],
    "abbia": ["avere"], "abbiate": ["avere"], "abbiano": ["avere"], "avessi": ["avere"], "avesse": ["avere"], "avessero": ["avere"],
    "avro": ["avere"], "avrai": ["avere"], "avra": ["avere"], "avremo": ["avere"], "avrete": ["avere"], "avranno": ["avere"],
    "avrei": ["avere"], "avresti": ["avere"], "avrebbe": ["avere"], "avremmo": ["avere"], "avrebbero": ["avere"],
    "so": ["sapere"], "sai": ["sapere"], "sa": ["sapere"], "sappiamo": ["sapere"], "sapete": ["sapere"], "sanno": ["sapere"],
    "sappia": ["sapere"], "sappiano": ["sapere"], "sapevo": ["sapere"], "sapevi": ["sapere"], "sapeva": ["sapere"], "sapevamo": ["sapere"], "sapevano": ["sapere"], "saputo": ["sapere"],
    "seppi": ["sapere"], "seppe": ["sapere"], "seppero": ["sapere"], "sapro": ["sapere"], "saprai": ["sapere"], "sapra": ["sapere"], "saprei": ["sapere"], "saprebbe": ["sapere"],
    "vado": ["andare"], "vai": ["andare"], "va": ["andare"], "andiamo": ["andare"], "andate": ["andare"], "vanno": ["andare"],
    "vada": ["andare"], "vadano": ["andare"], "andato": ["andare"], "andata": ["andare"], "andati": ["andare"], "andate": ["andare"],
    "andro": ["andare"], "andrai": ["andare"], "andra": ["andare"], "andremo": ["andare"], "andrete": ["andare"], "andranno": ["andare"],
    "andrei": ["andare"], "andresti": ["andare"], "andrebbe": ["andare"], "andremmo": ["andare"], "andrebbero": ["andare"], "vacci": ["andare"],
    "faccio": ["fare"], "fai": ["fare"], "fa": ["fare"], "facciamo": ["fare"], "fate": ["fare"], "fanno": ["fare"],
    "faccia": ["fare"], "facciano": ["fare"], "fatto": ["fare"], "fatta": ["fare"], "fatti": ["fare"], "fatte": ["fare"],
    "facevo": ["fare"], "faceva": ["fare"], "facevano": ["fare"], "feci": ["fare"], "fece": ["fare"], "fecero": ["fare"],
    "faro": ["fare"], "farai": ["fare"], "fara": ["fare"], "faremo": ["fare"], "faranno": ["fare"], "farei": ["fare"], "farebbe": ["fare"],
    "fammi": ["fare"], "fallo": ["fare"], "falla": ["fare"], "fatelo": ["fare"],
    "voglio": ["volere"], "vuoi": ["volere"], "vuole": ["volere"], "vogliamo": ["volere"], "volete": ["volere"], "vogliono": ["volere"],
    "voglia": ["volere"], "vogliano": ["volere"], "voluto": ["volere"], "volli": ["volere"], "volle": ["volere"], "vollero": ["volere"],
    "vorro": ["volere"], "vorrai": ["volere"], "vorra": ["volere"], "vorrei": ["volere"], "vorresti": ["volere"], "vorrebbe": ["volere"], "vorremmo": ["volere"], "vorrebbero": ["volere"],
    "posso": ["potere"], "puoi": ["potere"], "puo": ["potere"], "possiamo": ["potere"], "potete": ["potere"], "possono": ["potere"],
    "possa": ["potere"], "possano": ["potere"], "potuto": ["potere"], "potro": ["potere"], "potrai": ["potere"], "potra": ["potere"],
    "potrei": ["potere"], "potresti": ["potere"], "potrebbe": ["potere"], "potremmo": ["potere"], "potrebbero": ["potere"],
    "devo": ["dovere"], "debbo": ["dovere"], "devi": ["dovere"], "deve": ["dovere"], "dobbiamo": ["dovere"], "dovete": ["dovere"], "devono": ["dovere"], "debbono": ["dovere"],
    "debba": ["dovere"], "debbano": ["dovere"], "dovuto": ["dovere"], "dovro": ["dovere"], "dovrai": ["dovere"], "dovra": ["dovere"],
    "dovrei": ["dovere"], "dovresti": ["dovere"], "dovrebbe": ["dovere"], "dovremmo": ["dovere"], "dovrebbero": ["dovere"],
    "dico": ["dire"], "dici": ["dire"], "dice": ["dire"], "diciamo": ["dire"], "dite": ["dire"], "dicono": ["dire"],
    "dica": ["dire"], "dicano": ["dire"], "detto": ["dire"], "detta": ["dire"], "dicevo": ["dire"], "diceva": ["dire"],
    "dissi": ["dire"], "disse": ["dire"], "dissero": ["dire"], "diro": ["dire"], "dirai": ["dire"], "dira": ["dire"], "direi": ["dire"], "direbbe": ["dire"],
    "dimmi": ["dire"], "dillo": ["dire"], "dilla": ["dire"], "ditelo": ["dire"],
    "vengo": ["venire"], "vieni": ["venire"], "viene": ["venire"], "veniamo": ["venire"], "venite": ["venire"], "vengono": ["venire"],
    "venga": ["venire"], "vengano": ["venire"], "venuto": ["venire"], "venuta": ["venire"], "venuti": ["venire"], "venute": ["venire"],
    "venni": ["venire"], "venne": ["venire"], "vennero": ["venire"], "verro": ["venire"], "verrai": ["venire"], "verra": ["venire"], "verrei": ["venire"], "verrebbe": ["venire"],
    "vedo": ["vedere"], "vedi": ["vedere"], "vede": ["vedere"], "vediamo": ["vedere"], "vedete": ["vedere"], "vedono": ["vedere"],
    "visto": ["vedere"], "veduto": ["vedere"], "vidi": ["vedere"], "vide": ["vedere"], "videro": ["vedere"],
    "vedro": ["vedere"], "vedrai": ["vedere"], "vedra": ["vedere"], "vedrei": ["vedere"], "vedrebbe": ["vedere"],
    "do": ["dare"], "dai": ["dare"], "da": ["dare"], "diamo": ["dare"], "date": ["dare"], "danno": ["dare"], "dia": ["dare"], "diano": ["dare"],
    "dato": ["dare"], "data": ["dare"], "diedi": ["dare"], "diede": ["dare"], "diedero": ["dare"], "daro": ["dare"], "dara": ["dare"], "darei": ["dare"], "darebbe": ["dare"],
    "dammi": ["dare"], "dallo": ["dare"], "dacci": ["dare"],
    "bevo": ["bere"], "bevi": ["bere"], "beve": ["bere"], "beviamo": ["bere"], "bevete": ["bere"], "bevono": ["bere"], "bevuto": ["bere"],
    "bevvi": ["bere"], "bevve": ["bere"], "berro": ["bere"], "berra": ["bere"], "berrei": ["bere"],
    "piace": ["piacere"], "piacciono": ["piacere"], "piaceva": ["piacere"], "piaciuto": ["piacere"], "piaciute": ["piacere"], "piaciuti": ["piacere"], "piacque": ["piacere"],
    "preso": ["prendere"], "presa": ["prendere"], "presi": ["prendere"], "prese": ["prendere"], "presero": ["prendere"],
    "prendo": ["prendere"], "prendi": ["prendere"], "prende": ["prendere"], "prendiamo": ["prendere"], "prendono": ["prendere"],
    "scritto": ["scrivere"], "scritta": ["scrivere"], "scrivo": ["scrivere"], "scrivi": ["scrivere"], "scrive": ["scrivere"], "scrissi": ["scrivere"], "scrisse": ["scrivere"],
    "letto": ["leggere"], "letta": ["leggere"], "leggo": ["leggere"], "leggi": ["leggere"], "legge": ["leggere"], "lessi": ["leggere"], "lesse": ["leggere"],
    "sembrano": ["sembrare"], "sembra": ["sembrare"], "tradotto": ["tradurre"], "tradotta": ["tradurre"], "tradotti": ["tradurre"], "tradotte": ["tradurre"],
    "usato": ["usare", "adoperare"], "usata": ["usare", "adoperare"], "usati": ["usare", "adoperare"], "usate": ["usare", "adoperare"],
    "ottengo": ["ottenere"], "ottieni": ["ottenere"], "ottiene": ["ottenere"], "ottenuto": ["ottenere"],
    "rimetto": ["rimettere"], "rimetti": ["rimettere"], "rimette": ["rimettere"], "rimesso": ["rimettere"],
    "incontrato": ["incontrare"], "incontrata": ["incontrare"], "mangiato": ["mangiare"], "mangiata": ["mangiare"],
    "messo": ["mettere"], "messa": ["mettere"], "messi": ["mettere"], "messe": ["mettere"], "misi": ["mettere"], "mise": ["mettere"], "misero": ["mettere"],
    "cambiare": ["cangiâ", "cambiare"], "cambiato": ["cambiare"], "comprato": ["comprare"], "comprata": ["comprare"],
    "capito": ["capire"], "sentito": ["sentire"], "parlato": ["parlare"],
    "tengo": ["tenere"], "tieni": ["tenere"], "tiene": ["tenere"], "teniamo": ["tenere"], "tengono": ["tenere"], "tenga": ["tenere"], "tenuto": ["tenere"], "terro": ["tenere"], "terrei": ["tenere"],
    "rimango": ["rimanere"], "rimani": ["rimanere"], "rimane": ["rimanere"], "rimaniamo": ["rimanere"], "rimangono": ["rimanere"], "rimanga": ["rimanere"], "rimasto": ["rimanere"], "rimasta": ["rimanere"], "rimarro": ["rimanere"],
    "esco": ["uscire"], "esci": ["uscire"], "esce": ["uscire"], "usciamo": ["uscire"], "escono": ["uscire"], "esca": ["uscire"], "uscito": ["uscire"], "uscita": ["uscire"],
    "cado": ["cadere"], "cadi": ["cadere"], "cade": ["cadere"], "cadono": ["cadere"], "caduto": ["cadere"], "caduta": ["cadere"], "caddi": ["cadere"], "cadde": ["cadere"],
    "muoio": ["morire"], "muori": ["morire"], "muore": ["morire"], "muoiono": ["morire"], "muoia": ["morire"], "morto": ["morire"], "morta": ["morire"], "mori": ["morire"],
    "nasco": ["nascere"], "nasci": ["nascere"], "nasce": ["nascere"], "nato": ["nascere"], "nata": ["nascere"], "nati": ["nascere"], "nate": ["nascere"], "nacque": ["nascere"],
    "apro": ["aprire"], "apri": ["aprire"], "apre": ["aprire"], "aperto": ["aprire"], "aperta": ["aprire"],
    "chiudo": ["chiudere"], "chiudi": ["chiudere"], "chiude": ["chiudere"], "chiuso": ["chiudere"], "chiusa": ["chiudere"],
    "corro": ["correre"], "corri": ["correre"], "corre": ["correre"], "corso": ["correre"], "corsa": ["correre"], "corsi": ["correre"], "corse": ["correre"],
    "rido": ["ridere"], "ridi": ["ridere"], "ride": ["ridere"], "riso": ["ridere"], "risi": ["ridere"], "rise": ["ridere"],
    "conosco": ["conoscere"], "conosci": ["conoscere"], "conosce": ["conoscere"], "conosciuto": ["conoscere"], "conobbi": ["conoscere"], "conobbe": ["conoscere"],
    "rispondo": ["rispondere"], "rispondi": ["rispondere"], "risponde": ["rispondere"], "risposto": ["rispondere"], "risposi": ["rispondere"], "rispose": ["rispondere"],
    "chiesto": ["chiedere"], "chiedo": ["chiedere"], "chiedi": ["chiedere"], "chiede": ["chiedere"], "chiesi": ["chiedere"], "chiese": ["chiedere"],
    "vivo": ["vivere"], "vivi": ["vivere"], "vive": ["vivere"], "vivono": ["vivere"], "vissuto": ["vivere"], "vissuta": ["vivere"], "vissi": ["vivere"], "visse": ["vivere"],
    "divertito": ["divertirsi"], "divertita": ["divertirsi"], "diverto": ["divertirsi"],
    "ricordo": ["ricordarsi"], "ricordi": ["ricordarsi"], "ricorda": ["ricordarsi"], "ricordato": ["ricordarsi"],
    "dimentico": ["dimenticarsi"], "dimentica": ["dimenticarsi"], "dimenticato": ["dimenticarsi"],
    "finito": ["finire"], "finita": ["finire"], "finisco": ["finire"], "finisce": ["finire"],
    "inizio": ["cominciare"], "iniziato": ["cominciare"], "comincio": ["cominciare"], "cominciato": ["cominciare"],
    "piango": ["piangere"], "piangi": ["piangere"], "piange": ["piangere"], "pianto": ["piangere"],
    "rompo": ["rompere"], "rompe": ["rompere"], "rotto": ["rompere"], "rotta": ["rompere"], "rotti": ["rompere"], "rotte": ["rompere"], "ruppi": ["rompere"], "ruppe": ["rompere"],
    "cuocio": ["cuocere"], "cuoce": ["cuocere"], "cotto": ["cuocere"], "cotta": ["cuocere"],
    "credo": ["credere"], "credi": ["credere"], "crede": ["credere"], "creduto": ["credere"],
    "cresco": ["crescere"], "cresce": ["crescere"], "cresciuto": ["crescere"], "cresciuta": ["crescere"], "crebbe": ["crescere"],
    "valgo": ["valere"], "vale": ["valere"], "valgono": ["valere"], "valga": ["valere"], "valso": ["valere"],
    "piove": ["piovere"], "pioveva": ["piovere"], "piovera": ["piovere"], "piovuto": ["piovere"], "piovve": ["piovere"],
    "raccolgo": ["raccogliere"], "raccoglie": ["raccogliere"], "raccolto": ["raccogliere"], "raccolta": ["raccogliere"],
    "nascondo": ["nascondere"], "nasconde": ["nascondere"], "nascosto": ["nascondere"], "nascosta": ["nascondere"],
    "vinco": ["vincere"], "vince": ["vincere"], "vinto": ["vincere"], "vinta": ["vincere"], "vinsi": ["vincere"], "vinse": ["vincere"],
    "succede": ["succedere"], "successo": ["succedere"], "successa": ["succedere"], "successe": ["succedere"],
    "perdo": ["perdere"], "perde": ["perdere"], "perso": ["perdere"], "persa": ["perdere"], "perduto": ["perdere"], "persi": ["perdere"], "perse": ["perdere"],
    "prometto": ["promettere"], "promette": ["promettere"], "promesso": ["promettere"],
    "scendo": ["scendere"], "scende": ["scendere"], "sceso": ["scendere"], "scesa": ["scendere"], "scesi": ["scendere"], "scese": ["scendere"],
    "salgo": ["salire"], "sale": ["salire"], "salga": ["salire"], "salito": ["salire"], "salita": ["salire"],
    "muovo": ["muovere"], "muove": ["muovere"], "mosso": ["muovere"], "mossa": ["muovere"],
    "scopro": ["scoprire"], "scopre": ["scoprire"], "scoperto": ["scoprire"], "scoperta": ["scoprire"],
    "dipingo": ["dipingere"], "dipinge": ["dipingere"], "dipinto": ["dipingere"],
    "addormentato": ["addormentarsi"], "addormentata": ["addormentarsi"],
    "siedo": ["sedersi"], "siede": ["sedersi"], "seduto": ["sedersi"], "seduta": ["sedersi"], "seduti": ["sedersi"],
    "tolgo": ["togliere"], "toglie": ["togliere"], "tolga": ["togliere"], "tolto": ["togliere"], "tolta": ["togliere"],
    "scelgo": ["scegliere"], "sceglie": ["scegliere"], "scelga": ["scegliere"], "scelto": ["scegliere"], "scelta": ["scegliere"], "scelti": ["scegliere"],
    "decido": ["decidere"], "decide": ["decidere"], "deciso": ["decidere"], "decisa": ["decidere"],
    "spingo": ["spingere"], "spinge": ["spingere"], "spinto": ["spingere"],
    "accendo": ["accendere"], "accende": ["accendere"], "acceso": ["accendere"], "accesa": ["accendere"],
    "spengo": ["spegnere"], "spegne": ["spegnere"], "spento": ["spegnere"], "spenta": ["spegnere"],
    "copro": ["coprire"], "copre": ["coprire"], "coperto": ["coprire"], "coperta": ["coprire"],
    "riempio": ["riempire"], "riempie": ["riempire"], "riempito": ["riempire"],
    "svuoto": ["svuotare"], "svuota": ["svuotare"], "svuotato": ["svuotare"],
    "smetto": ["smettere"], "smette": ["smettere"], "smesso": ["smettere"],
    "spendo": ["spendere"], "spende": ["spendere"], "speso": ["spendere"], "spesa": ["spendere"],
    "aggiungo": ["aggiungere"], "aggiunge": ["aggiungere"], "aggiunto": ["aggiungere"],
    "riesco": ["riuscire"], "riesce": ["riuscire"], "riuscito": ["riuscire"], "riuscita": ["riuscire"],
    "offendo": ["offendere"], "offende": ["offendere"], "offeso": ["offendere"],
    "vesto": ["vestirsi"], "veste": ["vestirsi"], "vestito": ["vestirsi"], "vestita": ["vestirsi"],
    "pulisco": ["pulire"], "pulisce": ["pulire"], "pulito": ["pulire"], "pulita": ["pulire"],
    "soffio": ["soffiare"], "soffia": ["soffiare"], "soffiato": ["soffiare"],
    "temo": ["temere"], "teme": ["temere"], "temuto": ["temere"],
    "arrabbio": ["arrabbiarsi"], "arrabbia": ["arrabbiarsi"], "arrabbiato": ["arrabbiarsi"], "arrabbiata": ["arrabbiarsi"],
    "preoccupo": ["preoccuparsi"], "preoccupa": ["preoccuparsi"], "preoccupato": ["preoccuparsi"], "preoccupata": ["preoccuparsi"],
    "fido": ["fidarsi"], "fida": ["fidarsi"], "fidato": ["fidarsi"],
    "costato": ["costare"], "costata": ["costare"], "costati": ["costare"], "costate": ["costare"],
    "facendo": ["fare"], "dicendo": ["dire"], "bevendo": ["bere"], "venendo": ["venire"],
    "traendo": ["trarre"], "ponendo": ["porre"], "traducendo": ["tradurre"], "producendo": ["produrre"],
    "conducendo": ["condurre"], "sedendo": ["sedersi"], "stando": ["stare"], "dando": ["dare"], "andando": ["andare"],
    "zie": ["zia"], "zii": ["zio"], "dei": ["dio"], "rei": ["reo"],
    "miei": ["mio"], "mie": ["mio"], "tuoi": ["tuo"], "tue": ["tuo"], "suoi": ["suo"], "sue": ["suo"],
    "buoi": ["bue"], "uomini": ["uomo"], "mogli": ["moglie"], "cani": ["cane"], "mani": ["mano"], "ali": ["ala"], "uova": ["uovo"],
}


def _norm_solo_accenti(s: str) -> str:
    t = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in t if not unicodedata.combining(c))


_PAROLE_GATTO_SOLO_LIJ = {"mossa", "mosse"}
_RX_AGRI_CONTESTO = re.compile(
    r"\b(?:piant[ae]|erbo|erbi|alber[oi]|ram[oia]|ramm[oi]|inest[oi]|innest[oi]|vign[ae]|vit[ei]|"
    r"oliv[oi]|uliv[oi]|fig[oi]|fic[oi]|taera|terra|orto|frut[oi]|frutt[oi]|feuggi[ae]|fogli[ae]|"
    r"giardin[oi]|pot[aà]|potar[ei]|semm[ei]|sem[ei]|agricol\w*|coltiv\w*|selvatic[oa])\b",
    re.IGNORECASE,
)
_RX_CUCINA_PORCO = re.compile(
    r"\b(?:carn[ei]|salam[me]*|presutt[oi]|prosciutt[oi]|arost[oi]|arrost[oi]|sarsiss[ae]|salsicci[ae]|"
    r"macell[oi]|allev\w*|cotolett[ae]|costolett[ae]|lard[oi]|pancett[ae]|pansett[ae]|ragu|sugo|brod[oi]|"
    r"braciol[ae]|stufat[oi]|maial[ei]|suin[oi])\b",
    re.IGNORECASE,
)


def _compila_regex_gatto():
    if not PAROLE_GATTO:
        return None, None
    esatte = sorted({w.lower() for w in PAROLE_GATTO}, key=len, reverse=True)
    senza_acc = sorted({_norm_solo_accenti(w) for w in PAROLE_GATTO if _norm_solo_accenti(w) not in _PAROLE_GATTO_SOLO_LIJ}, key=len, reverse=True)
    r_es = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in esatte) + r")\b", re.IGNORECASE)
    r_no = re.compile(r"\b(?:" + "|".join(re.escape(w) for w in senza_acc) + r")\b", re.IGNORECASE) if senza_acc else None
    return r_es, r_no


_RX_GATTO_ES, _RX_GATTO_NO = _compila_regex_gatto()


def contiene_parola_gatto(testo: str, lingua: str = "lij") -> bool:
    if not testo or not _RX_GATTO_ES:
        return False
    t_norm = _norm_solo_accenti(testo)
    trovati = set(m.group(0).lower() for m in _RX_GATTO_ES.finditer(testo))
    if _RX_GATTO_NO:
        trovati.update(m.group(0).lower() for m in _RX_GATTO_NO.finditer(t_norm))
    if lingua == "lij":
        for m in re.finditer(r"\b(?:mossa|mosse)\b", t_norm):
            # Se nel testo originale e scritta esplicitamente 'mòssa' aperta (movimento) non e volgare
            if not re.search(r"\bmòss[ae]\b", testo, re.IGNORECASE):
                trovati.add(m.group(0).lower())
    elif lingua == "it":
        # In italiano 'mossa/mosse' e normale, non scatta salvo forma genovese esplicita 'móssa'
        trovati.discard("mossa")
        trovati.discard("mosse")
    if not trovati:
        return False
    trovati_norm = {_norm_solo_accenti(x) for x in trovati}
    if trovati_norm <= {"bastardo", "bastarda", "bastardi", "bastarde"} and _RX_AGRI_CONTESTO.search(t_norm):
        return False
    if trovati_norm <= {"porco", "porca", "porchi", "porche"} and _RX_CUCINA_PORCO.search(t_norm):
        return False
    return True


def _post_pulisci_genovese(t: str) -> str:
    if not t:
        return ""
    s = re.sub(r"\b(l|gh|n|s)['’]è\b", lambda m: f"{m.group(1)}'é", t, flags=re.IGNORECASE)
    s = re.sub(r"\b(ti\s+)(t)['’][èé]\b", r"\1\2'ê", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(t)['’]è\b", r"\1'é", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(ch['’][oa]|ti\s+ti|lê\s+[oa])\s+mi\b", r"\1 me", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(ghe)\s+la\b", lambda m: f"{m.group(1)} a", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(me|te|se)\s+la\b", lambda m: f"{m.group(1)}-a", s, flags=re.IGNORECASE)
    s = re.sub(r"\bfasso\b", lambda m: ("F" if m.group(0)[0].isupper() else "f") + "àsso", s, flags=re.IGNORECASE)
    s = re.sub(r"\bcomme\b", lambda m: ("C" if m.group(0)[0].isupper() else "c") + "ómme", s, flags=re.IGNORECASE)
    s = re.sub(r"\bh(ò|æ|à|àn)\b", lambda m: m.group(1).upper() if m.group(0)[0].isupper() else m.group(1), s, flags=re.IGNORECASE)
    s = re.sub(r"(?<!\w)['’]nà\b", "'na", s)
    s = re.sub(r"\bchiónque\b", "chi se sæ", s, flags=re.IGNORECASE)
    return s.strip()


def _ordina_e_marca_senso(lista_frasi: list, principale_letterale: str = ""):
    pulite, colorite, viste = [], [], set()
    lett_norm = principale_letterale.strip().lower()
    for raw in lista_frasi:
        s = _post_pulisci_genovese(str(raw))
        if not s or len(s) < 2:
            continue
        low = s.lower()
        if low in viste or (lett_norm and low == lett_norm):
            continue
        viste.add(low)
        if contiene_parola_gatto(s, lingua="lij"):
            colorite.append({"testo": s, "attenzione": True})
        else:
            pulite.append({"testo": s, "attenzione": False})
    return (pulite + colorite)[:3]


def _ordina_e_marca_senso_it(lista_frasi: list, principale_letterale: str = "", esatte_bocciate: list = None):
    pulite, colorite, viste = [], [], set()
    lett_norm = principale_letterale.strip().lower()
    esatte_bocciate = esatte_bocciate or []
    for raw in lista_frasi:
        s = str(raw).strip()
        if not s or len(s) < 2:
            continue
        low = s.lower()
        if low in viste or (lett_norm and low == lett_norm) or _e_bocciata(s, esatte_bocciate):
            continue
        viste.add(low)
        if contiene_parola_gatto(s, lingua="it"):
            colorite.append({"testo": s, "attenzione": True})
        else:
            pulite.append({"testo": s, "attenzione": False})
    return (pulite + colorite)[:3]


def normalizza_it(testo: str) -> str:
    t = unicodedata.normalize("NFKD", (testo or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^\w\s]", " ", t)


def _chiave_ordine_zen(s: str) -> str:
    t = (s or "").strip().lower()
    map_base = {
        "a": "a", "à": "a", "â": "a", "á": "a", "ä": "a", "å": "a", "ã": "a",
        "e": "e", "é": "e", "ê": "e", "è": "e", "æ": "e",
        "i": "i", "ì": "i", "î": "i", "í": "i", "ï": "i",
        "o": "o", "ò": "o", "ó": "o", "ô": "o", "ö": "o",
        "u": "u", "ù": "u", "û": "u", "ú": "u", "ü": "u",
        "c": "c", "ç": "c", "r": "r", "ř": "r", "n": "n", "ñ": "n", "z": "z", "ź": "z",
    }
    map_peso = {
        "à": "1", "â": "2", "á": "3", "ä": "4", "å": "5", "ã": "6",
        "é": "1", "ê": "2", "è": "3", "æ": "4",
        "ì": "1", "î": "2", "í": "3", "ï": "4",
        "ò": "1", "ó": "2", "ô": "3", "ö": "4",
        "ù": "1", "û": "2", "ú": "3", "ü": "4",
        "ç": "1", "ř": "1", "ñ": "1", "ź": "1",
    }
    p, w = [], []
    last_sp = True
    for ch in t:
        if ch in map_base:
            p.append(map_base[ch])
            w.append(map_peso.get(ch, "0"))
            last_sp = False
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            p.append(ch)
            w.append("0")
            last_sp = False
        elif not last_sp:
            p.append(" ")
            w.append("0")
            last_sp = True
    ps = "".join(p).strip()
    ws = "".join(w)[:len(ps)]
    return ps + "\x01" + ws

def normalizza_zen(testo: str) -> str:
    t = unicodedata.normalize("NFKD", (testo or "").lower().replace("æ", "ae").replace("ç", "c"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^\w\s]", " ", t)


def _norm_testo_confronto(testo: str) -> str:
    return re.sub(r"\s+", " ", (testo or "").replace("’", "'")).strip().lower()


def _norm_chiave_orig(dir_base: str, testo: str) -> str:
    fn = normalizza_it if dir_base == "it_to_lij" else normalizza_zen
    return re.sub(r"\s+", " ", fn(testo or "")).strip()


def _registra_traduzione_bocciata(rid, dir_raw: str, orig_txt: str, trad_txt: str, voto: int):
    dir_base = re.sub(r"_senso$", "", (dir_raw or "it_to_lij").strip().lower())
    if dir_base not in ("it_to_lij", "lij_to_it"):
        dir_base = "it_to_lij"
    orig_norm = _norm_chiave_orig(dir_base, orig_txt)
    trad_norm = _norm_testo_confronto(trad_txt)
    if not orig_norm or not trad_norm:
        return
    if rid is not None and any(b["id"] == rid for b in TRADUZIONI_BOCCIATE):
        return
    if any(b["dir"] == dir_base and b["orig_norm"] == orig_norm and b["trad_norm"] == trad_norm for b in TRADUZIONI_BOCCIATE):
        return
    stop = STOPWORDS_IT if dir_base == "it_to_lij" else STOPWORDS_LIJ
    TRADUZIONI_BOCCIATE.append({
        "id": rid,
        "dir": dir_base,
        "orig": orig_txt.strip(),
        "orig_norm": orig_norm,
        "trad": trad_txt.strip(),
        "trad_norm": trad_norm,
        "voto": voto,
        "parole_orig": set(orig_norm.split()) - stop,
    })
    _svuota_trad_cache()


def _rimuovi_bocciata_per_id(rid: int):
    TRADUZIONI_BOCCIATE[:] = [b for b in TRADUZIONI_BOCCIATE if b.get("id") != rid]
    _svuota_trad_cache()


def _cerca_bocciate(dir_base: str, testo_input: str):
    inp_norm = _norm_chiave_orig(dir_base, testo_input)
    if not inp_norm:
        return [], []
    stop = STOPWORDS_IT if dir_base == "it_to_lij" else STOPWORDS_LIJ
    parole_inp = (set(inp_norm.split()) - stop) or set(inp_norm.split())
    esatte, simili_scored = [], []
    for b in TRADUZIONI_BOCCIATE:
        if b["dir"] != dir_base:
            continue
        if b["orig_norm"] == inp_norm or (len(b["orig_norm"]) >= 220 and inp_norm.startswith(b["orig_norm"])):
            esatte.append(b)
        else:
            comuni = parole_inp & b["parole_orig"]
            if len(comuni) >= 2:
                simili_scored.append((sum(len(w) for w in comuni), b))
    simili_scored.sort(key=lambda x: x[0], reverse=True)
    return esatte, [x[1] for x in simili_scored[:4]]


def _e_bocciata(traduzione: str, esatte: list) -> bool:
    if not traduzione or not esatte:
        return False
    t_norm = _norm_testo_confronto(traduzione)
    if not t_norm:
        return False
    return any(
        t_norm == b["trad_norm"] or (len(b["trad_norm"]) >= 270 and t_norm.startswith(b["trad_norm"]))
        for b in esatte
    )


def _formatta_blocco_bocciate(esatte: list, simili: list) -> str:
    righe = []
    for b in esatte[:6]:
        righe.append(f"- VIETATA per questa frase (voto {b['voto']}/10): NON scrivere \"{b['trad']}\"")
    for b in simili[:4]:
        righe.append(f"- Evita traduzione bocciata per \"{b['orig']}\" (voto {b['voto']}/10): \"{b['trad']}\"")
    if not righe:
        return ""
    return "\n\nTRADUZIONI BOCCIATE DAGLI UTENTI (NON ripeterle, proponi una resa migliore e diversa):\n" + "\n".join(righe)


def _esempio_e_bocciato(dir_base: str, ex: dict) -> bool:
    if not TRADUZIONI_BOCCIATE:
        return False
    orig = ex.get("it", "") if dir_base == "it_to_lij" else ex.get("lij", "")
    trad = ex.get("lij", "") if dir_base == "it_to_lij" else ex.get("it", "")
    o_norm = _norm_chiave_orig(dir_base, orig)
    t_norm = _norm_testo_confronto(trad)
    return any(b["dir"] == dir_base and b["orig_norm"] == o_norm and b["trad_norm"] == t_norm for b in TRADUZIONI_BOCCIATE)


def _slug_nome(testo: str) -> str:
    t = unicodedata.normalize("NFKD", testo.strip().lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]", "", t)


def espandi_zen_fuzzy(tok: str):
    varianti = [tok]
    if tok.endswith("u") and len(tok) >= 3:
        varianti.append(tok[:-1] + "o")
    if "u" in tok:
        varianti.append(tok.replace("u", "o"))
    for base in list(varianti):
        if "mp" in base or "mb" in base:
            varianti.append(base.replace("mp", "np").replace("mb", "nb"))
        for enc in ("tene", "melo", "mela", "ghela", "ghelo", "sela", "sene", "ghe", "me", "te", "se", "ne", "lo", "la", "li", "le"):
            if base.endswith(enc) and len(base) > len(enc) + 2:
                varianti.append(base[:-len(enc)])
    return list(dict.fromkeys(varianti))


_CLITICI_IT = (
    "glielo", "gliela", "glieli", "gliele", "gliene",
    "melo", "mela", "meli", "mele", "telo", "tela", "teli", "tele",
    "celo", "cela", "celi", "cele", "selo", "sela", "seli", "sele",
    "velo", "vela", "veli", "vele", "mene", "tene", "cene", "sene", "vene",
    "gli", "mi", "ti", "ci", "si", "vi", "lo", "la", "li", "le", "ne",
)


def _espandi_singolo_it(tok: str, includi_verbi_spec: bool = False):
    cands = [tok]
    if tok in IRREGOLARI_IT:
        cands.extend(IRREGOLARI_IT[tok])
    if len(tok) >= 3 and tok not in STOPWORDS_IT:
        if tok.endswith("i"):
            cands.extend([tok + "o", tok[:-1] + "o", tok[:-1] + "e", tok[:-1] + "a"])
        elif tok.endswith(("a", "e")):
            cands.extend([tok[:-1] + "o", tok[:-1] + "a", tok[:-1] + "e"])
    if len(tok) >= 4:
        for suf_pl, rep_pl in [("chi", "co"), ("che", "ca"), ("ghi", "go"), ("ghe", "ga")]:
            if tok.endswith(suf_pl):
                cands.append(tok[:-3] + rep_pl)
        for suf, rep in [
            ("ato", ["are", "arsi"]), ("ata", ["are", "arsi"]), ("ati", ["are", "arsi"]), ("ate", ["are", "arsi"]),
            ("ito", ["ire", "irsi"]), ("ita", ["ire", "irsi"]), ("iti", ["ire", "irsi"]), ("ite", ["ire", "irsi"]),
            ("uto", ["ere", "ersi"]), ("uta", ["ere", "ersi"]), ("uti", ["ere", "ersi"]), ("ute", ["ere", "ersi"]),
            ("ando", ["are", "arsi"]), ("endo", ["ere", "ire", "ersi", "irsi"]),
            ("avo", ["are", "arsi"]), ("avi", ["are", "arsi"]), ("ava", ["are", "arsi"]), ("avamo", ["are", "arsi"]), ("avate", ["are", "arsi"]), ("avano", ["are", "arsi"]),
            ("evo", ["ere", "ersi"]), ("evi", ["ere", "ersi"]), ("eva", ["ere", "ersi"]), ("evamo", ["ere", "ersi"]), ("evate", ["ere", "ersi"]), ("evano", ["ere", "ersi"]),
            ("ivo", ["ire", "irsi"]), ("ivi", ["ire", "irsi"]), ("iva", ["ire", "irsi"]), ("ivamo", ["ire", "irsi"]), ("ivate", ["ire", "irsi"]), ("ivano", ["ire", "irsi"]),
            ("ero", ["are", "ere", "arsi", "ersi"]), ("erai", ["are", "ere", "arsi", "ersi"]), ("era", ["are", "ere", "arsi", "ersi"]),
            ("eremo", ["are", "ere", "arsi", "ersi"]), ("erete", ["are", "ere", "arsi", "ersi"]), ("eranno", ["are", "ere", "arsi", "ersi"]),
            ("erei", ["are", "ere", "arsi", "ersi"]), ("eresti", ["are", "ere", "arsi", "ersi"]), ("erebbe", ["are", "ere", "arsi", "ersi"]),
            ("eremmo", ["are", "ere", "arsi", "ersi"]), ("ereste", ["are", "ere", "arsi", "ersi"]), ("erebbero", ["are", "ere", "arsi", "ersi"]),
            ("iro", ["ire", "irsi"]), ("irai", ["ire", "irsi"]), ("ira", ["ire", "irsi"]),
            ("iremo", ["ire", "irsi"]), ("irete", ["ire", "irsi"]), ("iranno", ["ire", "irsi"]),
            ("irei", ["ire", "irsi"]), ("iresti", ["ire", "irsi"]), ("irebbe", ["ire", "irsi"]),
            ("iremmo", ["ire", "irsi"]), ("ireste", ["ire", "irsi"]), ("irebbero", ["ire", "irsi"]),
            ("assi", ["are", "arsi"]), ("asse", ["are", "arsi"]), ("assimo", ["are", "arsi"]), ("aste", ["are", "arsi"]), ("assero", ["are", "arsi"]),
            ("essi", ["ere", "ersi"]), ("esse", ["ere", "ersi"]), ("essimo", ["ere", "ersi"]), ("este", ["ere", "ersi"]), ("essero", ["ere", "ersi"]),
            ("issi", ["ire", "irsi"]), ("isse", ["ire", "irsi"]), ("issimo", ["ire", "irsi"]), ("iste", ["ire", "irsi"]), ("issero", ["ire", "irsi"]),
            ("ai", ["are", "arsi"]), ("asti", ["are", "arsi"]), ("ammo", ["are", "arsi"]), ("arono", ["are", "arsi"]),
            ("etti", ["ere", "ersi"]), ("ette", ["ere", "ersi"]), ("ettero", ["ere", "ersi"]), ("emmo", ["ere", "ersi"]), ("erono", ["ere", "ersi"]),
            ("ii", ["ire", "irsi"]), ("isti", ["ire", "irsi"]), ("immo", ["ire", "irsi"]), ("irono", ["ire", "irsi"]),
            ("ano", ["are", "arsi"]), ("ono", ["ere", "ire", "ersi", "irsi"]), ("ino", ["are", "arsi"]),
            ("iamo", ["are", "ere", "ire", "arsi", "ersi", "irsi"]), ("iate", ["are", "ere", "ire"]),
            ("isco", ["ire"]), ("isci", ["ire"]), ("isce", ["ire"]), ("iscono", ["ire"]), ("isca", ["ire"]), ("iscano", ["ire"]),
        ]:
            if tok.endswith(suf) and len(tok) > len(suf) + 1:
                rad = tok[:-len(suf)]
                cands.extend(rad + r for r in rep)
                if suf.startswith(("er", "i")) and rad.endswith(("ch", "gh")):
                    cands.extend(rad[:-1] + r for r in ("are", "arsi"))
        if includi_verbi_spec and tok.endswith(("o", "i", "a", "e")) and tok not in STOPWORDS_IT and tok not in IRREGOLARI_IT:
            rad = tok[:-1]
            cands.extend([rad + s for s in ("are", "ere", "ire", "arsi", "ersi", "irsi")])
            if tok.endswith(("i", "e")) and rad.endswith(("ch", "gh")):
                cands.extend([rad[:-1] + s for s in ("are", "arsi")])
    return cands


def espandi_candidati(tok: str, includi_verbi_spec: bool = False):
    cands = _espandi_singolo_it(tok, includi_verbi_spec=includi_verbi_spec)
    if len(tok) >= 5:
        for cl in _CLITICI_IT:
            if tok.endswith(cl) and len(tok) > len(cl) + 2:
                base = tok[:-len(cl)]
                if base.endswith("r"):
                    cands.extend([base + "e", base + "si", base + "re"])
                    if len(base) >= 4 and base.endswith(("ar", "er", "ir")):
                        cands.append(base[:-1] + "rsi")
                elif base.endswith(("ando", "endo", "a", "i", "e", "o")):
                    cands.extend(_espandi_singolo_it(base, includi_verbi_spec=includi_verbi_spec))
                break
    return list(dict.fromkeys(cands))


def _espandi_zen_ricerca(q_norm: str):
    cands = [q_norm]
    if " " not in q_norm and len(q_norm) >= 3:
        if q_norm.endswith(("a", "e", "i")):
            cands.extend([q_norm[:-1] + "o", q_norm[:-1] + "a", q_norm[:-1] + "e"])
        if q_norm.endswith("ae"):
            cands.extend([q_norm[:-2] + "a", q_norm[:-2] + "ou"])
        if q_norm.endswith("oi"):
            cands.append(q_norm[:-2] + "o")
        if q_norm.endswith("oin"):
            cands.append(q_norm[:-3] + "on")
        if q_norm.endswith("ixi"):
            cands.append(q_norm[:-3] + "ize")
        for s_pl, s_sg in [("chi", "co"), ("che", "ca"), ("ghi", "go"), ("ghe", "ga"), ("nna", "n"), ("nne", "n")]:
            if q_norm.endswith(s_pl) and len(q_norm) > len(s_pl) + 1:
                cands.append(q_norm[:-len(s_pl)] + s_sg)
    return list(dict.fromkeys(cands))


def _parole_pulite_zen(zen_val: str) -> int:
    prima = re.split(r"[|/;]", zen_val)[0]
    prima_c = re.split(r",", prima)[0]
    prima_c = re.sub(r"\([^)]*\)", "", prima_c).strip()
    return len(prima_c.split()) if prima_c else 99


def _parole_totali_prima_zen(zen_val: str) -> int:
    prima = re.split(r"[|/;]", zen_val)[0]
    prima = re.sub(r"\([^)]*\)", "", prima).strip()
    return len(prima.split()) if prima else 99


GLOSSARIO_IDX = {}
TIG_IT_LISTA = []
TIG_ZEN_LISTA = []
TIG_ZEN_SINGOLI = {}
TIG_ZEN_FRASI_IDX = {}
VERBI_LIJ_IDX = {}

for it_v, tab_v in VERBI_CONIUGATI.items():
    for w in normalizza_zen(tab_v).split():
        if len(w) >= 3 and w not in {"pres", "impf", "fut", "cong", "cond", "imp", "part", "ger", "modello"}:
            VERBI_LIJ_IDX.setdefault(w, set()).add(it_v)


def _indicizza_dizionario(dizionario: dict, fonte: str):
    is_not_tig = 0 if fonte == "TIG" else 1
    for it_key, zen_val in dizionario.items():
        it_senza_num = re.sub(r"/\d+\b", "", it_key).strip()
        it_base_norm = re.sub(r"\s+", " ", normalizza_it(it_senza_num)).strip()
        n_words = _parole_pulite_zen(zen_val)
        is_v_hint = 1 if (n_words == 1 and (bool(re.search(r"\(\s*(?:v|va|vn|vr|vt|vi|vtr|vintr|vrif|imp)\b", zen_val.lower())) or it_base_norm in VERBI_CONIUGATI or bool(re.search(r"(?:are|ere|ire|arsi|ersi|irsi|rre)$", it_base_norm)))) else 0
        if not zen_val.strip().lower().startswith("vedi "):
            for variante in {it_key, it_senza_num}:
                it_norm = re.sub(r"\s+", " ", normalizza_it(variante)).strip()
                if it_norm:
                    GLOSSARIO_IDX.setdefault(it_norm, []).append((it_key, zen_val, fonte))
        if it_base_norm:
            TIG_IT_LISTA.append((it_base_norm, n_words, is_not_tig, is_v_hint, it_key, zen_val))
        zen_pulito = re.sub(r"\([^)]*\)", "", zen_val)
        zen_norm_full = re.sub(r"\s+", " ", normalizza_zen(zen_pulito)).strip()
        if zen_norm_full:
            varianti_norm = tuple(
                re.sub(r"\s+", " ", normalizza_zen(p)).strip()
                for p in re.split(r"[|,;/]", zen_pulito)
                if re.sub(r"\s+", " ", normalizza_zen(p)).strip()
            )
            TIG_ZEN_LISTA.append((zen_norm_full, varianti_norm, n_words, is_not_tig, is_v_hint, it_key, zen_val))
        for parte in re.split(r"[|,;/]", zen_pulito):
            p_norm = re.sub(r"\s+", " ", normalizza_zen(parte)).strip()
            if " " in p_norm:
                TIG_ZEN_FRASI_IDX.setdefault(p_norm, []).append((parte.strip(), it_key))
            for w in p_norm.split():
                if len(w) >= 2:
                    TIG_ZEN_SINGOLI.setdefault(w, []).append((zen_val, it_key))


_indicizza_dizionario(GLOSSARIO_TIG, "TIG")
_indicizza_dizionario(GLOSSARIO_EXTRA, "Extra")

_IT_BUCKET_LEN = {}
for _k_it in GLOSSARIO_IDX.keys():
    if " " not in _k_it and 4 <= len(_k_it) <= 22 and _k_it.isalpha():
        _IT_BUCKET_LEN.setdefault((len(_k_it), _k_it[0]), []).append(_k_it)


def _cerca_lemma_it_refuso(tok: str) -> str:
    if len(tok) < 5 or not tok.isalpha():
        return ""
    forme = [tok]
    if tok.endswith(("e", "i")):
        forme.extend([tok[:-1] + "a", tok[:-1] + "o"])
    cands = []
    for dl in (-1, 0, 1):
        cands.extend(_IT_BUCKET_LEN.get((len(tok) + dl, tok[0]), ()))
    if not cands:
        return ""
    best_k, best_r = "", 0.80
    for ck in cands:
        for fm in forme:
            sm = difflib.SequenceMatcher(None, fm, ck)
            if sm.quick_ratio() >= best_r:
                r = sm.ratio()
                if r > best_r:
                    best_r = r
                    best_k = ck
    return best_k

# Ordina TIG_ZEN_SINGOLI mettendo per primi i lemmi singoli esatti e brevi
for _wk, _lst in TIG_ZEN_SINGOLI.items():
    _lst.sort(key=lambda item: (
        0 if re.sub(r"\s+", "", normalizza_zen(re.sub(r"\([^)]*\)", "", item[0]))) == _wk else 1,
        0 if "/" not in item[1] or "/1" in item[1] else 1,
        _parole_pulite_zen(item[0]),
        len(item[0]),
    ))

# Aggiunge varianti verbali frequenti (es. vaggo -> andare) in VERBI_LIJ_IDX
for _v_form, _v_it in [("vaggo", "andare"), ("vanni", "andare"), ("daggo", "dare"), ("staggo", "stare"), ("fasso", "fare"), ("femo", "fare")]:
    if _v_it in VERBI_CONIUGATI:
        VERBI_LIJ_IDX.setdefault(_v_form, set()).add(_v_it)

def _chiave_fonetica_zen(s: str) -> str:
    t = re.sub(r"[^a-z]", "", (s or "").lower())
    if not t:
        return ""
    t = t.replace("mp", "np").replace("mb", "nb")
    t = t.replace("qu", "k").replace("ch", "k").replace("gh", "g")
    t = t.replace("ae", "e").replace("oe", "o").replace("eu", "o")
    t = t.replace("x", "s").replace("z", "s")
    t = t.replace("u", "o")
    t = re.sub(r"(.)\1+", r"\1", t)
    return t


def _chiave_fonetica_it(s: str) -> str:
    t = re.sub(r"[^a-z]", "", (s or "").lower())
    if not t:
        return ""
    t = t.replace("cq", "k").replace("qu", "k").replace("ph", "f").replace("h", "")
    t = t.replace("y", "i").replace("j", "i").replace("x", "ks")
    t = re.sub(r"(.)\1+", r"\1", t)
    return t


TIG_IT_FON_IDX = {}
TIG_ZEN_FON_IDX = {}

for _it_base, _nw, _ntig, _vh, _it_k, _zen_v in TIG_IT_LISTA:
    if _nw <= 3 and len(_it_base) <= 26:
        _fk = _chiave_fonetica_it(_it_base)
        if len(_fk) >= 3:
            TIG_IT_FON_IDX.setdefault(_fk, []).append((_it_base, _nw, _ntig, _vh, _it_k, _zen_v))

for _zn, _var_t, _nw, _ntig, _vh, _it_k, _zen_v in TIG_ZEN_LISTA:
    if _nw <= 3:
        for _v in _var_t:
            if len(_v) <= 26:
                _fk = _chiave_fonetica_zen(_v)
                if len(_fk) >= 3:
                    TIG_ZEN_FON_IDX.setdefault(_fk, []).append((_v, _nw, _ntig, _vh, _it_k, _zen_v))


def _cerca_forse_cercavi(q_norm: str, verso: str, max_ris: int = 8):
    q_comp = re.sub(r"[^a-z]", "", q_norm.lower())
    if len(q_comp) < 3:
        return []
    trovati = []
    if verso == "lij":
        fk = _chiave_fonetica_zen(q_norm)
        for _v, _nw, _ntig, _vh, _it_k, _zen_v in TIG_ZEN_FON_IDX.get(fk, []):
            sc = difflib.SequenceMatcher(None, q_norm, _v).ratio()
            trovati.append(((_ntig, -sc, _nw, len(_v), _it_k), _ntig, _nw, _it_k, _zen_v))
        if len(trovati) < 4:
            for _zn, _var_t, _nw, _ntig, _vh, _it_k, _zen_v in TIG_ZEN_LISTA:
                if _nw > 2:
                    continue
                for _v in _var_t:
                    if abs(len(_v) - len(q_norm)) > 3 or not _v:
                        continue
                    sm = difflib.SequenceMatcher(None, q_norm, _v)
                    if sm.quick_ratio() >= 0.68:
                        r = sm.ratio()
                        if r >= 0.68:
                            trovati.append(((_ntig, -r, _nw, len(_v), _it_k), _ntig, _nw, _it_k, _zen_v))
                            break
    else:
        fk = _chiave_fonetica_it(q_norm)
        for _ib, _nw, _ntig, _vh, _it_k, _zen_v in TIG_IT_FON_IDX.get(fk, []):
            sc = difflib.SequenceMatcher(None, q_norm, _ib).ratio()
            trovati.append(((_ntig, -sc, _nw, len(_ib), _it_k), _ntig, _nw, _it_k, _zen_v))
        if len(trovati) < 4:
            for _ib, _nw, _ntig, _vh, _it_k, _zen_v in TIG_IT_LISTA:
                if _nw > 2 or abs(len(_ib) - len(q_norm)) > 3 or not _ib:
                    continue
                sm = difflib.SequenceMatcher(None, q_norm, _ib)
                if sm.quick_ratio() >= 0.68:
                    r = sm.ratio()
                    if r >= 0.68:
                        trovati.append(((_ntig, -r, _nw, len(_ib), _it_k), _ntig, _nw, _it_k, _zen_v))
    trovati.sort(key=lambda x: x[0])
    return trovati[: max_ris * 3]



def _supa_config():
    return os.environ.get("SUPABASE_URL", "").strip().rstrip("/"), os.environ.get("SUPABASE_KEY", "").strip()


def _supa_req(method: str, query_str: str = "", body_data=None, extra_headers=None, tabella: str = "istruzioni_tig"):
    url, key = _supa_config()
    if not url or not key:
        raise RuntimeError("Supabase non configurato su Render.")
    headers = {"apikey": key, "Content-Type": "application/json"}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    if extra_headers:
        headers.update(extra_headers)
    data = json.dumps(body_data).encode("utf-8") if body_data is not None else None
    req = urllib.request.Request(f"{url}/rest/v1/{tabella}{query_str}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else []
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Errore Supabase HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')}")


def _supa_storage(method: str, path_part: str, body_bytes=None, content_type: str = "application/json"):
    url, key = _supa_config()
    if not url or not key:
        raise RuntimeError("Supabase non configurato su Render.")
    headers = {"apikey": key, "Content-Type": content_type}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    if method == "POST" and path_part.startswith("object/audio_tig/"):
        headers["x-upsert"] = "true"
    req = urllib.request.Request(f"{url}/storage/v1/{path_part}", data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"Errore Storage HTTP {e.code}: {e.read().decode('utf-8', errors='ignore')}")


def _applica_record_in_memoria(r: dict):
    _svuota_trad_cache()
    tipo, it_t, lij_t, rid = r.get("tipo", ""), (r.get("testo_it") or "").strip(), (r.get("testo_lij") or "").strip(), r.get("id")
    if tipo == "frase_segnalata":
        m = re.search(r"\[ID:(\d+)\]", it_t)
        if m:
            FRASI_SEGNALATE_IDS.add(int(m.group(1)))
        return
    if tipo == "valutazione":
        m = re.match(r"^\[VOTO:(\d+)\](?:\[([^\]]+)\])?\s*(.*)$", it_t, re.DOTALL)
        if m and lij_t:
            voto = int(m.group(1))
            dir_raw = (m.group(2) or "it_to_lij").strip().lower()
            orig_txt = (m.group(3) or "").strip()
            if voto < SOGLIA_VOTO_BASSO and orig_txt:
                _registra_traduzione_bocciata(rid, dir_raw, orig_txt, lij_t, voto)
        return
    if not r.get("approvato", True):
        return
    if tipo == "regola" and (it_t or lij_t):
        testo_reg = it_t if it_t else lij_t
        if not any(x["id"] == rid for x in REGOLE_EXTRA):
            REGOLE_EXTRA.append({"id": rid, "testo": testo_reg})
    elif tipo == "grafia_fissa" and it_t and lij_t:
        GRAFIE_CORRETTE_FISSATE[_norm_testo_confronto(it_t)] = lij_t
    elif tipo == "lemma" and it_t and lij_t:
        _indicizza_dizionario({it_t.lower(): lij_t}, "SezioneSegreta")
    elif tipo == "esempio" and it_t and lij_t:
        it_clean = re.sub(r"^\[metafora\]\s*", "", it_t, flags=re.IGNORECASE).strip()
        peso = 10 if "[metafora]" in it_t.lower() else 8
        if not any(x.get("supa_id") == rid for x in ESEMPI_WIKI):
            ESEMPI_WIKI.append({
                "supa_id": rid, "titolo": "Sezione Segreta", "it": it_clean, "lij": lij_t, "peso": peso,
                "parole_it_norm": set(normalizza_it(it_clean).split()) - STOPWORDS_IT,
                "parole_lij_norm": set(normalizza_zen(lij_t).split()) - STOPWORDS_LIJ,
            })


def carica_da_supabase():
    url, key = _supa_config()
    if not url or not key:
        return
    try:
        rows = _supa_req("GET", "?select=*&order=id.asc")
        for r in rows:
            _applica_record_in_memoria(r)
        print(f">>> Caricate {len(rows)} voci permanenti da Supabase ({len(TRADUZIONI_BOCCIATE)} traduzioni bocciate filtrate)!", flush=True)
    except Exception as e:
        print(f">>> Avviso lettura Supabase: {e}", flush=True)


for item in ESEMPI_WIKI:
    item["parole_it_norm"] = set(normalizza_it(item["it"]).split()) - STOPWORDS_IT
    item["parole_lij_norm"] = set(normalizza_zen(item["lij"]).split()) - STOPWORDS_LIJ

carica_da_supabase()
print(f"\n>>> Pronti {len(GLOSSARIO_TIG)} TIG + {len(GLOSSARIO_EXTRA)} extra + {len(ESEMPI_WIKI)} esempi + {len(REGOLE_EXTRA)} regole.", flush=True)

SYSTEM_INSTRUCTION_IT_TO_LIJ = """Sei un traduttore esperto di lingua genovese dell'Académia Ligùstica do Brénno (zeneize.net, manuale Bampi-Carlini-Oddone, TIG).
Scrivi ESCLUSIVAMENTE in Grafîa Ofiçiâ autentica. NON inventare parole né italianismi falsi ('fâto', 'piaciûe', 'douçòu', 'int-rêgo', 'gelaîto'). NON usare la "grafia in U" (ziardua) né piemontese/lombardo.

REGOLE RIGOROSE DI GRAFÎA E GRAMMATICA DELL'ACADÉMIA:
1. Accenti e Ortografia:
   - /u/->'o'/'ó'/'ò'; /y/->'u'; /ø/->'eu'; /wa/->'oa' (ægoa, léngoa, sêuxoa).
   - NESSUNA parola genovese finisce in '-u'! Usa '-o' (òmmo, MAI òmmu).
   - ACCENTI OBBLIGATORI su: êse -> "mi són", "ti t'ê", "lê o/a l'é", "gh'é", "n'é", "s'é" (SEMPRE 'é' acuto, MAI "l'è" o "n'è"!); avéi -> "mi ò", "ti t'æ", "lê o/a l'à", "lô àn" (SENZA h!).
   - Prima di 'p' e 'b' scrivi SEMPRE 'n' (NP/NB: tenpo/ténpo, gànba, scinpàtico — MAI mp/mb!).
   - 'gl' NON esiste (usa 'gi'/'gg': sbàlio, quâgia, schéuggio); 'z'=s sonora intervocalica (câza, câze, zenéize); 'x'=j francese (piâxéi, piâxûo); 'nn-'=n velare intervocalica (lànn-a, lùnn-a).
   - Consonante doppia SOLO dopo vocale accentata breve in parola piana finita in vocale semplice (bèllo, fìggio); SEMPRE semplice dopo vocale lunga (tæra, bîra, aprêuvo), prima dell'accento (afrontâ, caróggi), o in verbi finiti in consonante (métan, pìcan, védan).
2. Articoli, Preposizioni e TABELLA COMPLETA DEI PRONOMI (ATTENZIONE MASSIMA!):
   - Articoli: o/a/i/e/l'; indeterm. in/în/'n (non elidere dopo punteggiatura o -n), unn-a/îna/'na/'n' (MAI "'nà"!). Con "con": co-in, co-în, co-îna, co-în'.
   - Preposizioni: do/da/di/de-e, a-o/a-a/a-i/a-e, da-o/da-a/da-i/da-e, into/inta/inti/inte, in sciô/in sciâ/in scî/in scê, co-o/co-a/co-i/co-e, pò-u / pe-a (pi-â) / pe-i / pe-e. MAI "ne-o/ne-a"!
   - PRONOMI SOGGETTO (chi fa l'azione):
     io = mi | tu = ti | lui/lei = lê (clitici o/a) | noi = niâtri (o noî) | voi = viâtri (o voî) | loro = loâtri (o lô).
   - PRONOMI ATONI / RIFLESSIVI / COMPLEMENTO (MAI confonderli coi soggetti!):
     * italiano "mi" -> "me" (MAI "mi"! In genovese "mi" vuol dire SOLO "io"! Es: "mi piace" -> "me piâxe", "mi stufa" -> "o/a me stùffa", "mi lavo" -> "me làvo" / "mi me làvo", "mi sono rotto" -> "me són ròtto").
     * italiano "ti" (oggetto/riflessivo) -> "te" (es: "ti dico" -> "te dìggo", "ti lavi" -> "ti te làvi").
     * italiano "si" -> "se" (es: "si lava" -> "o/a se làva").
     * italiano "ci" RIFLESSIVO ("ci vediamo", "ci divertiamo", "ci siamo persi") -> "se" (es: "se vedémmo", "se demoémmo", "se sémmo pèrsi" — MAI "ce" né "ne" per il riflessivo!).
     * italiano "ci" OGGETTO/TERMINE ("ci vede", "ci costa", "ci ha detto") -> "ne" (es: "o ne védde", "a n'é costâ câa").
     * italiano "vi" -> "ve" (es: "vi dico" -> "ve dìggo").
     * italiano "se" (davanti a lo/la/ne) -> "se".
     * Accoppiati: me lo = mò-u, me la = me-a, te lo = tò-u, glielo = ghò-u, ce lo = nò-u, ce la = ne-a, se la = se-a.
   - CLITICI SOGGETTO OBBLIGATORI ALLA 2ª E 3ª SINGOLARE (ANCHE DOPO "che" E CON SOGGETTO ESPRESSO!):
     * "ti" (2ª s.): sempre "ti ti + verbo" ("ti ti pàrli bén", "ti t'ê", "ti t'æ").
     * "o" (3ª m.s.) e "a" (3ª f.s.) SONO OBBLIGATORI davanti a OGNI verbo, anche se il soggetto è già scritto prima E anche dopo "che" (ch'o / ch'a!):
       - "questa gente che mi stufa" -> "sta génte ch'a me stùffa" (MAI "che me stùffa" né "che mi stùffa"!)
       - "l'uomo che lavora" -> "l'òmmo ch'o travàggia" (MAI "che travàggia"!)
       - "una cosa che non va" -> "'na cösa ch'a no va" (MAI "che no va"!)
       - "la casa è bella" -> "a cà a l'é bèlla" (MAI "a cà l'é bèlla"!)
     * ECCEZIONI dove NON si mette 'o'/'a' dopo 'che':
       - Quando 'che' è COMPLEMENTO OGGETTO ("il libro che leggo" -> "o lìbbro che lézzo").
       - Con soggetto PLURALE ("i ragazzi che giocano" -> "i figeu che zêugan", niente ch'i/ch'e!).
   - Accordo continuo nelle frasi coordinate: se il soggetto è femminile ('na bèlla cà) e prosegue dopo "però/ma", mantieni il clitico e il participio/aggettivo al FEMMINILE: "Oggi abbiamo comprato una bella casa, però ci è costata cara" -> "Ancheu émmo acatòu 'na bèlla cà, ma a n'é costâ câa".
   - Dimostrativi: "sto ... chi / sta ... chi / sti ... chi / ste ... chi". "Chiunque" = "chi se sæ" (MAI chiónque).
3. Verbi e Sintassi:
   - I (-â): -o,-i,-a,-émmo,-æ,-an | Impf -âva | Fut -iö | Part -òu/â/æ. II (-éi) & III (-e): -o,-i,-e,-émmo,-éi,-an | Part -ûo/ûa. IV (-î / -isc-): -o/-ìscio... | Part -îo/îa.
   - Participio "fâ" = "fæto/a/i/e" (MAI fâto). "piâxe" part. = "piâxûo/a/i/e". "suocera" = "sêuxoa"; "caratello" = "caratèllo".
   - Con pronomi oggetto davanti al verbo o verbi modali (dovêi, poéi, voéi) + infinito usa SEMPRE avéi: "me l'ò acatòu", "ò dovûo corî".
   - SOGGETTO POSPOSTO: SOLO quando il verbo al passato con "êse" alla 3ª plurale PRECEDE un soggetto esplicito dopo il verbo, resta al maschile singolare SENZA pronome ("Sono arrivati i ragazzi" -> "L'é arivòu i figeu"); altrimenti concorda normalmente al plurale ("I figeu són arivæ", "Són arivæ fîto").
   - "andâ" al passato usa êse NON riflessivo ("a l'é andæta"). Imperativo negativo: "no stâ a + inf.". "scibén che" vuole l'indicativo.
   - "abitare"->"stâ/vîve"; "salire"->"montâ"; "bussare"->"picâ a-a pòrta"; "sto + ger."->"són aprêuvo a + inf."; "adesso"->"òua"; "qui"->"chì"; "al contrario"->"a-a revèrsa".
   - "fâ": 1ª sing. "mi fàsso" (con accento grave à, MAI "fasso" senza accento!); "come" = "cómme" (MAI "comme").
   - "gliela" = "ghe a"; "ce la faccio / non ce la faccio" = "ghe a fàsso / no ghe a fàsso" (MAI "ghe la"! In genovese "la" come pronome o articolo non esiste, usa "a"!).
   - Se una parola concreta è nei "Lemmi TIG" (es. fragola -> meréllo, zia -> làlla), usa SEMPRE il termine TIG e MAI italianismi inventati (es. MAI "fràgoe"!).
"""

SYSTEM_INSTRUCTION_LIJ_TO_IT = """Sei un traduttore esperto dal genovese (Grafîa Ofiçiâ dell'Académia Ligùstica do Brénno e TIG) all'italiano.
L'utente potrebbe scrivere con grafia imprecisa, senza accenti, scrivendo '-u' al posto di '-o', 'mp'/'mb' al posto di 'np'/'nb' o omettendo i clitici.

ATTENZIONE AI FALSI AMICI E ALLE FORME CHIAVE GENOVESI:
- avéi (avere): ò = ho | t'æ = hai | l'à = ha | émmo = abbiamo | æi = avete | àn = hanno.
- êse (essere): són = sono | t'ê = sei | l'é / gh'é / n'é / s'é = è / c'è / ne è / si è | sémmo = siamo | sæi = siete | són = sono.
- Pronomi: mi = io | me = mi | ti = tu | te = ti | ne = ci / ne | se = si / ci riflessivo ("se vedémmo" = ci vediamo).
- Lessico tipico: cà/cæ = casa/case | figgeu/figeu = ragazzo/ragazzi | òmmu/òmmo/òmmi = uomo/uomini | seu = sorella/sorelle | fræ = fratello/fratelli | moæ = madre | poæ = padre | sêuxoa = suocera | chì = qui | là = lì | òua = adesso (ôa = ora!) | ancheu = oggi | dômàn = domani | vêi = ieri | ciù = più | aprêuvo a = dietro a / stare + gerundio | acatâ = comprare | cangiâ = cambiare | demoâse = divertirsi | scibén che = sebbene.
- Falsi amici frequenti: bàrba = zio | scàgno = ufficio | gràmmo = cattivo | lèsto = svelto oppure finito/spacciato | tòcco = pezzo | mêgo = medico | gòtto = bicchiere | fàmme = fame | mànco = meno/neppure | móscio = benestante | bùllo = elegante | fàtto = insipido | serâ = chiudere | càssa = mestolo | ràngo = zoppo | dîto = detto | sósta = superbia.

Restituisci sempre in JSON:
- 'letterale_it': traduzione italiana fedele, precisa e naturale del significato letterale della frase genovese (rispettando tempi verbali, genere, numero e pronomi).
- 'varianti_senso': lista (0 a 3 elementi) di eventuali rese italiane più idiomatiche/colloquiali solo se esistono davvero e differiscono dalla letterale (altrimenti lista vuota []).
- 'grafia_corretta': la stessa frase scritta in perfetta Grafîa Ofiçiâ (l'é/gh'é/s'é/n'é con acuto, ti t'ê con circonflesso, mi ò/t'æ/l'à/àn senza h, clitici obbligatori o/a/ti/ch'o/ch'a, mai '-u' finale nei nomi, sempre np/nb, mai 'gl', nn- intervocalica, doppie solo dove previsto)."""


def build_sys_it_to_lij():
    base = SYSTEM_INSTRUCTION_IT_TO_LIJ
    if PAROLE_GATTO:
        elenco_g = ", ".join(PAROLE_GATTO)
        base += (
            f"\nNOTA RIGOROSA SULLE VARIANTI 'PER SENSO': quando ti vengono chieste varianti 'per senso'/idiomatiche, "
            f"inserisci SOLO modi di dire genovesi REALMENTE ESISTENTI e di cui sei sicuro al 100% (mai inventare parole inesistenti, "
            f"né usare termini fuori significato come 'zazùn' = digiuno o 'inçervelâse' = scervellarsi). "
            f"Proponi 1 o 2 varianti autentiche, colloquiali o idiomatiche ogniqualvolta esista un modo più spontaneo rispetto alla letterale; non forzare 3 caselle se non servono. "
            f"Se la frase ammette espressioni popolari autentiche con parole colorite ({elenco_g}) e ne proponi una, "
            f"metti prima almeno 1 alternativa pulita autentica (se esiste davvero); altrimenti lascia lista vuota [].\n"
        )
    if not REGOLE_EXTRA:
        return base
    extra = "\n".join(f"- {r['testo']}" for r in REGOLE_EXTRA)
    return base + f"\n4. Regole aggiunte dall'amministratore (PRIORITARIE):\n{extra}\n"


_GENAI_CLIENT = None


def get_client():
    global _GENAI_CLIENT
    if _GENAI_CLIENT is None:
        _GENAI_CLIENT = genai.Client(http_options=types.HttpOptions(timeout=18000))
    return _GENAI_CLIENT


def _verifica_utente(username: str, pin: str, ruoli_permessi=("admin", "god")):
    u_norm = username.strip().lower()
    p_clean = pin.strip()
    if not p_clean:
        raise HTTPException(status_code=403, detail="Password mancante")
    god_pin = os.environ.get("GOD_PIN", "").strip()
    admin_pin = os.environ.get("ADMIN_PIN", "").strip()
    if u_norm == "god":
        ok_god = (god_pin and hmac.compare_digest(p_clean, god_pin)) or (not god_pin and admin_pin and hmac.compare_digest(p_clean, admin_pin))
        if ok_god and "god" in ruoli_permessi:
            return {"username": "god", "nome": "Super", "cognome": "God", "sesso": "xy", "ruolo": "god"}
        raise HTTPException(status_code=403, detail="Nome utente o password errati")
    if not u_norm:
        raise HTTPException(status_code=403, detail="Inserisci nome utente (cognome.nome)")
    rows = _supa_req("GET", f"?username=eq.{urllib.parse.quote(u_norm)}&limit=1", tabella="utenti_tig")
    if not rows:
        raise HTTPException(status_code=403, detail="Nome utente o password errati")
    u = rows[0]
    if not u.get("attivo", True):
        raise HTTPException(status_code=403, detail="Utente disattivato dall'amministratore")
    ok_pwd, da_migrare = _verifica_password(p_clean, u.get("password") or "")
    if not ok_pwd:
        raise HTTPException(status_code=403, detail="Nome utente o password errati")
    if da_migrare and u.get("id") is not None:
        try:
            _supa_req("PATCH", f"?id=eq.{u['id']}", {"password": _hash_password(p_clean)}, tabella="utenti_tig")
        except Exception:
            pass
    if u.get("ruolo", "lettore") not in ruoli_permessi:
        raise HTTPException(status_code=403, detail="Permessi insufficienti per questa sezione")
    return u


def _chiama_gemini(contents, sys_instr, schema=None, think_override=None):
    think_env = os.environ.get("GEMINI_THINKING", "").strip().lower()
    think_h = (think_env or think_override or "minimal").strip().lower()
    if think_h not in ("minimal", "low", "medium", "high", "xhigh"):
        think_h = "low"
    think_prim = "minimal" if think_h == "minimal" else "low"
    modelli = [
        ("gemini-helium", think_prim),
        ("gemini-4-hydrogen", "low" if think_h == "minimal" else think_h),
        ("gemini-3.5-flash-lite", "minimal"),
    ]
    ora = time.time()
    attivi = [(m, t) for m, t in modelli if _COOLDOWN_MODELLI.get(m, 0) <= ora]
    if not attivi:
        attivi = modelli
    ultimo_err = None
    client = get_client()
    for mod, think in attivi:
        t_mod = time.time()
        try:
            cfg = {"system_instruction": sys_instr}
            if think:
                cfg["thinking_config"] = types.ThinkingConfig(thinking_level=think)
            if schema is not None:
                cfg["response_mime_type"] = "application/json"
                cfg["response_schema"] = schema
            risp = client.models.generate_content(model=mod, contents=contents, config=types.GenerateContentConfig(**cfg))
            print(f"[Modello] {mod} ({think}) | {round(time.time() - t_mod, 2)}s", flush=True)
            return (risp.text or "").strip(), mod
        except Exception as e:
            ultimo_err = e
            err_s = str(e)
            if any(k in err_s for k in ("429", "RESOURCE_EXHAUSTED", "404", "NOT_FOUND", "402", "503", "UNAVAILABLE")):
                _COOLDOWN_MODELLI[mod] = time.time() + 300
            elif "timeout" in err_s.lower() or "timed out" in err_s.lower() or "DEADLINE_EXCEEDED" in err_s:
                _COOLDOWN_MODELLI[mod] = time.time() + 120
            print(f"[Fallback {mod}] {type(e).__name__}", flush=True)
    raise RuntimeError(f"Errore Gemini: {ultimo_err}")


class RichiestaTraduzione(BaseModel):
    testo: str
    direzione: str = "it_to_lij"
    stile: str = "entrambe"
    lang: str = "it"


class RichiestaTraduciFile(BaseModel):
    nome_file: str
    contenuto_base64: str
    direzione: str = "it_to_lij"
    stile: str = "entrambe"
    lang: str = "it"


class RispostaItToLijEntrambe(BaseModel):
    letterale: str
    varianti_senso: list[str] = []


class RispostaItToLijSenso(BaseModel):
    varianti_senso: list[str]


class RispostaLijToIt(BaseModel):
    letterale_it: str
    varianti_senso: list[str] = []
    grafia_corretta: str


class RichiestaValutazione(BaseModel):
    direzione: str
    originale: str
    traduzione_app: str
    voto: int


class RichiestaLogin(BaseModel):
    username: str = ""
    pin: str


class RichiestaCambiaPassword(BaseModel):
    username: str
    vecchia_password: str
    nuova_password: str


class RichiestaCorrezione(BaseModel):
    username: str = ""
    pin: str = ""
    direzione: str
    originale: str
    traduzione_app: str
    correzione_utente: str


class RichiestaAdminAuth(BaseModel):
    username: str = ""
    pin: str


class RichiestaAdminAggiungi(BaseModel):
    username: str = ""
    pin: str
    tipo: str
    testo_it: str = ""
    testo_lij: str = ""


class RichiestaAdminId(BaseModel):
    username: str = ""
    pin: str
    id: int
    testo_corretto: str = ""


class RichiestaProponiParola(BaseModel):
    parola_it: str
    proposta_lij: str = ""
    nota: str = ""
    username: str = ""
    pin: str = ""


class RichiestaProponiCorrezione(BaseModel):
    direzione: str = "it_to_lij"
    originale: str
    traduzione_app: str = ""
    correzione_utente: str
    voto: int = 0
    nota: str = ""
    username: str = ""
    pin: str = ""


class RichiestaAdminPropostaAzione(BaseModel):
    username: str = ""
    pin: str
    id: int
    azione: str
    parola_it: str = ""
    proposta_lij: str = ""
    commento: str = ""

class RichiestaAdminVoceMeta(BaseModel):
    username: str = ""
    pin: str
    id: int
    azione: str
    commento: str = ""


class RichiestaImportaFile(BaseModel):
    username: str = ""
    pin: str
    nome_file: str
    contenuto_base64: str


class RichiestaCreaUtente(BaseModel):
    username: str = ""
    pin: str
    nome: str
    cognome: str
    sesso: str
    ruolo: str = "lettore"
    password_utente: str


class RichiestaStatoUtente(BaseModel):
    username: str = ""
    pin: str
    id: int
    attivo: bool


class RichiestaProssimaFrase(BaseModel):
    username: str = ""
    pin: str
    escludi_ids: list[int] = []


class RichiestaInviaAudio(BaseModel):
    username: str = ""
    pin: str
    id_frase: int
    testo_lij: str
    audio_base64: str
    estensione: str = "m4a"
    consenso_diritti: bool = True
    attribuzione: bool = False
    nome_attrib: str = ""
    cognome_attrib: str = ""


class RichiestaSegnalaFrase(BaseModel):
    username: str = ""
    pin: str
    id_frase: int
    testo_lij: str


class RichiestaListaAudio(BaseModel):
    username: str = ""
    pin: str
    sesso: str = ""


class RichiestaAudioFile(BaseModel):
    username: str = ""
    pin: str
    id: int = 0
    nome_file: str


class CoppiaEstratta(BaseModel):
    it: str
    lij: str


class RisultatoEstrazione(BaseModel):
    vocaboli: list[CoppiaEstratta]
    frasi: list[CoppiaEstratta]


class ConiugazioneGemini(BaseModel):
    presente: str
    imperfetto: str
    futuro: str
    cong_presente: str
    cong_imperfetto: str
    condizionale: str
    imperativo: str
    participio: str
    gerundio: str


def _taglia_esempio(txt: str, max_len: int = 160) -> str:
    s = re.sub(r"\s+", " ", (txt or "")).strip()
    if len(s) <= max_len:
        return s
    taglio = s[:max_len].rsplit(" ", 1)[0].rstrip(" ,;:")
    return (taglio or s[:max_len]) + "..."


_ART_PREP_IT = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una", "al", "dal", "del", "nel", "sul", "col",
    "ai", "dai", "dei", "nei", "sui", "all", "dall", "dell", "nell", "sull",
    "mio", "mia", "miei", "mie", "tuo", "tua", "tuoi", "tue", "suo", "sua", "suoi", "sue",
    "nostro", "nostra", "nostri", "nostre", "vostro", "vostra", "vostri", "vostre",
    "questo", "questa", "questi", "queste", "quello", "quella", "quelli", "quelle",
    "ogni", "alcun", "alcuno", "alcuna", "alcuni", "alcune", "molto", "molta", "molti", "molte",
    "tanto", "tanta", "tanti", "tante", "poco", "poca", "pochi", "poche", "due", "tre", "quattro", "cinque",
}
_STOP_AVV_PRIORITARIE = {
    "come", "anche", "sempre", "adesso", "molto", "poco", "troppo", "più", "meno",
    "quando", "perché", "dove", "prima", "dopo", "tutto", "tutti", "niente",
    "ancora", "subito", "già", "qui", "lì", "così", "non", "ma", "che",
}

def _rank_senso_it(orig: str, cand: str) -> tuple:
    base = re.sub(r"/\d+\b", "", orig).strip().lower()
    m_num = re.search(r"/(\d+)\b", orig)
    num = int(m_num.group(1)) if m_num else 0
    return (0 if base == cand else 1, num)

def _compatta_verbo(tab: str) -> str:
    if len(tab) <= 340:
        return tab
    # Mantiene fino a Participio/Gerundio senza troncare a meta frase
    parti = [p.strip() for p in tab.split("|")]
    out = []
    tot = 0
    for p in parti:
        if tot + len(p) + 3 > 340 and len(out) >= 2:
            break
        out.append(p)
        tot += len(p) + 3
    return " | ".join(out)

def cerca_aiuti_it_to_lij(frase_it: str):
    tokens = re.sub(r"\s+", " ", normalizza_it(frase_it)).strip().split()
    voci_trovate, viste, verbi_trovati, verbi_visti = [], set(), [], set()
    if re.search(r"(?:^|[\s'’])è(?:$|[\s.,;!?])", frase_it.lower()) and "essere" in VERBI_CONIUGATI:
        verbi_trovati.append(f"- ESSERE: {_compatta_verbo(VERBI_CONIUGATI['essere'])}")
        verbi_visti.add("essere")

    for n in (4, 3, 2):
        for i in range(len(tokens) - n + 1):
            sub = " ".join(tokens[i:i + n])
            if sub in GLOSSARIO_IDX:
                ord_sub = sorted(GLOSSARIO_IDX[sub], key=lambda x: (PRIORITA_FONTE.get(x[2], 9), _rank_senso_it(x[0], sub), _parole_pulite_zen(x[1]), len(x[1])))
                ha_tig_sub = any(x[2] == "TIG" for x in ord_sub)
                prese_sub = 0
                for orig, trad, fonte in ord_sub:
                    if fonte == "Extra" and ((ha_tig_sub and _parole_totali_prima_zen(trad) > 3) or _parole_totali_prima_zen(trad) > 4 or "|" in trad or "..." in trad):
                        continue
                    chiave = f"{orig}->{trad}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {orig} -> {trad} [{fonte}]")
                        viste.add(chiave)
                    prese_sub += 1
                    if prese_sub >= 2:
                        break

    pos_map = {}
    for idx_t, t in enumerate(tokens):
        pos_map.setdefault(t, []).append(idx_t)

    # Prima i contenuti, poi le parole funzionali importanti (es. come/molto/adesso), infine le altre stopwords
    tok_cont = [t for t in tokens if t not in STOPWORDS_IT]
    tok_funz = [t for t in tokens if t in _STOP_AVV_PRIORITARIE]
    tok_rest = [t for t in tokens if t in STOPWORDS_IT and t not in _STOP_AVV_PRIORITARIE]
    voci_funz = []

    for gruppo_idx, lista_tok in enumerate((tok_cont, tok_funz, tok_rest)):
        for tok in lista_tok:
            cands_nome = espandi_candidati(tok, includi_verbi_spec=False)
            dopo_art = any(idx_t > 0 and tokens[idx_t - 1] in _ART_PREP_IT for idx_t in pos_map.get(tok, []))
            evita_verbo = dopo_art and (tok in GLOSSARIO_IDX) and not tok.endswith(("are", "ere", "ire"))
            if not evita_verbo:
                cands_verbo = cands_nome if (tok in GLOSSARIO_IDX or tok in STOPWORDS_IT or tok in IRREGOLARI_IT) else espandi_candidati(tok, includi_verbi_spec=True)
                for cand in cands_verbo:
                    if cand in VERBI_CONIUGATI and cand not in verbi_visti:
                        verbi_trovati.append(f"- {cand.upper()}: {_compatta_verbo(VERBI_CONIUGATI[cand])}")
                        verbi_visti.add(cand)
            trovato_lemma = False
            for cand in cands_nome:
                if cand in GLOSSARIO_IDX:
                    trovato_lemma = True
                    ord_g = sorted(
                        GLOSSARIO_IDX[cand],
                        key=lambda x: (PRIORITA_FONTE.get(x[2], 9), _rank_senso_it(x[0], cand), _parole_pulite_zen(x[1]), len(x[1])),
                    )
                    ha_tig = any(x[2] == "TIG" for x in ord_g)
                    prese = 0
                    for orig, trad, fonte in ord_g:
                        if fonte == "Extra" and ((ha_tig and (_parole_totali_prima_zen(trad) > 2 or "|" in trad or "..." in trad)) or _parole_totali_prima_zen(trad) > 4):
                            continue
                        chiave = f"{orig}->{trad}"
                        if chiave not in viste:
                            riga = f"- {orig} -> {trad} [{fonte}]"
                            if gruppo_idx == 1:
                                voci_funz.append(riga)
                            else:
                                voci_trovate.append(riga)
                            viste.add(chiave)
                        prese += 1
                        if prese >= (1 if gruppo_idx > 0 else 2):
                            break
                    if gruppo_idx == 0 and cand == tok and ha_tig:
                        break
            if not trovato_lemma and gruppo_idx == 0 and not any(c in VERBI_CONIUGATI for c in cands_nome):
                ref = _cerca_lemma_it_refuso(tok)
                if ref and ref in GLOSSARIO_IDX:
                    ord_r = sorted(GLOSSARIO_IDX[ref], key=lambda x: (PRIORITA_FONTE.get(x[2], 9), _rank_senso_it(x[0], ref), _parole_pulite_zen(x[1]), len(x[1])))
                    for orig, trad, fonte in ord_r[:1]:
                        chiave = f"{orig}->{trad}"
                        if chiave not in viste:
                            voci_trovate.append(f"- {orig} -> {trad} [{fonte}]")
                            viste.add(chiave)

    # Garantisce spazio alle parole funzionali essenziali (come -> comme, piu -> ciu, ecc.)
    voci_out = voci_trovate[:22] + voci_funz[:6]
    if len(voci_out) < 28:
        extra_v = [v for v in voci_trovate[22:] if v not in voci_out]
        voci_out.extend(extra_v[:28 - len(voci_out)])

    parole_chiave = (set(tokens) - STOPWORDS_IT) or set(tokens)
    input_volgare = contiene_parola_gatto(frase_it, lingua="it")
    punteggi = []
    for ex in ESEMPI_WIKI:
        if ex.get("peso", 1) <= 2 and ("ventemigli" in (ex.get("lij") or "").lower() or re.search(r"\b[a-zàèéìòóùîâêôû]*(?:mp|mb)[a-zàèéìòóùîâêôû]*\b", ex.get("lij") or "", re.I)):
            continue
        comuni = parole_chiave & ex["parole_it_norm"]
        if not comuni or _esempio_e_bocciato("it_to_lij", ex):
            continue
        bonus_multi = 2.6 if len(comuni) >= 2 else (0.45 if len(parole_chiave) >= 3 and len(ex["it"]) > 140 else 1.0)
        score = (sum(len(w) for w in comuni) * ex.get("peso", 1) * bonus_multi) / (1.0 + len(ex["parole_it_norm"]) / 14.0)
        if len(ex["it"]) > 260 or len(ex["lij"]) > 260:
            score *= 0.55
        if not input_volgare and contiene_parola_gatto(ex.get("lij") or "", lingua="lij"):
            score *= 0.15
        punteggi.append((score, ex))
    punteggi.sort(key=lambda x: x[0], reverse=True)
    esempi_out, es_visti = [], set()
    for _, ex in punteggi:
        k_ex = _norm_testo_confronto(ex.get("lij") or "")
        if k_ex in es_visti:
            continue
        es_visti.add(k_ex)
        esempi_out.append(ex)
        if len(esempi_out) >= 3:
            break
    return voci_out[:22], verbi_trovati[:3], esempi_out


def cerca_aiuti_lij_to_it(frase_lij: str):
    tokens = normalizza_zen(frase_lij).split()
    voci_trovate, frasi_trovate, viste, verbi_trovati, verbi_visti = [], [], set(), [], set()
    for tok in tokens:
        if len(tok) < 2 or tok in STOPWORDS_LIJ:
            continue
        for var in espandi_zen_fuzzy(tok):
            if var in VERBI_LIJ_IDX:
                for it_v in list(VERBI_LIJ_IDX[var])[:2]:
                    if it_v not in verbi_visti:
                        verbi_trovati.append(f"- {it_v.upper()}: {VERBI_CONIUGATI[it_v]}")
                        verbi_visti.add(it_v)
            if var in TIG_ZEN_SINGOLI:
                for zen_v, it_k in TIG_ZEN_SINGOLI[var][:2]:
                    chiave = f"{zen_v}->{it_k}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {zen_v} = {it_k}")
                        viste.add(chiave)
    for n in (3, 2):
        for i in range(len(tokens) - n + 1):
            sub = " ".join(tokens[i:i + n])
            if sub in TIG_ZEN_FRASI_IDX:
                for zen_p, it_k in TIG_ZEN_FRASI_IDX[sub][:2]:
                    chiave = f"{zen_p}->{it_k}"
                    if chiave not in viste:
                        frasi_trovate.append(f"- {zen_p} = {it_k}")
                        viste.add(chiave)
    voci_trovate = (voci_trovate[:20] + frasi_trovate[:8])
    parole_chiave = set()
    for t in tokens:
        if t not in STOPWORDS_LIJ:
            parole_chiave.update(espandi_zen_fuzzy(t))
    if not parole_chiave:
        parole_chiave = set(tokens)
    punteggi = []
    for ex in ESEMPI_WIKI:
        comuni = parole_chiave & ex["parole_lij_norm"]
        if not comuni or _esempio_e_bocciato("lij_to_it", ex):
            continue
        score = (sum(len(w) for w in comuni) * ex.get("peso", 1)) / (1.0 + len(ex["parole_lij_norm"]) / 14.0)
        if len(ex["it"]) > 280 or len(ex["lij"]) > 280:
            score *= 0.55
        punteggi.append((score, ex))
    punteggi.sort(key=lambda x: x[0], reverse=True)
    return voci_trovate[:28], verbi_trovati[:6], [x[1] for x in punteggi[:5]]


def _leggi_json_locale(nome_file: str, default=None):
    if default is None:
        default = []
    if os.path.exists(nome_file):
        try:
            with open(nome_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return default


@app.get("/")
@app.get("/ping")
@app.get("/config")
def ping():
    cfg = _leggi_json_locale("app_config.json", default={})
    gen = cfg.get("generale", {}) if isinstance(cfg, dict) else {}
    return {
        "status": "ok",
        "app": "teIGa",
        "email": os.environ.get("CONTATTO_EMAIL", gen.get("email_contatto", "tigpiu@outlook.com")).strip(),
        "logo_url": os.environ.get("LOGO_URL", gen.get("logo_url", "")).strip(),
        "sottotitolo_app": os.environ.get("SOTTOTITOLO_APP", gen.get("sottotitolo_app", "VERSIONE BETA")).strip(),
        "avviso_app": (os.environ.get("AVVISO_APP") or gen.get("avviso_app") or "").strip(),
        "config": cfg,
        "regole": _leggi_json_locale("regole_pubbliche.json", default=[]),
        "info": _leggi_json_locale("info_pubbliche.json", default=[]),
    }


@app.get("/regole")
def get_regole_pubbliche():
    return {"regole": _leggi_json_locale("regole_pubbliche.json", default=[])}



_IT_SICURE = {
    "il", "lo", "gli", "un", "una", "uno", "che", "chi", "cui", "per", "con",
    "tra", "fra", "non", "sono", "siamo", "siete", "è", "ho", "hai", "ha",
    "abbiamo", "hanno", "questo", "questa", "questi", "queste", "quello", "quella",
    "dove", "come", "quando", "perché", "cosa", "ciao", "buongiorno", "buonasera",
    "grazie", "prego", "molto", "tutto", "tutti", "anche", "sempre", "mai", "più",
    "così", "dopo", "prima", "oggi", "domani", "ieri", "casa", "lavoro", "tempo",
    "fare", "dire", "andare", "stare", "essere", "avere", "voglio", "posso", "devo",
    "della", "dello", "degli", "delle", "nella", "nelle", "sulla", "alla", "alle",
}
_STRANIERE_SICURE = {
    # Inglese
    "the", "and", "you", "your", "are", "is", "was", "were", "have", "has", "had",
    "will", "would", "could", "should", "this", "that", "these", "those", "with",
    "from", "for", "not", "but", "what", "where", "when", "why", "how", "who",
    "which", "they", "their", "them", "our", "she", "his", "her", "hello", "please",
    "thank", "thanks", "sorry", "good", "morning", "evening", "night", "today", "tomorrow",
    # Francese
    "je", "tu", "nous", "vous", "ils", "elles", "est", "sont", "suis", "avez",
    "avons", "ont", "dans", "avec", "pour", "sur", "pas", "mais", "très", "tout",
    "tous", "toute", "où", "quoi", "quand", "comment", "pourquoi", "bonjour",
    "bonsoir", "merci", "oui", "aujourd'hui", "demain", "c'est", "qu'est", "s'il",
    "les", "des", "aux", "une", "du", "mon", "ton", "notre", "votre",
    # Spagnolo
    "el", "los", "las", "pero", "muy", "por", "para", "porque", "dónde", "cuándo",
    "cómo", "quién", "qué", "hola", "gracias", "buenos", "buenas", "días", "noches",
    "estoy", "está", "están", "somos", "tengo", "tiene", "tienen", "quiero", "puedo",
    "todos", "esta", "este", "esto", "mañana", "también", "aquí", "usted", "ustedes",
    # Tedesco
    "der", "die", "das", "und", "ich", "ist", "sind", "nicht", "mit", "für",
    "auf", "ein", "eine", "einen", "einem", "wir", "ihr", "haben", "hat", "war",
    "werden", "kann", "bitte", "danke", "hallo", "guten", "morgen", "abend", "wie",
    "wo", "was", "wer", "warum", "wann", "sehr", "auch", "aber", "oder", "heute",
    # Portoghese
    "não", "você", "vocês", "obrigado", "obrigada", "olá", "muito", "estão", "tenho",
}
_SALUTI_STRANIERI = {
    "hello", "goodbye", "thanks", "please", "sorry", "bonjour", "bonsoir",
    "merci", "hola", "gracias", "danke", "bitte", "hallo", "obrigado", "obrigada",
}


def _sembra_lingua_straniera(testo: str, voci_g: list) -> bool:
    parole = re.findall(r"[a-zàèéìòóùâêîôûäöçæñß]+(?:'[a-zàèéìòóùâêîôûäöçæñß]+)?", (testo or "").lower())
    if not parole:
        return False
    it_hits = sum(1 for w in parole if w in _IT_SICURE)
    str_hits = sum(1 for w in parole if w in _STRANIERE_SICURE)
    if it_hits >= 2 and it_hits >= str_hits:
        return False
    if len(parole) <= 3 and it_hits == 0 and not voci_g and any(w in _SALUTI_STRANIERI for w in parole):
        return True
    return str_hits >= 2 and str_hits > (it_hits * 2)


_FRASE_GIORNO_TRAD_CACHE = {}
_ES_TO_IT_WORD_CACHE = {}
_IT_TO_ES_GLOSS_CACHE = {}


def _ponte_straniero_a_italiano(testo: str, lingua_src: str = "", cod_src: str = "") -> str:
    k_p = (cod_src or lingua_src, testo)
    if k_p in _PONTE_IT_CACHE:
        return _PONTE_IT_CACHE[k_p]
    if len(testo) <= 450:
        sl = cod_src if cod_src in ("es", "fr", "en", "de", "pt") else "auto"
        fb = _traduci_fallback_web(testo, sl, "it")
        if fb and fb.lower() != testo.lower():
            if len(_PONTE_IT_CACHE) > 500:
                _PONTE_IT_CACHE.clear()
            _PONTE_IT_CACHE[k_p] = fb
            return fb
    try:
        da_lingua = f" dallo {lingua_src}" if lingua_src else ""
        prompt = (
            f"Traduci fedelmente{da_lingua} il seguente testo in italiano naturale e chiaro, mantenendo esattamente "
            "il significato originale. Rispondi SOLO con la traduzione italiana, senza commenti né virgolette:\n"
            f"{testo}"
        )
        txt, _ = _chiama_gemini(
            prompt,
            "Sei un traduttore fedele verso l'italiano. Restituisci esclusivamente la traduzione italiana.",
            think_override="minimal",
        )
        ris = (txt or "").strip()
        if ris:
            if len(_PONTE_IT_CACHE) > 500:
                _PONTE_IT_CACHE.clear()
            _PONTE_IT_CACHE[k_p] = ris
        return ris
    except Exception:
        return ""


_LINGUE_USCITA_MAP = {
    "EN": "inglese",
    "FR": "francese",
    "ES": "spagnolo",
    "DE": "tedesco",
    "PT": "portoghese",
}


def _estrai_prefisso_uscita(testo: str):
    m = re.match(r"^\s*(EN|FR|ES|DE|PT)\s*:\s*(.+)$", testo or "", re.IGNORECASE | re.DOTALL)
    if not m:
        return None, testo
    cod = m.group(1).upper()
    corpo = m.group(2).strip()
    return (_LINGUE_USCITA_MAP.get(cod), corpo) if corpo else (None, testo)


def _traduci_fallback_web(testo: str, sl: str, tl: str) -> str:
    try:
        import urllib.request, urllib.parse
        q = urllib.parse.quote(testo)
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl={sl}&tl={tl}&dt=t&q={q}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            arr = json.loads(r.read().decode("utf-8"))
        out = "".join(seg[0] for seg in (arr[0] or []) if seg and seg[0]).strip()
        return out
    except Exception:
        return ""


def _traduci_uscita_straniera(testo_it: str, lingua_nome: str) -> str:
    if not testo_it or not lingua_nome:
        return testo_it
    cod_map = {"spagnolo": "es", "inglese": "en", "francese": "fr", "tedesco": "de", "portoghese": "pt"}
    tl = cod_map.get(lingua_nome.lower().strip(), "")
    if tl and len(testo_it) <= 450:
        fb = _traduci_fallback_web(testo_it, "it", tl)
        if fb and fb != testo_it:
            return fb
    if os.environ.get("GEMINI_API_KEY"):
        try:
            prompt = f"Traduci fedelmente in {lingua_nome} naturale il seguente testo italiano. Rispondi SOLO con la traduzione, senza note:\n{testo_it}"
            txt, _ = _chiama_gemini(prompt, f"Sei un traduttore preciso dall'italiano al {lingua_nome}.", think_override="minimal")
            ris = (txt or "").strip()
            if ris and ris != testo_it:
                return ris
        except Exception:
            pass
    if tl:
        fb = _traduci_fallback_web(testo_it, "it", tl)
        if fb:
            return fb
    return testo_it


def _trova_grafie_fisse_per_frase(testo: str):
    k_ex = _norm_testo_confronto(testo)
    if k_ex in GRAFIE_CORRETTE_FISSATE:
        return GRAFIE_CORRETTE_FISSATE[k_ex], []
    suggerimenti = []
    if GRAFIE_CORRETTE_FISSATE:
        parole_n = set(normalizza_zen(testo).split())
        for orig_n, corr_v in GRAFIE_CORRETTE_FISSATE.items():
            if " " not in orig_n and len(orig_n) >= 2:
                pn = normalizza_zen(orig_n).strip()
                if pn and pn in parole_n:
                    suggerimenti.append(f'"{orig_n}" -> "{corr_v}"')
    return "", suggerimenti[:8]


def _trad_cache_get(direzione: str, stile: str, lang_norm: str, testo_norm: str):
    with _TRAD_CACHE_LOCK:
        hit = _TRAD_CACHE.get((direzione, stile, lang_norm, testo_norm))
        if hit is not None:
            return json.loads(json.dumps(hit))
        if stile in ("letterale", "idiomatica"):
            ent = _TRAD_CACHE.get((direzione, "entrambe", lang_norm, testo_norm))
            if ent is not None:
                if stile == "letterale":
                    return {"traduzione": ent["traduzione"], "attenzione": ent["attenzione"], "per_senso": [], "grafia_corretta": ent.get("grafia_corretta", "")}
                ps = ent.get("per_senso") or []
                if ps:
                    return {"traduzione": ps[0]["testo"], "attenzione": bool(ps[0].get("attenzione")), "per_senso": json.loads(json.dumps(ps[1:])), "grafia_corretta": ent.get("grafia_corretta", "")}
                return {"traduzione": ent["traduzione"], "attenzione": ent["attenzione"], "per_senso": [], "grafia_corretta": ent.get("grafia_corretta", "")}
    return None


def _trad_cache_put(direzione: str, stile: str, lang_norm: str, testo_norm: str, res: dict):
    with _TRAD_CACHE_LOCK:
        if len(_TRAD_CACHE) >= 1500:
            _TRAD_CACHE.clear()
        _TRAD_CACHE[(direzione, stile, lang_norm, testo_norm)] = json.loads(json.dumps(res))


def _esegui_traduzione(testo: str, direzione: str, stile: str, lang: str = "it") -> dict:
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=500, detail="Manca la chiave GEMINI_API_KEY")
    testo = (testo or "").strip()
    if not testo:
        raise HTTPException(status_code=400, detail="Testo vuoto")
    if len(testo) > 1500:
        raise HTTPException(status_code=400, detail="Testo troppo lungo (massimo 1500 caratteri per volta).")
    stile = (stile or "entrambe").lower().strip()
    if stile not in ("idiomatica", "letterale", "entrambe"):
        stile = "entrambe"

    lang_norm = (lang or "it").strip().lower()
    testo_key = _norm_testo_confronto(testo)
    cached_res = _trad_cache_get(direzione, stile, lang_norm, testo_key)
    if cached_res is not None:
        return cached_res
    think_trad = "low" if len(testo) > 180 else "minimal"
    if direzione == "lij_to_it":
        lingua_out, testo_pulito_out = _estrai_prefisso_uscita(testo)
        if lingua_out:
            testo = testo_pulito_out
        elif lang_norm in ("es", "fr", "en"):
            lingua_out = {"es": "spagnolo", "fr": "francese", "en": "inglese"}[lang_norm]
        voci_g, verbi_c, ex_w = cerca_aiuti_lij_to_it(testo)
        b_esatte, b_simili = _cerca_bocciate("lij_to_it", testo)
        blocco_b = _formatta_blocco_bocciate(b_esatte, b_simili)
        blocco_g = "\n".join(voci_g) if voci_g else "Nessuno."
        blocco_v = ("\nConiugazioni:\n" + "\n".join(verbi_c)) if verbi_c else ""
        blocco_e = "\n".join([f"- ZEN: {_taglia_esempio(e['lij'])}\n  ITA: {_taglia_esempio(e['it'])}" for e in ex_w]) if ex_w else "Nessuno."
        if stile == "letterale":
            nota = "Metti in 'letterale_it' la traduzione letterale fedele e lascia 'varianti_senso' vuoto []."
        elif stile == "idiomatica":
            nota = "Metti in 'letterale_it' una stringa vuota e in 'varianti_senso' 1-3 rese naturali/idiomatiche in buon italiano (solo se autentiche, la prima senza volgarità se possibile)."
        else:
            nota = "Metti in 'letterale_it' la traduzione letterale fedele, e in 'varianti_senso' da 0 a 3 rese 'per senso'/idiomatiche solo se differiscono dalla letterale e sono naturali (altrimenti lista vuota [])."
        graf_esatta_adm, graf_parole_adm = _trova_grafie_fisse_per_frase(testo)
        blocco_gf = ("\nGrafîe Ofiçiæ verificate dall\'Admin (OBBLIGATORIE in grafia_corretta): " + "; ".join(graf_parole_adm)) if graf_parole_adm else ""
        prompt = f"Lemmi TIG:\n{blocco_g}{blocco_v}\n\nEsempi:\n{blocco_e}{blocco_b}{blocco_gf}\n\n{nota}\nFrase genovese:\n---\n{testo}\n---"
        try:
            raw_txt, _ = _chiama_gemini(prompt, SYSTEM_INSTRUCTION_LIJ_TO_IT, schema=RispostaLijToIt, think_override=think_trad)
            dati = json.loads(raw_txt)
            lett = (dati.get("letterale_it") or "").strip()
            graf = _post_pulisci_genovese(dati.get("grafia_corretta") or "")
            senso_raw = dati.get("varianti_senso") or []
            per_senso = _ordina_e_marca_senso_it(senso_raw, principale_letterale=lett, esatte_bocciate=b_esatte)

            divieti = [b["trad"] for b in b_esatte]
            if stile == "idiomatica":
                if not per_senso and b_esatte:
                    prompt_retry = prompt + f"\n\nDIVIETO ASSOLUTO: hai proposto solo traduzioni bocciate ({'; '.join(divieti[:4])}). Generane altre completamente diverse!"
                    raw_txt, _ = _chiama_gemini(prompt_retry, SYSTEM_INSTRUCTION_LIJ_TO_IT, schema=RispostaLijToIt)
                    dati = json.loads(raw_txt)
                    lett = (dati.get("letterale_it") or "").strip()
                    graf = _post_pulisci_genovese(dati.get("grafia_corretta") or "") or graf
                    senso_raw = dati.get("varianti_senso") or []
                    per_senso = _ordina_e_marca_senso_it(senso_raw, principale_letterale=lett, esatte_bocciate=b_esatte)
                if per_senso:
                    trad_princ = per_senso[0]["testo"]
                    per_senso = per_senso[1:]
                else:
                    trad_princ = lett if not _e_bocciata(lett, b_esatte) else (str(senso_raw[0]).strip() if senso_raw else lett)
            else:
                if _e_bocciata(lett, b_esatte):
                    prompt_retry = prompt + f"\n\nDIVIETO ASSOLUTO: NON restituire \"{lett}\" perché è stata bocciata dagli utenti ({'; '.join(divieti[:4])}). Riformula una traduzione italiana diversa e corretta."
                    raw_txt, _ = _chiama_gemini(prompt_retry, SYSTEM_INSTRUCTION_LIJ_TO_IT, schema=RispostaLijToIt)
                    dati = json.loads(raw_txt)
                    lett_2 = (dati.get("letterale_it") or "").strip()
                    if lett_2 and not _e_bocciata(lett_2, b_esatte):
                        lett = lett_2
                    graf = _post_pulisci_genovese(dati.get("grafia_corretta") or "") or graf
                    senso_2 = dati.get("varianti_senso") or []
                    per_senso = _ordina_e_marca_senso_it(senso_2, principale_letterale=lett, esatte_bocciate=b_esatte)
                trad_princ = lett or (per_senso[0]["testo"] if per_senso else "")
        except Exception as e:
            raise HTTPException(status_code=500, detail=str(e))
        if lingua_out:
            trad_princ = _traduci_uscita_straniera(trad_princ, lingua_out)
            for ps in per_senso:
                if ps.get("testo"):
                    ps["testo"] = _traduci_uscita_straniera(ps["testo"], lingua_out)
        if graf_esatta_adm:
            graf = graf_esatta_adm
        _res_out = {"traduzione": trad_princ, "attenzione": contiene_parola_gatto(trad_princ, lingua="it"), "per_senso": per_senso, "grafia_corretta": graf}
        _trad_cache_put(direzione, stile, lang_norm, testo_key, _res_out)
        return _res_out

    else:
        if lang_norm in ("es", "fr", "en"):
            src_nome = {"es": "spagnolo", "fr": "francese", "en": "inglese"}[lang_norm]
            testo_it = _ponte_straniero_a_italiano(testo, lingua_src=src_nome, cod_src=lang_norm)
            if testo_it:
                testo = testo_it
        voci_g, verbi_c, ex_w = cerca_aiuti_it_to_lij(testo)
        if lang_norm not in ("es", "fr", "en") and _sembra_lingua_straniera(testo, voci_g):
            testo_it = _ponte_straniero_a_italiano(testo)
            if testo_it:
                testo = testo_it
                voci_g, verbi_c, ex_w = cerca_aiuti_it_to_lij(testo)
        b_esatte, b_simili = _cerca_bocciate("it_to_lij", testo)
        blocco_b = _formatta_blocco_bocciate(b_esatte, b_simili)
        blocco_g = "\n".join(voci_g) if voci_g else "Nessuno."
        blocco_v = ("\nConiugazioni ufficiali:\n" + "\n".join(verbi_c)) if verbi_c else ""
        blocco_e = "\n".join([f"- ITA: {_taglia_esempio(e['it'])}\n  ZEN: {_taglia_esempio(e['lij'])}" for e in ex_w]) if ex_w else "Nessuno."

        if stile == "letterale":
            prompt = f"Lemmi TIG:\n{blocco_g}{blocco_v}\n\nEsempi Grafîa Ofiçiâ:\n{blocco_e}{blocco_b}\n\nTraduci dall'italiano al genovese (Grafîa Ofiçiâ) in modo FEDELE E LETTERALE, mantenendo rigorosamente genere, numero e accordi in tutta la frase. Rispondi SOLO con la traduzione:\n---\n{testo}\n---"
            try:
                raw_txt, _ = _chiama_gemini(prompt, build_sys_it_to_lij(), think_override=think_trad)
                trad_princ = _post_pulisci_genovese(raw_txt)
                if _e_bocciata(trad_princ, b_esatte):
                    prompt_retry = prompt + f"\n\nDIVIETO ASSOLUTO: NON restituire \"{trad_princ}\" perché è stata bocciata dagli utenti. Riformula da zero una traduzione diversa e corretta in Grafîa Ofiçiâ."
                    raw_txt, _ = _chiama_gemini(prompt_retry, build_sys_it_to_lij())
                    cand_2 = _post_pulisci_genovese(raw_txt)
                    if cand_2:
                        trad_princ = cand_2
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))
            _res_out = {"traduzione": trad_princ, "attenzione": contiene_parola_gatto(trad_princ, lingua="lij"), "per_senso": [], "grafia_corretta": ""}
            _trad_cache_put(direzione, stile, lang_norm, testo_key, _res_out)
            return _res_out

        elif stile == "idiomatica":
            prompt = f"""Lemmi TIG:
{blocco_g}{blocco_v}

Esempi Grafîa Ofiçiâ:
{blocco_e}{blocco_b}

Traduci 'per senso' (naturale/idiomatica) in genovese (Grafîa Ofiçiâ). Restituisci in JSON 'varianti_senso' con 1 fino a 3 alternative genovesi REALMENTE ESISTENTI e autentiche: NON inventare parole né forzare espressioni di cui non sei certo al 100% (se ne conosci solo 1 vera, mettine solo 1; se una ha parole colorite/volgari, metti prima almeno 1 alternativa pulita autentica se esiste).
Frase:
---
{testo}
---"""
            try:
                raw_txt, _ = _chiama_gemini(prompt, build_sys_it_to_lij(), schema=RispostaItToLijSenso, think_override=think_trad)
                dati = json.loads(raw_txt)
                raw_vars = dati.get("varianti_senso") or []
                filtrate = [v for v in raw_vars if not _e_bocciata(_post_pulisci_genovese(str(v)), b_esatte)]
                ordinate = _ordina_e_marca_senso(filtrate)
                if not ordinate and b_esatte:
                    divieti = "; ".join(b["trad"] for b in b_esatte[:4])
                    prompt_retry = prompt + f"\n\nDIVIETO ASSOLUTO: hai proposto solo traduzioni bocciate ({divieti}). Proponi 1-3 alternative diverse e corrette."
                    raw_txt, _ = _chiama_gemini(prompt_retry, build_sys_it_to_lij(), schema=RispostaItToLijSenso)
                    dati = json.loads(raw_txt)
                    raw_vars = dati.get("varianti_senso") or []
                    filtrate = [v for v in raw_vars if not _e_bocciata(_post_pulisci_genovese(str(v)), b_esatte)]
                    ordinate = _ordina_e_marca_senso(filtrate)
                if not ordinate:
                    ordinate = _ordina_e_marca_senso(raw_vars)
                if not ordinate:
                    raise RuntimeError("Nessuna traduzione prodotta")
                trad_princ = ordinate[0]["testo"]
                att_princ = ordinate[0]["attenzione"]
                altre = ordinate[1:]
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))
            _res_out = {"traduzione": trad_princ, "attenzione": att_princ, "per_senso": altre, "grafia_corretta": ""}
            _trad_cache_put(direzione, stile, lang_norm, testo_key, _res_out)
            return _res_out

        else:
            prompt = f"""Lemmi TIG:
{blocco_g}{blocco_v}

Esempi Grafîa Ofiçiâ:
{blocco_e}{blocco_b}

Restituisci in JSON:
- 'letterale': la traduzione principale FEDELE e LETTERALE in Grafîa Ofiçiâ (rispettando genere, numero e accordi in tutta la frase).
- 'varianti_senso': lista (da 0 a 3 elementi) di traduzioni 'per senso' / idiomatiche / metaforiche REALMENTE USATE dai genovesi. Proponi 1-2 alternative genovesi naturali, colloquiali o idiomatiche diverse dalla letterale ogniqualvolta esista una resa spontanea o un modo di dire autentico (senza mai inventare parole); lascia [] solo se non esiste alcuna alternativa naturale. Se ci sono varianti volgari autentiche, metti prima almeno 1 alternativa pulita autentica.
Frase:
---
{testo}
---"""
            try:
                raw_txt, _ = _chiama_gemini(prompt, build_sys_it_to_lij(), schema=RispostaItToLijEntrambe, think_override=think_trad)
                dati = json.loads(raw_txt)
                trad_lett = _post_pulisci_genovese(dati.get("letterale") or "")
                vars_raw = [v for v in (dati.get("varianti_senso") or []) if not _e_bocciata(_post_pulisci_genovese(str(v)), b_esatte)]
                if _e_bocciata(trad_lett, b_esatte):
                    divieti = "; ".join(b["trad"] for b in b_esatte[:4])
                    prompt_retry = prompt + f"\n\nDIVIETO ASSOLUTO: NON usare \"{trad_lett}\" né nessuna delle versioni bocciate ({divieti}). Riformula una traduzione corretta e diversa in Grafîa Ofiçiâ."
                    raw_txt, _ = _chiama_gemini(prompt_retry, build_sys_it_to_lij(), schema=RispostaItToLijEntrambe)
                    dati = json.loads(raw_txt)
                    cand_lett = _post_pulisci_genovese(dati.get("letterale") or "")
                    if cand_lett and not _e_bocciata(cand_lett, b_esatte):
                        trad_lett = cand_lett
                    vars_raw = [v for v in (dati.get("varianti_senso") or []) if not _e_bocciata(_post_pulisci_genovese(str(v)), b_esatte)]
                per_senso = _ordina_e_marca_senso(vars_raw, principale_letterale=trad_lett)
            except Exception as e:
                raise HTTPException(status_code=500, detail=str(e))
            _res_out = {"traduzione": trad_lett, "attenzione": contiene_parola_gatto(trad_lett, lingua="lij"), "per_senso": per_senso, "grafia_corretta": ""}
            _trad_cache_put(direzione, stile, lang_norm, testo_key, _res_out)
            return _res_out


@app.post("/traduci")
def traduci(request: Request, req: RichiestaTraduzione):
    _controlla_rate_limit(request, "traduci_min", 20, 60)
    _controlla_rate_limit(request, "traduci_ora", 150, 3600)
    return _esegui_traduzione(req.testo, req.direzione, req.stile, lang=req.lang)


def _prompt_ocr(direzione: str) -> str:
    if direzione == "lij_to_it":
        return (
            "Trascrivi fedelmente tutto il testo leggibile presente in questo file/immagine. "
            "Il testo potrebbe essere in lingua genovese/ligure (anche con grafia popolare o caratteri come æ, ç, ê, ô, û, ò, ö, à, ì, î, ù): "
            "NON tradurre e NON italianizzare o correggere le parole, trascrivile esattamente come sono scritte mantenendo la punteggiatura naturale. "
            "Rispondi SOLO con il testo trascritto, senza commenti né virgolette attorno. "
            "Se non c'è alcun testo leggibile, rispondi esattamente: NESSUN_TESTO"
        )
    return (
        "Trascrivi fedelmente tutto il testo leggibile presente in questo file/immagine, mantenendo la punteggiatura naturale. "
        "NON tradurre e NON aggiungere commenti né virgolette attorno. "
        "Se non c'è alcun testo leggibile, rispondi esattamente: NESSUN_TESTO"
    )


def _estrai_testo_da_file(nome_file: str, contenuto_base64: str, direzione_ocr: str = "it_to_lij") -> tuple[str, bool]:
    try:
        raw_bytes = base64.b64decode(contenuto_base64)
    except Exception:
        raise HTTPException(status_code=400, detail="File non valido")
    if len(raw_bytes) > 6 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File troppo grande (massimo 6 MB).")
    if len(raw_bytes) < 10:
        raise HTTPException(status_code=400, detail="File vuoto.")

    ext = os.path.splitext((nome_file or "").lower())[1]
    mime_img = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    testo_estratto = ""

    try:
        if ext in mime_img:
            raw_ocr, _ = _chiama_gemini(
                [types.Part.from_bytes(data=raw_bytes, mime_type=mime_img[ext]), _prompt_ocr(direzione_ocr)],
                "Sei un sistema OCR preciso e fedele. Trascrivi esattamente il testo visibile senza tradurlo né modificarlo.",
            )
            testo_estratto = "" if raw_ocr.strip() == "NESSUN_TESTO" else raw_ocr.strip()
        elif ext == ".docx":
            from docx import Document
            doc = Document(io.BytesIO(raw_bytes))
            righe = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
            for tab in doc.tables:
                for riga in tab.rows:
                    c = [x.text.strip() for x in riga.cells if x.text.strip()]
                    if c:
                        righe.append(" | ".join(c))
            testo_estratto = "\n".join(righe)
        elif ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(io.BytesIO(raw_bytes))
            testo_estratto = "\n".join([(p.extract_text() or "").strip() for p in reader.pages[:15] if (p.extract_text() or "").strip()]).strip()
            if len(testo_estratto) < 25:
                raw_ocr, _ = _chiama_gemini(
                    [types.Part.from_bytes(data=raw_bytes, mime_type="application/pdf"), _prompt_ocr(direzione_ocr)],
                    "Sei un sistema OCR preciso e fedele. Trascrivi esattamente il testo visibile senza tradurlo né modificarlo.",
                )
                testo_estratto = "" if raw_ocr.strip() == "NESSUN_TESTO" else raw_ocr.strip()
        elif ext in (".txt", ".csv", ".md"):
            try:
                testo_estratto = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                testo_estratto = raw_bytes.decode("cp1252", errors="replace")
        elif ext == ".doc":
            raise HTTPException(status_code=400, detail="Formato .doc troppo vecchio: salvalo prima in .docx o .pdf.")
        else:
            raise HTTPException(status_code=400, detail=f"Formato {ext or 'sconosciuto'} non supportato (usa foto, .jpg, .png, .pdf, .docx o .txt).")
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Errore lettura file: {e}")

    testo_estratto = re.sub(r"[ \t]+", " ", testo_estratto)
    testo_estratto = re.sub(r"\n{3,}", "\n\n", testo_estratto).strip()
    if not testo_estratto:
        raise HTTPException(status_code=400, detail="Nessun testo leggibile trovato nell'immagine o nel documento.")

    troncato = False
    if len(testo_estratto) > 1500:
        troncato = True
        taglio = testo_estratto[:1500].rsplit(" ", 1)[0].strip()
        testo_estratto = taglio if len(taglio) >= 200 else testo_estratto[:1500].strip()

    return testo_estratto, troncato


@app.post("/traduci_file")
def traduci_file(request: Request, req: RichiestaTraduciFile):
    _controlla_rate_limit(request, "traduci_file_min", 10, 60)
    _controlla_rate_limit(request, "traduci_file_ora", 50, 3600)
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=500, detail="Manca la chiave GEMINI_API_KEY")
    testo_estratto, troncato = _estrai_testo_da_file(req.nome_file, req.contenuto_base64, req.direzione)
    ris = _esegui_traduzione(testo_estratto, req.direzione, req.stile, lang=req.lang)
    return {**ris, "testo_riconosciuto": testo_estratto, "troncato": troncato}


STORICI_DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "dizionari_storici.db")
_STORICI_SCHEMA_OK = None
if os.path.exists(STORICI_DB_PATH):
    try:
        _c_chk = sqlite3.connect(f"file:{STORICI_DB_PATH}?mode=ro", uri=True, timeout=2.0)
        _cols_chk = {r[1] for r in _c_chk.execute("PRAGMA table_info(voci)").fetchall()}
        _STORICI_SCHEMA_OK = "it_gloss_norm" in _cols_chk
        _c_chk.close()
    except Exception:
        _STORICI_SCHEMA_OK = False


def _norm_storico(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("æ", "e").replace("œ", "e")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = s.replace("nh", "nn")
    s = re.sub(r"([a-z])\1+", r"\1", s)
    s = re.sub(r"\b([a-z]{2,})u\b", r"\1o", s)
    return s


def _norm_it_storico(s: str) -> str:
    s = unicodedata.normalize("NFKD", (s or "").lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.replace("æ", "e").replace("œ", "e")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _cerca_dizionari_storici(query: str, verso: str, risultati_tig: list) -> list:
    if not os.path.exists(STORICI_DB_PATH):
        return []
    q_zen = _norm_storico(query)
    q_it = _norm_it_storico(query)
    if len(q_it) < 2 and len(q_zen) < 2:
        return []

    lemma_terms = []
    if q_zen:
        base_terms = [q_zen]
        if "ae" in q_zen:
            base_terms.append(q_zen.replace("ae", "e"))
        for bt in list(base_terms):
            if bt.endswith("o") and len(bt) >= 3:
                base_terms.append(bt[:-1] + "e")
            if "oa" in bt:
                base_terms.append(bt.replace("oa", "ua"))
            elif "ua" in bt:
                base_terms.append(bt.replace("ua", "oa"))
        for bt in base_terms:
            if bt not in lemma_terms:
                lemma_terms.append(bt)

    it_terms = []
    if verso == "it":
        if q_it:
            it_terms.append(q_it)
    else:
        for r in (risultati_tig or [])[:2]:
            ita_raw = re.sub(r"/\d+\b", "", (r.get("ita") or "")).strip()
            for part in re.split(r"[,;/()]", ita_raw):
                pn = _norm_it_storico(part)
                if len(pn) >= 3 and len(pn.split()) <= 2 and pn not in it_terms and pn != q_it:
                    it_terms.append(pn)
                if len(it_terms) >= 2:
                    break
            if len(it_terms) >= 2:
                break

    conn = None
    try:
        if _STORICI_SCHEMA_OK is False:
            return []
        conn = sqlite3.connect(f"file:{STORICI_DB_PATH}?mode=ro", uri=True, timeout=2.0)
        cur = conn.cursor()

        cand_map = {}
        if verso == "lij":
            for t in lemma_terms:
                rows = cur.execute(
                    "SELECT id, fonte, anno, pagina, lemma, lemma_norm, it_gloss_norm, testo, noisy "
                    "FROM voci WHERE lemma_norm = ? OR lemma_norm LIKE ? LIMIT 24",
                    (t, f"{t} %"),
                ).fetchall()
                for rw in rows:
                    cand_map[rw[0]] = rw

        for t in it_terms[:3]:
            rows = cur.execute(
                "SELECT id, fonte, anno, pagina, lemma, lemma_norm, it_gloss_norm, testo, noisy "
                "FROM voci WHERE it_gloss_norm = ? OR it_gloss_norm LIKE ? LIMIT 60",
                (t, f"{t} %"),
            ).fetchall()
            for rw in rows:
                cand_map.setdefault(rw[0], rw)

            words = [w for w in t.split() if len(w) >= 2]
            if words:
                fts_q = 'it_gloss_norm : "' + " ".join(words) + '"'
                try:
                    rows = cur.execute(
                        "SELECT v.id, v.fonte, v.anno, v.pagina, v.lemma, v.lemma_norm, v.it_gloss_norm, v.testo, v.noisy "
                        "FROM voci v JOIN voci_fts f ON v.id = f.rowid WHERE voci_fts MATCH ? LIMIT 40",
                        (fts_q,),
                    ).fetchall()
                    for rw in rows:
                        cand_map.setdefault(rw[0], rw)
                except Exception:
                    pass

        scored = []
        for rw in cand_map.values():
            _, fonte, anno, pagina, lemma, lemma_norm, it_gn, testo, noisy = rw
            if verso == "lij" and (lemma_norm in lemma_terms or any(lemma_norm.startswith(t + " ") for t in lemma_terms)):
                rank = 0
            elif any(it_gn == t for t in it_terms):
                rank = 0 if verso == "it" else 1
            elif any(it_gn.startswith(t + " ") for t in it_terms):
                rank = 1
            elif any(f" {t} " in f" {it_gn[:45]} " for t in it_terms) and not any(it_gn.startswith(x) for x in ("messere", "disdetta", "mezzano", "dozzinante", "pigionale", "rovistare")):
                rank = 2
            else:
                continue
            scored.append((rank, noisy, anno, len(it_gn), len(lemma), pagina, fonte, lemma, testo))

        ha_diretti = any(x[0] <= 1 for x in scored)
        scored.sort(key=lambda x: (x[0], x[1], x[2], x[3], x[4], x[5]))
        out_st = []
        per_fonte = {}
        for rank, noisy, anno, _, _, pagina, fonte, lemma, testo in scored:
            if ha_diretti and rank >= 2:
                continue
            if per_fonte.get(fonte, 0) >= 2:
                continue
            per_fonte[fonte] = per_fonte.get(fonte, 0) + 1
            out_st.append({"fonte": fonte, "anno": anno, "pagina": pagina, "lemma": lemma, "testo": testo})
            if len(out_st) >= 14:
                break
        return out_st
    except Exception:
        return []
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass


def _split_varianti_zen_preservando_paren(s: str) -> list:
    parts, cur, depth = [], [], 0
    for ch in (s or ""):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth > 0:
            depth -= 1
        if depth == 0 and ch in ",;|":
            tok = "".join(cur).strip()
            if tok:
                parts.append(tok)
            cur = []
        else:
            cur.append(ch)
    tok = "".join(cur).strip()
    if tok:
        parts.append(tok)
    return parts


def _chiave_var_zen(v: str) -> str:
    v_no_p = re.sub(r"\([^)]*\)", "", v or "").strip()
    return re.sub(r"\s+", " ", normalizza_zen(v_no_p)).strip()


def _unisci_varianti_zen(z1: str, z2: str) -> str:
    vars1 = _split_varianti_zen_preservando_paren(z1)
    vars2 = _split_varianti_zen_preservando_paren(z2)
    ris = list(vars1)
    chiavi = {_chiave_var_zen(x): i for i, x in enumerate(ris) if _chiave_var_zen(x)}
    for v in vars2:
        cv = _chiave_var_zen(v)
        if not cv:
            continue
        if cv in chiavi:
            # Se la nuova variante ha una nota tra parentesi in piu, preferisci la forma piu ricca
            idx_e = chiavi[cv]
            if "(" in v and "(" not in ris[idx_e]:
                ris[idx_e] = v
        else:
            chiavi[cv] = len(ris)
            ris.append(v)
    return ", ".join(ris)


def _traduci_lista_it_a_es(voci_it: list[str]) -> list[str]:
    mancanti = [v for v in voci_it if v and v not in _IT_TO_ES_GLOSS_CACHE]
    if mancanti and os.environ.get("GEMINI_API_KEY"):
        try:
            blocco = "\n".join(f"{idx+1}. {val}" for idx, val in enumerate(mancanti))
            prompt = (
                "Traduci fedelmente in spagnolo naturale ogni voce italiana numerata qui sotto (significati di dizionario). "
                "Mantieni lo stesso numero di righe e la numerazione `N. traduzione`, senza aggiungere spiegazioni:\n" + blocco
            )
            raw, _ = _chiama_gemini(prompt, "Sei un lessicografo italiano-spagnolo preciso e sintetico.")
            righe = [r.strip() for r in (raw or "").splitlines() if r.strip()]
            mappa = {}
            for r in righe:
                mm = re.match(r"^(\d+)[.)\-:]\s*(.+)$", r)
                if mm:
                    mappa[int(mm.group(1)) - 1] = mm.group(2).strip()
            for idx, val in enumerate(mancanti):
                if idx in mappa and mappa[idx]:
                    _IT_TO_ES_GLOSS_CACHE[val] = mappa[idx]
        except Exception:
            pass
    if len(_IT_TO_ES_GLOSS_CACHE) > 2000:
        _IT_TO_ES_GLOSS_CACHE.clear()
    return [_IT_TO_ES_GLOSS_CACHE.get(v, v) for v in voci_it]


_ES_IT_DIZ_CACHE = {}
_IT_ES_DIZ_CACHE = {}


def _diz_straniera_a_it(q_src: str, sl: str = "es") -> str:
    k = (sl, (q_src or "").strip().lower())
    if not k[1]:
        return ""
    if k in _ES_IT_DIZ_CACHE:
        return _ES_IT_DIZ_CACHE[k]
    cands = []
    try:
        import urllib.request, urllib.parse
        qu = urllib.parse.quote(q_src)
        url = f"https://translate.googleapis.com/translate_a/single?client=gtx&sl={sl}&tl=it&dt=t&dt=bd&q={qu}"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=8) as r:
            arr = json.loads(r.read().decode("utf-8"))
        # Dizionario sinonimi (dt=bd)
        if len(arr) > 1 and isinstance(arr[1], list):
            for grp in arr[1]:
                if isinstance(grp, list) and len(grp) > 1 and isinstance(grp[1], list):
                    for w in grp[1][:3]:
                        ws = re.sub(r"^(il |lo |la |i |gli |le |l'|un |una |uno )", "", str(w).strip().lower()).strip()
                        if ws and ws not in cands:
                            cands.append(ws)
        # Traduzione diretta (dt=t)
        if arr and isinstance(arr[0], list):
            t_dir = "".join(seg[0] for seg in arr[0] if seg and seg[0]).strip().lower()
            t_dir = re.sub(r"^(il |lo |la |i |gli |le |l'|un |una |uno )", "", t_dir).strip()
            if t_dir and t_dir not in cands:
                cands.append(t_dir)
    except Exception:
        pass
    ris = ", ".join(cands[:3])
    if ris:
        if len(_ES_IT_DIZ_CACHE) > 2000:
            _ES_IT_DIZ_CACHE.clear()
        _ES_IT_DIZ_CACHE[k] = ris
    return ris



def _diz_batch_it_a_straniera(testi: list[str], tl: str = "es") -> dict[str, str]:
    mappa = {}
    mancanti = []
    for t in testi:
        tc = (t or "").strip()
        if not tc:
            continue
        ck = (tl, tc)
        if ck in _IT_ES_DIZ_CACHE:
            mappa[tc] = _IT_ES_DIZ_CACHE[ck]
        elif tc not in mancanti:
            mancanti.append(tc)
    if not mancanti:
        return mappa
    lingua_nome = {"es": "spagnolo", "fr": "francese", "en": "inglese"}.get(tl, "spagnolo")
    chunk = mancanti[:60]
    for i in range(0, len(chunk), 15):
        sub = chunk[i:i+15]
        joined = "\n".join(sub)
        tr_joined = _traduci_fallback_web(joined, "it", tl)
        if not tr_joined:
            tr_joined = _traduci_uscita_straniera(joined, lingua_nome)
        parts = [p.strip() for p in (tr_joined or "").splitlines() if p.strip()]
        if len(parts) == len(sub):
            for orig_t, tr_t in zip(sub, parts):
                val = tr_t or orig_t
                if len(_IT_ES_DIZ_CACHE) > 6000:
                    _IT_ES_DIZ_CACHE.clear()
                _IT_ES_DIZ_CACHE[(tl, orig_t)] = val
                mappa[orig_t] = val
        else:
            for orig_t in sub:
                val = _traduci_fallback_web(orig_t, "it", tl) or orig_t
                _IT_ES_DIZ_CACHE[(tl, orig_t)] = val
                mappa[orig_t] = val
    return mappa

def _diz_batch_it_a_es(testi: list[str]) -> dict[str, str]:
    return _diz_batch_it_a_straniera(testi, "es")


@app.get("/cerca_tig")
def cerca_tig(request: Request, q: str = "", verso: str = "it", lang: str = "it"):
    lang_norm = (lang or "it").strip().lower()
    query_orig = (q or "").strip()
    if lang_norm not in ("es", "fr", "en") or not query_orig:
        return _cerca_tig_core(request, q=q, verso=verso)

    q_cerca = query_orig
    it_eq = ""
    if verso == "it":
        it_eq = _diz_straniera_a_it(query_orig, lang_norm)
        if it_eq:
            q_cerca = it_eq.split(",")[0].strip() or query_orig

    res = _cerca_tig_core(request, q=q_cerca, verso=verso)
    if verso == "it" and it_eq and "," in it_eq:
        es_seen = {(x.get("ita"), x.get("zen")) for x in (res.get("risultati") or [])}
        for alt in [x.strip() for x in it_eq.split(",")[1:3] if x.strip()]:
            r_alt = _cerca_tig_core(request, q=alt, verso=verso)
            for x in (r_alt.get("risultati") or [])[:4]:
                k_x = (x.get("ita"), x.get("zen"))
                if k_x not in es_seen:
                    es_seen.add(k_x)
                    res.setdefault("risultati", []).append(x)
    if verso == "it" and q_cerca.lower() != query_orig.lower() and not (res.get("risultati") or []):
        res = _cerca_tig_core(request, q=query_orig, verso=verso)

    out = res.get("risultati") or []
    if out:
        da_trad = []
        for r in out:
            ita_pul = re.sub(r"/\d+\b", "", (r.get("ita") or "")).strip()
            if ita_pul:
                da_trad.append(ita_pul)
            if r.get("verbo_it"):
                da_trad.append(str(r["verbo_it"]).strip())
        mappa_tr = _diz_batch_it_a_straniera(da_trad, lang_norm)
        lbl_map = {
            "es": ("💡 Encontrado en Zenéize:", "💡 Encontrado en Español:", "💡 ¿Quizás buscabas?"),
            "fr": ("💡 Trouvé en Zenéize :", "💡 Trouvé en Français :", "💡 Vouliez-vous dire ?"),
            "en": ("💡 Found in Zenéize:", "💡 Found in English:", "💡 Did you mean?"),
        }[lang_norm]
        for r in out:
            ita_pul = re.sub(r"/\d+\b", "", (r.get("ita") or "")).strip()
            if ita_pul in mappa_tr:
                r["ita_it"] = r.get("ita")
                r["ita"] = mappa_tr[ita_pul]
            vit = str(r.get("verbo_it") or "").strip()
            if vit and vit in mappa_tr:
                r["verbo_it"] = mappa_tr[vit]
            for f in (r.get("forme") or []):
                lbl = (f.get("label") or "")
                if lbl == "💡 Trovato in Zenéize:": f["label"] = lbl_map[0]
                elif lbl == "💡 Trovato in Italiano:": f["label"] = lbl_map[1]
                elif lbl == "💡 Forse cercavi:": f["label"] = lbl_map[2]
    return res


def _ipa_voce_zen(zen_v: str) -> str:
    if not zen_v:
        return ""
    try:
        from morfologia import _parola_a_ipa
    except Exception:
        return ""
    try:
        parti = _split_varianti_zen_preservando_paren(zen_v)
    except Exception:
        parti = [zen_v]
    if not parti:
        parti = [zen_v]
    ris = []
    visti = set()
    for p in parti[:3]:
        pul = re.sub(r"\([^)]*\)", "", p).strip()
        if not pul:
            continue
        tokens = re.findall(r"[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff\u00c6\u00e6\u0152\u0153\u0158\u0159]+(?:['\-][A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff\u00c6\u00e6\u0152\u0153\u0158\u0159]+)*", pul)
        if not tokens:
            continue
        ipa_toks = []
        for tk in tokens:
            ip = (_parola_a_ipa(tk) or "").strip("/").strip()
            if ip:
                ipa_toks.append(ip)
        if ipa_toks:
            s_ipa = "/" + " ".join(ipa_toks) + "/"
            if s_ipa not in visti:
                visti.add(s_ipa)
                ris.append(s_ipa)
    return ", ".join(ris)


def _cerca_tig_core(request: Request, q: str = "", verso: str = "it"):
    _controlla_rate_limit(request, "diz_min", 60, 60)
    _controlla_rate_limit(request, "diz_ora", 500, 3600)
    query = q.strip()
    if not query:
        return {"risultati": [], "storici": []}
    if len(query) > 120:
        raise HTTPException(status_code=400, detail="Ricerca troppo lunga.")

    candidati = []
    if verso == "lij":
        q_norm = re.sub(r"\s+", " ", normalizza_zen(query)).strip()
        q_cands = set(_espandi_zen_ricerca(q_norm))
        for zen_norm, varianti_norm, n_words, is_not_tig, is_v_hint, it_k, zen_v in TIG_ZEN_LISTA:
            if zen_norm == q_norm or q_norm in varianti_norm:
                tier = 0 if n_words <= 2 else 2
            elif any(v in q_cands for v in varianti_norm):
                tier = 1 if n_words <= 2 else 2
            elif zen_norm.startswith(q_norm + " ") or any(v.startswith(q_norm + " ") for v in varianti_norm):
                tier = 3
            elif q_norm in zen_norm.split() or any(q_norm in v.split() for v in varianti_norm):
                tier = 4
            elif zen_norm.startswith(q_norm) or any(v.startswith(q_norm) for v in varianti_norm):
                tier = 5
            elif len(q_norm) >= 3 and q_norm in zen_norm:
                tier = 6
            else:
                continue
            grp = 0 if tier <= 1 else tier
            candidati.append(((grp, is_not_tig, tier, is_v_hint, n_words, len(zen_norm), it_k), is_not_tig, n_words, it_k, zen_v))
    else:
        q_norm = re.sub(r"\s+", " ", normalizza_it(query)).strip()
        q_cands = set(espandi_candidati(q_norm))
        for it_base_norm, n_words, is_not_tig, is_v_hint, it_k, zen_v in TIG_IT_LISTA:
            if it_base_norm == q_norm:
                tier = 0 if n_words <= 2 else 2
            elif it_base_norm in q_cands:
                tier = 1 if n_words <= 2 else 2
            elif it_base_norm.startswith(q_norm + " "):
                tier = 3
            elif q_norm in it_base_norm.split():
                tier = 4
            elif it_base_norm.startswith(q_norm):
                tier = 5
            elif len(q_norm) >= 3 and q_norm in it_base_norm:
                tier = 6
            else:
                continue
            grp = 0 if tier <= 1 else tier
            candidati.append(((grp, is_not_tig, tier, is_v_hint, n_words, len(it_base_norm), it_k), is_not_tig, n_words, it_k, zen_v))

    ha_match_esatto = any(c[0][2] <= 1 for c in candidati)
    cross_hits = []
    if not ha_match_esatto and len(q_norm) >= 2:
        if verso == "it":
            qz = re.sub(r"\s+", " ", normalizza_zen(query)).strip()
            qz_cands = set(_espandi_zen_ricerca(qz))
            for zen_norm, varianti_norm, n_words, is_not_tig, is_v_hint, it_k, zen_v in TIG_ZEN_LISTA:
                if zen_norm == qz or qz in varianti_norm:
                    tier = 0 if n_words <= 2 else 2
                elif any(v in qz_cands for v in varianti_norm):
                    tier = 1 if n_words <= 2 else 2
                else:
                    continue
                cross_hits.append(((0 if tier <= 1 else tier, is_not_tig, tier, is_v_hint, n_words, len(zen_norm), it_k), is_not_tig, n_words, it_k, zen_v))
        else:
            qi = re.sub(r"\s+", " ", normalizza_it(query)).strip()
            qi_cands = set(espandi_candidati(qi))
            for it_base_norm, n_words, is_not_tig, is_v_hint, it_k, zen_v in TIG_IT_LISTA:
                if it_base_norm == qi:
                    tier = 0 if n_words <= 2 else 2
                elif it_base_norm in qi_cands:
                    tier = 1 if n_words <= 2 else 2
                else:
                    continue
                cross_hits.append(((0 if tier <= 1 else tier, is_not_tig, tier, is_v_hint, n_words, len(it_base_norm), it_k), is_not_tig, n_words, it_k, zen_v))
        cross_hits.sort(key=lambda x: x[0])

    # Se esiste match esatto tier==0, esclude gli scambi di vocale tier==1 (es. casa != caso)
    ha_tier_zero = any(c[0][2] == 0 for c in candidati)
    ha_parola_intera = any(c[0][2] <= 4 for c in candidati) or any(c[0][2] <= 4 for c in cross_hits)
    if ha_parola_intera:
        candidati = [c for c in candidati if c[0][2] <= 4 and (not ha_tier_zero or c[0][2] != 1)]
    elif any(c[0][2] == 5 for c in candidati):
        candidati = [c for c in candidati if c[0][2] <= 5]

    forse_cercavi = False
    if not candidati and not cross_hits and len(q_norm) >= 3:
        candidati = _cerca_forse_cercavi(q_norm, verso)
        forse_cercavi = bool(candidati)

    candidati.sort(key=lambda x: x[0])
    candidati = [(c[0], c[1], c[2], c[3], c[4], True) for c in cross_hits[:10]] + [(c[0], c[1], c[2], c[3], c[4], False) for c in candidati]

    out = []
    viste_coppie = set()
    for _, is_not_tig, n_words, it_k, zen_v, is_cross in candidati[:65]:
        it_b = re.sub(r"/\d+\b", "", it_k).strip().lower()
        zen_b = re.sub(r"\([^)]*\)", "", zen_v).strip().lower()
        if (it_b, zen_b) in viste_coppie:
            continue
        viste_coppie.add((it_b, zen_b))

        # Cerca se in out esiste gia una scheda con stesso it_b e almeno una variante genovese in comune -> UNISCI!
        keys_new = {_chiave_var_zen(x) for x in _split_varianti_zen_preservando_paren(zen_v)} - {""}
        unito = False
        for existing in out:
            ex_it_b = re.sub(r"/\d+\b", "", existing["ita"]).strip().lower()
            if ex_it_b == it_b:
                keys_ex = {_chiave_var_zen(x) for x in _split_varianti_zen_preservando_paren(existing["zen"])} - {""}
                if keys_new & keys_ex:
                    merged_zen = _unisci_varianti_zen(existing["zen"], zen_v)
                    if merged_zen != existing["zen"]:
                        existing["zen"] = merged_zen
                        existing["ipa"] = _ipa_voce_zen(merged_zen)
                        info_m = analizza_voce(existing["ita"], merged_zen, TABELLE_VERBI, VERBI_CONIUGATI)
                        existing["is_verbo"] = info_m["is_verbo"]
                        existing["verbo_zen"] = info_m["verbo_zen"]
                        existing["verbo_it"] = info_m["verbo_it"]
                        # Preserva eventuale banner cross/forse_cercavi in testa
                        banners = [fm for fm in existing["forme"] if fm.get("gruppo") == -1]
                        existing["forme"] = banners + list(info_m["forme"])
                    unito = True
                    break
        if unito:
            continue

        if len(out) >= 5:
            continue

        info = analizza_voce(it_k, zen_v, TABELLE_VERBI, VERBI_CONIUGATI)
        ipa_voce = _ipa_voce_zen(zen_v)
        forme_out = [
            fm for fm in info["forme"]
            if not (ipa_voce and str(fm.get("val") or "").strip().startswith("/") and str(fm.get("val") or "").strip().endswith("/"))
        ]
        if is_cross:
            forme_out.insert(0, {
                "label": "💡 Trovato in Zenéize:" if verso == "it" else "💡 Trovato in Italiano:",
                "val": re.sub(r"/\d+\b", "", it_k).strip() if verso == "it" else zen_v.split("|")[0].split(",")[0].strip(),
                "idem": True,
                "gruppo": -1,
            })
        elif forse_cercavi:
            sugg = zen_v.split("|")[0].split(",")[0].strip() if verso == "lij" else re.sub(r"/\d+\b", "", it_k).strip()
            forme_out.insert(0, {
                "label": "💡 Forse cercavi:",
                "val": sugg,
                "idem": True,
                "gruppo": -1,
            })
        out.append({
            "ita": it_k,
            "zen": zen_v,
            "ipa": ipa_voce,
            "is_verbo": info["is_verbo"],
            "verbo_zen": info["verbo_zen"],
            "verbo_it": info["verbo_it"],
            "forme": forme_out,
        })
    storici = _cerca_dizionari_storici(query, verso, out)
    return {"risultati": out, "storici": storici}



_RIMARIO_CACHE = None
_RIMARIO_LOCK = threading.Lock() if "threading" in globals() else __import__("threading").Lock()


def _chiave_rima_ipa(parola: str) -> tuple[str, str]:
    p = re.sub(r"[^a-zàèéìòóùâêîôûäöçæ'\-]", "", (parola or "").lower().strip()).strip("-'")
    if len(p) < 2:
        return "", ""
    try:
        from morfologia import _parola_a_ipa
        ipa = (_parola_a_ipa(p) or "").strip("/").strip()
    except Exception:
        ipa = ""
    if ipa and "ˈ" in ipa:
        dopo = ipa.split("ˈ", 1)[1]
        m_v = re.search(r"[aeɛiíoɔuyøæɑ].*$", dopo)
        if m_v:
            coda_stretta = m_v.group(0)
            coda_larga = re.sub(r"[ː]", "", coda_stretta)
            coda_larga = coda_larga.replace("ɛ", "e").replace("ɔ", "o").replace("ɑ", "a")
            return coda_stretta, coda_larga
    # Fallback ortografico dall'ultima vocale accentata o penultima vocale
    m_acc = list(re.finditer(r"[àáâèéêìíîòóôùúûöæ]", p))
    if m_acc:
        coda = p[m_acc[-1].start():]
        return coda, re.sub(r"[àáâ]", "a", re.sub(r"[èéê]", "e", re.sub(r"[ìíî]", "i", re.sub(r"[òóô]", "o", re.sub(r"[ùúû]", "u", coda)))))
    m_voc = list(re.finditer(r"[aeiouæö]", p))
    if m_voc:
        idx = m_voc[-2].start() if len(m_voc) >= 2 and p[-1] in "aeiou" else m_voc[-1].start()
        return p[idx:], p[idx:]
    return "", ""


def _pulisci_forme_zen_rimario(testo_zen: str) -> list[str]:
    out = []
    pul = re.sub(r"\([^)]*\)", " ", testo_zen or "")
    for pezzo in re.split(r"[|,/·;]+", pul):
        pz = pezzo.strip()
        if not pz or " " in pz:
            continue
        pz = re.sub(r"^(o |a |i |e |l'|un |unn-a )", "", pz, flags=re.I).strip()
        if len(pz) >= 2:
            out.append(pz)
    return out


RIMARIO_CACHE_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rimario_cache.json")


def _get_rimario_idx():
    global _RIMARIO_CACHE
    if _RIMARIO_CACHE is not None:
        return _RIMARIO_CACHE
    if os.path.exists(RIMARIO_CACHE_PATH):
        try:
            d_rim = json.load(open(RIMARIO_CACHE_PATH, encoding="utf-8"))
            _RIMARIO_CACHE = (d_rim.get("stretta", {}), d_rim.get("larga", {}))
            return _RIMARIO_CACHE
        except Exception:
            pass
    with _RIMARIO_LOCK:
        if _RIMARIO_CACHE is not None:
            return _RIMARIO_CACHE
        stretta_map = {}
        larga_map = {}
        visti = set()

        def aggiungi(parola: str, it_desc: str, tipo: str):
            pw = (parola or "").strip()
            if not pw or " " in pw or len(pw) < 2 or len(pw) > 32:
                return
            k_dup = (pw.lower(), tipo)
            if k_dup in visti:
                return
            cs, cl = _chiave_rima_ipa(pw)
            if not cs:
                return
            visti.add(k_dup)
            rec = {"zen": pw, "it": it_desc, "tipo": tipo}
            stretta_map.setdefault(cs, []).append(rec)
            larga_map.setdefault(cl, []).append(rec)

        for it_k, zen_v in list(TIG_IT_MAP.items()) if "TIG_IT_MAP" in globals() else []:
            pass

        # Lemmi principali da TIG_ZEN_LISTA (include TIG + mio_glossario)
        for _zn, _vn, _nw, _nt, _vh, it_k, zen_v in TIG_ZEN_LISTA:
            it_clean = re.sub(r"/\d+\b", "", str(it_k or "")).strip()
            forme_base = _pulisci_forme_zen_rimario(str(zen_v or ""))
            for fb in forme_base:
                aggiungi(fb, it_clean, "lemma")
            # Forme flesse da analizza_voce (m.s., f.s., m.pl., f.pl.)
            try:
                info = analizza_voce(it_k, zen_v, TABELLE_VERBI, VERBI_CONIUGATI)
                for fm in (info.get("forme") or []):
                    val = str(fm.get("val") or "").strip()
                    lbl = str(fm.get("label") or "").strip()
                    if val and " " not in val and fm.get("gruppo", 0) >= 0:
                        aggiungi(val, f"{it_clean} ({lbl})" if lbl else it_clean, "flessa")
            except Exception:
                pass

        # Tutte le forme coniugate dei verbi completi (Bampi) e verbi_coniugati
        for v_k, tab in (TABELLE_VERBI or {}).items():
            raw_inf = tab.get("infinito") or v_k or ""
            inf = (raw_inf[0] if isinstance(raw_inf, list) and raw_inf else str(raw_inf)).strip()
            raw_it = tab.get("it")
            it_v = ", ".join(str(x).strip() for x in raw_it if str(x).strip()) if isinstance(raw_it, list) else str(raw_it or "").strip()
            desc_base = f"verbo {inf}" + (f" ({it_v})" if it_v else "")
            for sez in ("indicativo", "congiuntivo", "condizionale"):
                mod = tab.get(sez)
                if isinstance(mod, dict):
                    for tempo_n, forme in mod.items():
                        if isinstance(forme, list):
                            for fr in forme:
                                for tok in re.split(r"[/,;]+", str(fr or "")):
                                    ult = tok.strip().split()[-1] if tok.strip() else ""
                                    if ult:
                                        aggiungi(ult, f"{desc_base} · {tempo_n}", "verbo")
                        elif isinstance(forme, dict):
                            for pers, fr in forme.items():
                                for tok in re.split(r"[/,;]+", str(fr or "")):
                                    ult = tok.strip().split()[-1] if tok.strip() else ""
                                    if ult:
                                        aggiungi(ult, f"{desc_base} · {tempo_n} {pers}", "verbo")
            for k_s in ("imperativo", "gerundio", "participio"):
                val = tab.get(k_s)
                items = val if isinstance(val, list) else (list(val.values()) if isinstance(val, dict) else [val])
                for fr in items:
                    for tok in re.split(r"[/,;]+", str(fr or "")):
                        ult = tok.strip().split()[-1] if tok.strip() else ""
                        if ult:
                            aggiungi(ult, f"{desc_base} · {k_s}", "verbo")

        for inf_k, vc in (VERBI_CONIUGATI or {}).items():
            if isinstance(vc, dict):
                raw_it = vc.get("it")
                it_v = ", ".join(str(x).strip() for x in raw_it if str(x).strip()) if isinstance(raw_it, list) else str(raw_it or "").strip()
                desc_base = f"verbo {inf_k}" + (f" ({it_v})" if it_v else "")
                for k_f, v_f in vc.items():
                    if k_f in ("it", "zen", "infinito", "note"):
                        continue
                    vals = v_f if isinstance(v_f, list) else (list(v_f.values()) if isinstance(v_f, dict) else [v_f])
                    for fr in vals:
                        for tok in re.split(r"[/,;]+", str(fr or "")):
                            ult = tok.strip().split()[-1] if tok.strip() else ""
                            if ult:
                                aggiungi(ult, f"{desc_base} · {k_f}", "verbo")

        _RIMARIO_CACHE = (stretta_map, larga_map)
        return _RIMARIO_CACHE


@app.get("/api/rimario")
def api_rimario(request: Request, q: str = "", lang: str = "it", limit: int = 120):
    _controlla_rate_limit(request, "rimario_min", 40, 60)
    parola = re.sub(r"\s+", " ", (q or "")).strip()
    if not parola or len(parola) > 40:
        raise HTTPException(status_code=400, detail="Inserisci una singola parola genovese.")
    parola_tok = parola.split()[-1]
    cs, cl = _chiave_rima_ipa(parola_tok)
    if not cs:
        return {"parola": parola_tok, "rima_ipa": "", "esatte": [], "assonanti": []}
    stretta_map, larga_map = _get_rimario_idx()
    lim = max(20, min(250, limit))
    p_low = parola_tok.lower()
    esatte = [r for r in stretta_map.get(cs, []) if r["zen"].lower() != p_low]
    visti_e = {r["zen"].lower() for r in esatte}
    assonanti = [r for r in larga_map.get(cl, []) if r["zen"].lower() != p_low and r["zen"].lower() not in visti_e]

    # Ordina: lemmi prima, poi flessa, poi verbo, poi alfabetico
    ord_t = {"lemma": 0, "flessa": 1, "verbo": 2}
    esatte.sort(key=lambda r: (ord_t.get(r["tipo"], 3), _chiave_ordine_zen(r["zen"])))
    assonanti.sort(key=lambda r: (ord_t.get(r["tipo"], 3), _chiave_ordine_zen(r["zen"])))
    esatte = esatte[:lim]
    assonanti = assonanti[:60]

    ln_r = (lang or "it").strip().lower()
    if ln_r in ("es", "fr", "en"):
        da_tr = list({r["it"] for r in (esatte + assonanti) if r.get("it")})[:30]
        if da_tr:
            m_es = _diz_batch_it_a_straniera(da_tr, ln_r)
            esatte = [{**r, "it": m_es.get(r["it"], r["it"])} for r in esatte]
            assonanti = [{**r, "it": m_es.get(r["it"], r["it"])} for r in assonanti]

    return {"parola": parola_tok, "rima_ipa": f"/{cs}/", "esatte": esatte, "assonanti": assonanti}


CATEGORIE_DIZ_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "categorie_dizionario.json")


@app.get("/api/dizionario/categorie")
def api_dizionario_categorie():
    if not os.path.exists(CATEGORIE_DIZ_PATH):
        return {"categorie": [], "voci": []}
    try:
        with open(CATEGORIE_DIZ_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {"categorie": data.get("categorie", []), "voci": data.get("voci", [])}
    except Exception:
        return {"categorie": [], "voci": []}


@app.post("/api/dizionario/proponi")
def _invia_notifica_email_bg(oggetto: str, corpo: str):
    def _worker():
        dest = os.environ.get("CONTATTO_EMAIL", "tigpiu@outlook.com").strip() or "tigpiu@outlook.com"
        resend_key = os.environ.get("RESEND_API_KEY", "").strip()
        if resend_key:
            try:
                import urllib.request
                payload = json.dumps({
                    "from": os.environ.get("RESEND_FROM", "teIGa <onboarding@resend.dev>").strip(),
                    "to": [dest],
                    "subject": oggetto,
                    "text": corpo,
                }).encode("utf-8")
                req_http = urllib.request.Request(
                    "https://api.resend.com/emails",
                    data=payload,
                    headers={"Authorization": f"Bearer {resend_key}", "Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req_http, timeout=10):
                    pass
                return
            except Exception as e:
                print(f"[Avviso Resend email] {e}", flush=True)
        smtp_host = os.environ.get("SMTP_HOST", "").strip()
        smtp_user = os.environ.get("SMTP_USER", "").strip()
        smtp_pass = os.environ.get("SMTP_PASS", "").strip()
        if smtp_host and smtp_user and smtp_pass:
            try:
                import smtplib
                from email.message import EmailMessage
                msg = EmailMessage()
                msg["Subject"] = oggetto
                msg["From"] = smtp_user
                msg["To"] = dest
                msg.set_content(corpo)
                port = int(os.environ.get("SMTP_PORT", "465"))
                if port == 465:
                    with smtplib.SMTP_SSL(smtp_host, port, timeout=10) as s:
                        s.login(smtp_user, smtp_pass)
                        s.send_message(msg)
                else:
                    with smtplib.SMTP(smtp_host, port, timeout=10) as s:
                        s.starttls()
                        s.login(smtp_user, smtp_pass)
                        s.send_message(msg)
            except Exception as e:
                print(f"[Avviso SMTP email] {e}", flush=True)
    try:
        import threading
        threading.Thread(target=_worker, daemon=True).start()
    except Exception:
        pass


def api_dizionario_proponi(request: Request, req: RichiestaProponiParola):
    _controlla_rate_limit(request, "proponi_min", 3, 60)
    cfg_corrente = carica_app_config() if "carica_app_config" in globals() else {}
    solo_loggati = bool(cfg_corrente.get("proponi_solo_loggati", False))
    utente_ok = None
    if (req.username or "").strip() and (req.pin or "").strip():
        try:
            utente_ok = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
        except HTTPException:
            if solo_loggati:
                raise HTTPException(status_code=403, detail="Per proporre una parola devi prima accedere con un account valido.")
            utente_ok = None
    elif solo_loggati:
        raise HTTPException(status_code=403, detail="Per proporre una parola effettua prima l'accesso nella scheda Info.")
    if utente_ok is not None:
        _controlla_rate_limit(request, f"proponi_g_u_{utente_ok['username']}", 10, 86400)
    else:
        _controlla_rate_limit(request, "proponi_giorno", 3, 86400)
    parola_it = re.sub(r"\s+", " ", (req.parola_it or "")).strip()
    proposta_lij = re.sub(r"\s+", " ", (req.proposta_lij or "")).strip()
    nota = re.sub(r"\s+", " ", (req.nota or "")).strip()
    if len(parola_it) < 2 or len(parola_it) > 120:
        raise HTTPException(status_code=400, detail="Scrivi una parola italiana tra 2 e 120 caratteri.")
    if len(proposta_lij) > 120 or len(nota) > 120:
        raise HTTPException(status_code=400, detail="Proposta o nota troppo lunga (massimo 120 caratteri).")
    try:
        _supa_req(
            "POST",
            "",
            {
                "parola_it": parola_it,
                "proposta_lij": proposta_lij,
                "nota": nota,
                "stato": "in_attesa",
            },
            tabella="proposte_parole",
        )
        _invia_notifica_email_bg(
            f"[teIGa] Nuova proposta parola: {parola_it}",
            f"Parola italiana: {parola_it}\nProposta zenéize: {proposta_lij or '-'}\nNota: {nota or '-'}",
        )
        return {"ok": True}
    except Exception:
        raise HTTPException(status_code=503, detail="Servizio proposte momentaneamente non disponibile.")


@app.post("/api/traduttore/proponi_correzione")
def api_traduttore_proponi_correzione(request: Request, req: RichiestaProponiCorrezione):
    _controlla_rate_limit(request, "proponi_corr_min", 6, 60)
    utente_ok = None
    if (req.username or "").strip() and (req.pin or "").strip():
        try:
            utente_ok = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
        except HTTPException:
            utente_ok = None
    if utente_ok is not None:
        _controlla_rate_limit(request, f"proponi_corr_u_{utente_ok['username']}", 20, 86400)
    else:
        _controlla_rate_limit(request, "proponi_corr_g", 8, 86400)
    orig = re.sub(r"\s+", " ", (req.originale or "")).strip()
    corr = re.sub(r"\s+", " ", (req.correzione_utente or "")).strip()
    trad_app = re.sub(r"\s+", " ", (req.traduzione_app or "")).strip()
    nota_u = re.sub(r"\s+", " ", (req.nota or "")).strip()
    if len(orig) < 1 or len(corr) < 1:
        raise HTTPException(status_code=400, detail="Scrivi la correzione suggerita prima di inviare.")
    dir_tag = "IT->ZE" if (req.direzione or "").startswith("it") else "ZE->IT"
    parola_it_val = f"[CORREZIONE {dir_tag}] {orig}"[:240]
    proposta_lij_val = corr[:240]
    parti_nota = []
    if trad_app:
        parti_nota.append(f"App: {trad_app}")
    if 1 <= (req.voto or 0) <= 10:
        parti_nota.append(f"Voto: {req.voto}/10")
    if utente_ok is not None:
        parti_nota.append(f"Utente: {utente_ok['username']}")
    if nota_u:
        parti_nota.append(nota_u)
    nota_val = " | ".join(parti_nota)[:240]
    try:
        _supa_req(
            "POST",
            "",
            {
                "parola_it": parola_it_val,
                "proposta_lij": proposta_lij_val,
                "nota": nota_val,
                "stato": "in_attesa",
            },
            tabella="proposte_parole",
        )
        _invia_notifica_email_bg(
            f"[teIGa] Segnalazione correzione ({dir_tag})",
            f"Direzione: {dir_tag}\nOriginale: {orig}\nTraduzione app: {trad_app or '-'}\nCorrezione suggerita: {corr}\nDettagli: {nota_val or '-'}",
        )
        return {"ok": True}
    except Exception:
        raise HTTPException(status_code=503, detail="Servizio segnalazioni momentaneamente non disponibile.")


@app.get("/coniuga")
def api_coniuga(request: Request, zen: str = "", it: str = ""):
    _controlla_rate_limit(request, "coniuga_min", 40, 60)
    _controlla_rate_limit(request, "coniuga_ora", 300, 3600)
    res = coniuga_verbo(zen, it, TABELLE_VERBI, VERBI_CONIUGATI)
    if res is not None:
        return res
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=404, detail="Coniugazione non trovata")
    prompt = f"Coniuga il verbo genovese '{zen}' (italiano: '{it}') in Grafîa Ofiçiâ secondo le regole dell'Académia Ligùstica do Brénno (mi, ti ti, lê o/a, noî, voî, lô)."
    try:
        raw_txt, _ = _chiama_gemini(prompt, SYSTEM_INSTRUCTION_IT_TO_LIJ, schema=ConiugazioneGemini)
        dati = json.loads(raw_txt)
        tab = {
            "zen": zen.strip(),
            "indicativo": {"Presente": dati["presente"], "Imperfetto": dati["imperfetto"], "Futuro": dati["futuro"]},
            "congiuntivo": {"Presente": dati["cong_presente"], "Imperfetto": dati["cong_imperfetto"]},
            "condizionale": {"Presente": dati["condizionale"]},
            "imperativo": dati["imperativo"],
            "infinito": zen.strip(),
            "gerundio": dati["gerundio"],
            "participio": dati["participio"],
        }
        if zen.strip():
            TABELLE_VERBI[zen.strip().lower()] = tab
        from morfologia import _arricchisci_tabella
        return _arricchisci_tabella(tab)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Errore coniugazione: {e}")


@app.post("/valuta")
def salva_valutazione(request: Request, req: RichiestaValutazione):
    _controlla_rate_limit(request, "valuta_min", 30, 60)
    if req.voto < 1 or req.voto > 10:
        raise HTTPException(status_code=400, detail="Il voto deve essere tra 1 e 10.")
    record = {
        "tipo": "valutazione",
        "testo_it": f"[VOTO:{req.voto}][{req.direzione}] {req.originale.strip()[:230]}",
        "testo_lij": req.traduzione_app.strip()[:280],
        "approvato": False,
    }
    url, key = _supa_config()
    salvato = False
    if url and key:
        try:
            res = _supa_req("POST", "", record, extra_headers={"Prefer": "return=representation"})
            for r in res:
                _applica_record_in_memoria(r)
                salvato = True
        except Exception as e:
            print(f"[Avviso valutazione Supabase] {e}", flush=True)
    if not salvato and req.voto < SOGLIA_VOTO_BASSO:
        _registra_traduzione_bocciata(None, req.direzione, req.originale.strip(), req.traduzione_app.strip(), req.voto)
    return {"ok": True}


class RichiestaSegnalaGrafia(BaseModel):
    originale: str
    grafia_app: str = ""
    grafia_suggerita: str = ""


@app.post("/segnala_grafia")
def segnala_grafia_errata(request: Request, req: RichiestaSegnalaGrafia):
    _controlla_rate_limit(request, "segnala_grafia_min", 15, 60)
    orig = re.sub(r"\s+", " ", (req.originale or "")).strip()
    g_app = re.sub(r"\s+", " ", (req.grafia_app or "")).strip()
    g_sugg = re.sub(r"\s+", " ", (req.grafia_suggerita or "")).strip()
    if len(orig) < 1 or len(orig) > 230:
        raise HTTPException(status_code=400, detail="Testo originale non valido.")
    val_lij = g_sugg if g_sugg else g_app
    if not val_lij:
        val_lij = orig
    url, key = _supa_config()
    if url and key:
        try:
            _supa_req(
                "POST",
                "",
                {
                    "tipo": "correzione",
                    "testo_it": f"[grafia_lij] {orig[:230]}",
                    "testo_lij": val_lij[:280],
                    "approvato": False,
                },
            )
        except Exception as e:
            print(f"[Avviso segnala_grafia Supabase] {e}", flush=True)
    _invia_notifica_email_bg(
        "[teIGa] Segnalazione errore grafia",
        f"Originale: {orig}\nGrafia app: {g_app or '-'}\nSuggerita: {val_lij}",
    )
    return {"ok": True}


@app.post("/auth/login")
def auth_login(request: Request, req: RichiestaLogin):
    _controlla_rate_limit(request, "auth_min", 10, 60)
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
    return {
        "ok": True,
        "username": u["username"],
        "nome": u.get("nome", ""),
        "cognome": u.get("cognome", ""),
        "sesso": u.get("sesso", "xy"),
        "ruolo": u.get("ruolo", "lettore"),
        "primo_accesso": False if u["username"] == "god" else bool(u.get("primo_accesso", True)),
    }


@app.post("/auth/cambia_password")
def auth_cambia_password(request: Request, req: RichiestaCambiaPassword):
    _controlla_rate_limit(request, "auth_min", 10, 60)
    u_norm = req.username.strip().lower()
    if u_norm == "god":
        raise HTTPException(status_code=403, detail="La password di god si modifica solo su Render.")
    _verifica_utente(u_norm, req.vecchia_password, ruoli_permessi=("lettore", "admin"))
    nuova = req.nuova_password.strip()
    if len(nuova) < 6:
        raise HTTPException(status_code=400, detail="La nuova password deve avere almeno 6 caratteri.")
    if nuova == req.vecchia_password.strip():
        raise HTTPException(status_code=400, detail="La nuova password deve essere diversa dalla precedente.")
    _supa_req("PATCH", f"?username=eq.{urllib.parse.quote(u_norm)}", {"password": _hash_password(nuova), "primo_accesso": False}, tabella="utenti_tig")
    return {"ok": True}


@app.post("/admin/verifica_pin")
@app.post("/admin/verifica")
def admin_verifica_pin(request: Request, req: RichiestaAdminAuth):
    _controlla_rate_limit(request, "auth_min", 10, 60)
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    return {"ok": True}


@app.post("/correggi")
def salva_correzione(req: RichiestaCorrezione):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    url, key = _supa_config()
    if url and key:
        try:
            _supa_req("POST", "", {
                "tipo": "correzione", "testo_it": f"[{req.direzione}] {req.originale.strip()[:240]}",
                "testo_lij": req.correzione_utente.strip()[:280], "approvato": False,
            })
        except Exception as e:
            print(f"[Avviso correzione Supabase] {e}", flush=True)
    return {"ok": True}


def _solo_nome_admin(u: dict) -> str:
    if (u.get("username") or "").strip().lower() == "god":
        return os.environ.get("GOD_NOME", "Filippo").strip() or "Filippo"
    n = (u.get("nome") or "").strip()
    if n: return n.split()[0].capitalize()
    un = (u.get("username") or "").strip()
    return (un.split(".")[-1] if "." in un else un).capitalize() or "Admin"

@app.post("/admin/lista")
def admin_lista(req: RichiestaAdminAuth):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    rows = _supa_req("GET", "?select=*&order=id.desc")
    meta_map, voci_pulite, voti = {}, [], []
    for r in rows:
        if r.get("tipo") == "admin_meta":
            tit = str(r.get("testo_it") or "")
            if tit.startswith("META:"):
                try: meta_map[int(tit[5:].strip())] = json.loads(r.get("testo_lij") or "{}")
                except Exception: pass
        else:
            voci_pulite.append(r)
    for r in voci_pulite:
        mt = meta_map.get(r.get("id"), {})
        r["_meta_stato"] = mt.get("stato", "")
        r["_meta_commenti"] = mt.get("commenti", [])
        if r.get("tipo") == "valutazione":
            m = re.match(r"^\[VOTO:(\d+)\]", r.get("testo_it") or "")
            if m and 1 <= int(m.group(1)) <= 10: voti.append(int(m.group(1)))
    tot_v = len(voti)
    return {"voci": voci_pulite, "statistiche": {"totale_voti": tot_v, "media_voti": round(sum(voti)/tot_v, 2) if tot_v else 0.0, "sotto_6": sum(1 for v in voti if v < 6)}}

@app.post("/admin/voce/stato_commento")
def admin_voce_stato_commento(req: RichiestaAdminVoceMeta):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    az = (req.azione or "").strip().lower()
    if az not in ("ok", "standby", "no", "commenta"):
        raise HTTPException(status_code=400, detail="Azione non valida.")
    meta_key = f"META:{req.id}"
    if az == "no":
        _supa_req("DELETE", f"?id=eq.{req.id}")
        try: _supa_req("DELETE", f"?tipo=eq.admin_meta&testo_it=eq.{urllib.parse.quote(meta_key)}")
        except Exception: pass
        REGOLE_EXTRA[:] = [x for x in REGOLE_EXTRA if x["id"] != req.id]
        ESEMPI_WIKI[:] = [x for x in ESEMPI_WIKI if x.get("supa_id") != req.id]
        _rimuovi_bocciata_per_id(req.id)
        return {"ok": True, "eliminata": True}
    ex_rows = _supa_req("GET", f"?tipo=eq.admin_meta&testo_it=eq.{urllib.parse.quote(meta_key)}&limit=1")
    meta, meta_id = {}, (ex_rows[0].get("id") if ex_rows else None)
    if ex_rows:
        try: meta = json.loads(ex_rows[0].get("testo_lij") or "{}")
        except Exception: meta = {}
    if az in ("ok", "standby"):
        meta["stato"] = "ok_admin" if az == "ok" else "standby"
    elif az == "commenta":
        c_txt = re.sub(r"\s+", " ", (req.commento or "")).strip()
        if not c_txt: raise HTTPException(status_code=400, detail="Scrivi un commento.")
        comm = list(meta.get("commenti") or [])
        comm.append({"nome": _solo_nome_admin(u), "testo": c_txt[:240]})
        meta["commenti"] = comm[-25:]
    payload_meta = json.dumps(meta, ensure_ascii=False)
    if meta_id is not None: _supa_req("PATCH", f"?id=eq.{meta_id}", {"testo_lij": payload_meta})
    else: _supa_req("POST", "", {"tipo": "admin_meta", "testo_it": meta_key, "testo_lij": payload_meta, "approvato": False})
    return {"ok": True, "meta": meta}


@app.post("/admin/aggiungi")
def admin_aggiungi(req: RichiestaAdminAggiungi):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    if req.tipo not in ("regola", "lemma", "esempio"):
        raise HTTPException(status_code=400, detail="Tipo non valido")
    res = _supa_req("POST", "", {
        "tipo": req.tipo, "testo_it": req.testo_it.strip(), "testo_lij": req.testo_lij.strip(), "approvato": True,
    }, extra_headers={"Prefer": "return=representation"})
    for r in res:
        _applica_record_in_memoria(r)
    return {"ok": True, "inserito": res}


@app.post("/admin/approva_correzione")
def admin_approva(req: RichiestaAdminId):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    rows = _supa_req("GET", f"?id=eq.{req.id}")
    if not rows:
        raise HTTPException(status_code=404, detail="Voce non trovata")
    r = rows[0]
    raw_it = r.get("testo_it", "")
    orig = re.sub(r"^(?:\[VOTO:\d+\])?(?:\[[^\]]+\])?\s*", "", raw_it).strip()
    corr = req.testo_corretto.strip() or r.get("testo_lij", "").strip()
    if "[grafia_lij]" in raw_it:
        upd = _supa_req("PATCH", f"?id=eq.{req.id}", {"tipo": "grafia_fissa", "testo_it": orig, "testo_lij": corr, "approvato": True}, extra_headers={"Prefer": "return=representation"})
    else:
        it_t, lij_t = (corr, orig) if "[lij_to_it]" in raw_it else (orig, corr)
        upd = _supa_req("PATCH", f"?id=eq.{req.id}", {"tipo": "esempio", "testo_it": it_t, "testo_lij": lij_t, "approvato": True}, extra_headers={"Prefer": "return=representation"})
    _rimuovi_bocciata_per_id(req.id)
    for u in upd:
        _applica_record_in_memoria(u)
    return {"ok": True}


@app.post("/admin/elimina")
def admin_elimina(req: RichiestaAdminId):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    _supa_req("DELETE", f"?id=eq.{req.id}")
    REGOLE_EXTRA[:] = [x for x in REGOLE_EXTRA if x["id"] != req.id]
    ESEMPI_WIKI[:] = [x for x in ESEMPI_WIKI if x.get("supa_id") != req.id]
    _rimuovi_bocciata_per_id(req.id)
    return {"ok": True}


@app.post("/admin/proposte/lista")
def admin_proposte_lista(req: RichiestaAdminAuth):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    try:
        rows = _supa_req("GET", "?select=*&order=id.desc&limit=200", tabella="proposte_parole")
        return {"proposte": rows}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Errore lettura proposte: {e}")


@app.post("/admin/proposte/azione")
def admin_proposte_azione(req: RichiestaAdminPropostaAzione):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    az = (req.azione or "").strip().lower()
    if az not in ("approva", "scarta", "gestita", "ok", "standby", "no", "commenta"):
        raise HTTPException(status_code=400, detail="Azione non valida.")
    if az in ("no", "scarta"):
        _supa_req("DELETE", f"?id=eq.{req.id}", tabella="proposte_parole")
        return {"ok": True, "eliminata": True}
    if az in ("ok", "standby", "gestita"):
        nuovo_st = "ok_admin" if az == "ok" else ("standby" if az == "standby" else "gestita")
        _supa_req("PATCH", f"?id=eq.{req.id}", {"stato": nuovo_st}, tabella="proposte_parole")
        return {"ok": True}
    if az == "commenta":
        c_txt = re.sub(r"\s+", " ", (req.commento or "")).strip()
        if not c_txt: raise HTTPException(status_code=400, detail="Scrivi un commento.")
        rows = _supa_req("GET", f"?id=eq.{req.id}&select=nota", tabella="proposte_parole")
        if not rows: raise HTTPException(status_code=404, detail="Proposta non trovata.")
        old_n = (rows[0].get("nota") or "").strip()
        riga = f"[COMM] {_solo_nome_admin(u)}: {c_txt[:240]}"
        _supa_req("PATCH", f"?id=eq.{req.id}", {"nota": f"{old_n}\n{riga}" if old_n else riga}, tabella="proposte_parole")
        return {"ok": True}
    it_ok = re.sub(r"\s+", " ", (req.parola_it or "")).strip().lower()
    lij_ok = re.sub(r"\s+", " ", (req.proposta_lij or "")).strip()
    if len(it_ok) < 2 or len(lij_ok) < 1:
        raise HTTPException(status_code=400, detail="Per approvare servono sia la parola italiana sia la traduzione in Grafîa Ofiçiâ.")
    res = _supa_req(
        "POST",
        "",
        {"tipo": "lemma", "testo_it": it_ok, "testo_lij": lij_ok, "approvato": True},
        extra_headers={"Prefer": "return=representation"},
    )
    for r in res:
        _applica_record_in_memoria(r)
    _supa_req(
        "PATCH",
        f"?id=eq.{req.id}",
        {"stato": "approvata", "parola_it": it_ok, "proposta_lij": lij_ok},
        tabella="proposte_parole",
    )
    return {"ok": True}


def _salva_su_supabase_e_memoria(dati: dict):
    da_inserire, nuovi_v, nuovi_f = [], 0, 0
    for v in dati.get("vocaboli", []):
        it = re.sub(r"\s+", " ", v.get("it", "")).strip().lower()
        lij = re.sub(r"\s+", " ", v.get("lij", "")).strip()
        if it and lij and len(it) >= 2 and len(it.split()) <= 5:
            da_inserire.append({"tipo": "lemma", "testo_it": it, "testo_lij": lij, "approvato": True})
            nuovi_v += 1
    for fr in dati.get("frasi", []):
        it = re.sub(r"\s+", " ", fr.get("it", "")).strip()
        lij = re.sub(r"\s+", " ", fr.get("lij", "")).strip()
        if len(it) >= 4 and len(lij) >= 4:
            da_inserire.append({"tipo": "esempio", "testo_it": it[:280], "testo_lij": lij[:280], "approvato": True})
            nuovi_f += 1
    if da_inserire:
        res = _supa_req("POST", "", da_inserire, extra_headers={"Prefer": "return=representation"})
        for r in res:
            _applica_record_in_memoria(r)
    return nuovi_v, nuovi_f


@app.post("/admin/importa_file")
def admin_importa_file(req: RichiestaImportaFile):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    try:
        raw_bytes = base64.b64decode(req.contenuto_base64)
    except Exception:
        raise HTTPException(status_code=400, detail="File non valido")
    if len(raw_bytes) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File troppo grande (max 10 MB dal telefono)")
    ext = os.path.splitext(req.nome_file.lower())[1]
    mime_img = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
    tot_v, tot_f = 0, 0
    try:
        if ext in mime_img:
            prompt = "Leggi tutto il lessico e le eventuali frasi in questa immagine. Metti parole/locuzioni brevi (1-4 parole) in 'vocaboli' e frasi complete in 'frasi' in Grafîa Ofiçiâ."
            raw_txt, _ = _chiama_gemini([types.Part.from_bytes(data=raw_bytes, mime_type=mime_img[ext]), prompt], SYSTEM_INSTRUCTION_IT_TO_LIJ, schema=RisultatoEstrazione)
            nv, nf = _salva_su_supabase_e_memoria(json.loads(raw_txt))
            tot_v += nv; tot_f += nf
        else:
            testo_estratto = ""
            if ext == ".docx":
                from docx import Document
                doc = Document(io.BytesIO(raw_bytes))
                righe = [p.text.strip() for p in doc.paragraphs if p.text.strip()]
                for tab in doc.tables:
                    for riga in tab.rows:
                        c = [x.text.strip() for x in riga.cells if x.text.strip()]
                        if c:
                            righe.append(" | ".join(c))
                testo_estratto = "\n".join(righe)
            elif ext == ".pdf":
                from pypdf import PdfReader
                reader = PdfReader(io.BytesIO(raw_bytes))
                testo_estratto = "\n".join([p.extract_text() or "" for p in reader.pages[:25]]).strip()
                if len(testo_estratto) < 60:
                    prompt = "Leggi questo PDF e estrai vocaboli/locuzioni in 'vocaboli' e frasi bilingui (it <-> lij in Grafîa Ofiçiâ) in 'frasi'."
                    raw_txt, _ = _chiama_gemini([types.Part.from_bytes(data=raw_bytes, mime_type="application/pdf"), prompt], SYSTEM_INSTRUCTION_IT_TO_LIJ, schema=RisultatoEstrazione)
                    nv, nf = _salva_su_supabase_e_memoria(json.loads(raw_txt))
                    return {"ok": True, "vocaboli": nv, "frasi": nf}
            elif ext in (".txt", ".csv", ".md", ".json"):
                try:
                    testo_estratto = raw_bytes.decode("utf-8")
                except UnicodeDecodeError:
                    testo_estratto = raw_bytes.decode("cp1252", errors="replace")
            elif ext == ".doc":
                raise HTTPException(status_code=400, detail="Formato .doc troppo vecchio: salvalo prima in .docx o .pdf.")
            else:
                raise HTTPException(status_code=400, detail=f"Formato {ext} non supportato.")

            testo_estratto = re.sub(r"\s+", " ", testo_estratto).strip()
            if not testo_estratto:
                raise HTTPException(status_code=400, detail="Nessun testo leggibile trovato nel documento.")
            for i in range(0, min(len(testo_estratto), 13200), 2200):
                ch = testo_estratto[i:i + 2200]
                prompt = f"Estrai da questo testo: 1) coppie di frasi (it <-> lij in Grafîa Ofiçiâ) in 'frasi', 2) vocaboli/locuzioni (1-4 parole) in 'vocaboli'.\n\nTESTO:\n{ch}"
                raw_txt, _ = _chiama_gemini(prompt, SYSTEM_INSTRUCTION_IT_TO_LIJ, schema=RisultatoEstrazione)
                nv, nf = _salva_su_supabase_e_memoria(json.loads(raw_txt))
                tot_v += nv; tot_f += nf
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Errore elaborazione file: {e}")
    return {"ok": True, "vocaboli": tot_v, "frasi": tot_f}


@app.post("/admin/utenti/lista")
def admin_utenti_lista(req: RichiestaAdminAuth):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    rows = _supa_req("GET", "?select=*&order=id.desc", tabella="utenti_tig")
    for r in rows:
        r.pop("password", None)
    return {"utenti": rows}


@app.post("/admin/utenti/crea")
def admin_utenti_crea(req: RichiestaCreaUtente):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    nome, cognome = req.nome.strip().lower(), req.cognome.strip().lower()
    sesso, ruolo, pwd = req.sesso.strip().lower(), req.ruolo.strip().lower(), req.password_utente.strip()
    if not nome or not cognome or not pwd:
        raise HTTPException(status_code=400, detail="Compila nome, cognome e password.")
    if sesso == "f": sesso = "xx"
    elif sesso == "m": sesso = "xy"
    if sesso not in ("xx", "xy") or ruolo not in ("lettore", "admin"):
        raise HTTPException(status_code=400, detail="Sesso o ruolo non validi.")
    uname = f"{_slug_nome(cognome)}.{_slug_nome(nome)}"
    if len(uname) < 3 or uname in ("god", "."):
        raise HTTPException(status_code=400, detail="Nome o cognome non validi.")
    try:
        res = _supa_req("POST", "", {
            "nome": nome, "cognome": cognome, "username": uname,
            "password": _hash_password(pwd), "sesso": sesso, "ruolo": ruolo, "attivo": True, "primo_accesso": True,
        }, extra_headers={"Prefer": "return=representation"}, tabella="utenti_tig")
        utente_out = dict(res[0]) if res else {"username": uname}
        utente_out.pop("password", None)
        return {"ok": True, "utente": utente_out}
    except RuntimeError as e:
        if "409" in str(e) or "duplicate" in str(e).lower():
            raise HTTPException(status_code=409, detail=f"L'utente '{uname}' esiste già.")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/admin/utenti/stato")
def admin_utenti_stato(req: RichiestaStatoUtente):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    _supa_req("PATCH", f"?id=eq.{req.id}", {"attivo": req.attivo}, tabella="utenti_tig")
    return {"ok": True}


@app.post("/admin/utenti/elimina")
def admin_utenti_elimina(req: RichiestaAdminId):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    _supa_req("DELETE", f"?id=eq.{req.id}", tabella="utenti_tig")
    return {"ok": True}


@app.post("/lettori/prossima_frase")
def lettori_prossima_frase(req: RichiestaProssimaFrase):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
    uname = u["username"]
    rows = _supa_req("GET", f"?username=eq.{urllib.parse.quote(uname)}&select=id_frase,numerale", tabella="audio_raccolti")
    fatte_ids = {r["id_frase"] for r in rows if r.get("id_frase") is not None}
    max_num = max((r.get("numerale", 0) for r in rows), default=0)
    escluse = fatte_ids | set(req.escludi_ids) | FRASI_SEGNALATE_IDS
    prossima = next((f for f in FRASI_LETTURA if f["id"] not in escluse), None)
    return {"finito": prossima is None, "frase": prossima, "fatte": len(fatte_ids), "totale": len(FRASI_LETTURA), "prossimo_numerale": max_num + 1}


_ALFA_ANON = "0123456789abcdefghijklmnopqrstuvwz"

def _codice_anonimo_lettore(uname: str) -> str:
    salt = os.environ.get("ANON_READER_SALT", "teiga-anon-reader-salt-2026")
    val = int.from_bytes(hashlib.sha256(f"{salt}:{uname.strip().lower()}".encode("utf-8")).digest()[:8], "big")
    out = []
    for _ in range(6):
        out.append(_ALFA_ANON[val % len(_ALFA_ANON)]); val //= len(_ALFA_ANON)
    return "".join(out)

def _salva_associazione_dedicata(cod_pref: str, nome: str, cognome: str, nome_file: str):
    rec = {
        "codice": cod_pref,
        "nome": nome.strip()[:80],
        "cognome": cognome.strip()[:80],
        "cessione_diritti": True,
        "ultimo_file": nome_file,
        "aggiornato_il": datetime.datetime.utcnow().isoformat() + "Z",
    }
    try:
        fp = os.path.join(os.path.dirname(__file__), "associazioni_nomi_codici.json")
        db = {}
        if os.path.exists(fp):
            with open(fp, "r", encoding="utf-8") as f:
                db = json.load(f)
        db[cod_pref] = rec
        with open(fp, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
    except Exception:
        pass
    try:
        _supa_storage("POST", f"object/audio_tig/_attribuzioni/{cod_pref}.json", body_bytes=json.dumps(rec, ensure_ascii=False, indent=2).encode("utf-8"), content_type="application/json")
    except Exception:
        pass

@app.post("/lettori/invia_audio")
def lettori_invia_audio(req: RichiestaInviaAudio):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
    uname, sesso = u["username"], u.get("sesso", "xy")
    try:
        audio_bytes = base64.b64decode(req.audio_base64)
    except Exception:
        raise HTTPException(status_code=400, detail="Audio non valido")
    if len(audio_bytes) < 500 or len(audio_bytes) > 6 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Audio vuoto o troppo grande")
    rows = _supa_req("GET", f"?username=eq.{urllib.parse.quote(uname)}&select=numerale&order=numerale.desc&limit=1", tabella="audio_raccolti")
    next_num = (rows[0]["numerale"] + 1) if rows else 1
    ext = "webm" if "webm" in req.estensione.lower() else "m4a"
    ctype = "audio/webm" if ext == "webm" else "audio/mp4"
    cod6 = _codice_anonimo_lettore(uname)
    g_tag = "x" if sesso == "xx" else "y"
    nome_file = f"{cod6}-{g_tag}-{next_num:04d}.{ext}"
    _supa_storage("POST", f"object/audio_tig/{urllib.parse.quote(nome_file)}", body_bytes=audio_bytes, content_type=ctype)
    _supa_req("POST", "", {"username": uname, "sesso": sesso, "numerale": next_num, "nome_file": nome_file, "id_frase": req.id_frase, "testo_lij": req.testo_lij.strip()[:280], "stato": "valido"}, tabella="audio_raccolti")
    if getattr(req, "attribuzione", False) and (req.nome_attrib or "").strip() and (req.cognome_attrib or "").strip():
        _salva_associazione_dedicata(f"{cod6}-{g_tag}", req.nome_attrib, req.cognome_attrib, nome_file)
    return {"ok": True, "nome_file": nome_file, "numerale": next_num}


@app.post("/lettori/segnala_frase")
def lettori_segnala_frase(req: RichiestaSegnalaFrase):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("lettore", "admin", "god"))
    FRASI_SEGNALATE_IDS.add(req.id_frase)
    _supa_req("POST", "", {"tipo": "frase_segnalata", "testo_it": f"[ID:{req.id_frase}][{u['username']}]", "testo_lij": req.testo_lij.strip()[:280], "approvato": False})
    return {"ok": True}


@app.post("/admin/audio/lista")
def admin_audio_lista(req: RichiestaListaAudio):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    q = f"?select=*&sesso=eq.{req.sesso}&order=id.desc&limit=200" if req.sesso in ("xx", "xy") else "?select=*&order=id.desc&limit=200"
    rows = _supa_req("GET", q, tabella="audio_raccolti")
    tot_all = _supa_req("GET", "?select=sesso", tabella="audio_raccolti")
    return {"audio": rows, "totale": len(tot_all), "xx": sum(1 for r in tot_all if r.get("sesso") == "xx"), "xy": sum(1 for r in tot_all if r.get("sesso") == "xy")}


@app.post("/admin/audio/url")
def admin_audio_url(req: RichiestaAudioFile):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    url, _ = _supa_config()
    ris = _supa_storage("POST", f"object/sign/audio_tig/{urllib.parse.quote(req.nome_file)}", body_bytes=json.dumps({"expiresIn": 3600}).encode("utf-8"))
    signed = ris.get("signedURL") or ""
    if not signed:
        raise HTTPException(status_code=500, detail="Impossibile generare link audio")
    return {"url": f"{url}/storage/v1{signed}"}


@app.post("/admin/audio/elimina")
def admin_audio_elimina(req: RichiestaAudioFile):
    _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    try:
        _supa_storage("DELETE", f"object/audio_tig/{urllib.parse.quote(req.nome_file)}")
    except Exception:
        pass
    _supa_req("DELETE", f"?id=eq.{req.id}", tabella="audio_raccolti")
    return {"ok": True}



_AUDIO_ARCHIVIO_CACHE = {"ts": 0.0, "items": []}
_CARTELLE_AUDIO_PUB = (
    ("archivio_papagallo", "O Papagàllo (lettura poetica)"),
    ("archivio_belin", "Modi di dire & Belìn"),
    ("archivio_wiki", "Wikipedia Zenéize"),
)


_CART_TMP = {}


class RichiestaCartolinaTmp(BaseModel):
    png_base64: str


@app.post("/api/scopri/cartolina_tmp")
def api_scopri_cartolina_tmp(request: Request, req: RichiestaCartolinaTmp):
    _controlla_rate_limit(request, "scopri_min", 40, 60)
    b64 = (req.png_base64 or "").strip()
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        raise HTTPException(status_code=400, detail="Immagine non valida")
    if len(raw) > 2_500_000 or not raw.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=400, detail="Formato PNG non valido")
    ora = time.time()
    scad = [k for k, v in _CART_TMP.items() if v["ts"] < ora - 300]
    for k in scad:
        del _CART_TMP[k]
    if len(_CART_TMP) > 35:
        piu_vecchi = sorted(_CART_TMP.keys(), key=lambda k: _CART_TMP[k]["ts"])[:10]
        for k in piu_vecchi:
            del _CART_TMP[k]
    tok = secrets.token_urlsafe(12)
    _CART_TMP[tok] = {"ts": ora, "data": raw}
    return {"url": f"/api/scopri/cartolina_png/{tok}.png"}


@app.get("/api/scopri/cartolina_png/{tok}.png")
def api_scopri_cartolina_png(tok: str):
    item = _CART_TMP.get(tok)
    if not item or item["ts"] < time.time() - 300:
        raise HTTPException(status_code=404, detail="Immagine scaduta, rigenerala.")
    return Response(
        content=item["data"],
        media_type="image/png",
        headers={
            "Content-Disposition": 'attachment; filename="cartolina_tigpiu.png"',
            "Cache-Control": "no-store",
        },
    )


_FRASI_SCOPRI_CACHE = None


def _get_frasi_scopri_pool():
    global _FRASI_SCOPRI_CACHE
    if _FRASI_SCOPRI_CACHE is not None:
        return _FRASI_SCOPRI_CACHE
    pool = []
    visti = set()

    def _aggiungi(lij, it, titolo, es="", fr="", en=""):
        lij_s = (lij or "").strip()
        it_s = (it or "").strip()
        if not lij_s or not it_s:
            return
        k = normalizza_zen(lij_s)
        if not k or k in visti:
            return
        visti.add(k)
        pool.append({
            "lij": lij_s,
            "it": it_s,
            "es": str(es or "").strip(),
            "fr": str(fr or "").strip(),
            "en": str(en or "").strip(),
            "titolo": (titolo or "").strip(),
        })

    for m in (METAFORE if "METAFORE" in globals() and METAFORE else []):
        _aggiungi(m.get("lij"), m.get("it"), m.get("titolo") or "Modi e frasi", m.get("es", ""), m.get("fr", ""), m.get("en", ""))

    for pr in (PROVERBI_FRISONI if "PROVERBI_FRISONI" in globals() and PROVERBI_FRISONI else []):
        if isinstance(pr, dict):
            _aggiungi(pr.get("lij") or pr.get("zen"), pr.get("it"), pr.get("titolo") or "Proverbi", pr.get("es", ""), pr.get("fr", ""), pr.get("en", ""))

    for fr_row in (FRASI_LETTURA if "FRASI_LETTURA" in globals() and FRASI_LETTURA else []):
        lij_s = (fr_row.get("lij") or "").strip()
        it_s = (fr_row.get("it") or "").strip()
        if 14 <= len(lij_s) <= 135 and 14 <= len(it_s) <= 155 and not lij_s.startswith("("):
            _aggiungi(lij_s, it_s, fr_row.get("fonte") or "Letture", fr_row.get("es", ""), fr_row.get("fr", ""), fr_row.get("en", ""))

    extra_agg = 0
    for e in (MIEI_ESEMPI if "MIEI_ESEMPI" in globals() and MIEI_ESEMPI else []):
        lij_s = (e.get("lij") or "").strip()
        it_s = (e.get("it") or "").strip()
        if 16 <= len(lij_s) <= 130 and 16 <= len(it_s) <= 150:
            if "===" in lij_s or "PAGINA" in lij_s or lij_s.startswith("(") or lij_s.isupper():
                continue
            prima = len(visti)
            _aggiungi(lij_s, it_s, e.get("titolo") or "Frasi ed esempi")
            if len(visti) > prima:
                extra_agg += 1
                if extra_agg >= 8000:
                    break

    _FRASI_SCOPRI_CACHE = pool
    return pool


@app.get("/favicon.ico")
def favicon_empty():
    return Response(status_code=204)


_PRONUNCIA_UMANA_CACHE = {"ts": 0.0, "map": {}}
_PRONUNCIA_WAV_CACHE = {}


def _norm_chiave_pronuncia(testo: str) -> str:
    t = re.sub(r"\([^)]*\)", "", str(testo or "")).strip().lower()
    t = re.sub(r'[,.;:!?\u201c\u201d"()\[\]]+', " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _cerca_audio_umano_pronuncia(q: str) -> str:
    chiave = _norm_chiave_pronuncia(q)
    if not chiave:
        return ""
    ora = time.time()
    if ora - _PRONUNCIA_UMANA_CACHE["ts"] > 120 or not _PRONUNCIA_UMANA_CACHE["map"]:
        mappa = {}
        try:
            rows = _supa_req("GET", "?stato=eq.valido&select=nome_file,testo_lij&limit=1000", tabella="audio_raccolti")
            if isinstance(rows, list):
                for r in rows:
                    nf = (r.get("nome_file") or "").strip()
                    tl = _norm_chiave_pronuncia(r.get("testo_lij") or "")
                    if nf and tl and tl not in mappa:
                        mappa[tl] = nf
        except Exception:
            pass
        _PRONUNCIA_UMANA_CACHE["ts"] = ora
        _PRONUNCIA_UMANA_CACHE["map"] = mappa
    nome_file = _PRONUNCIA_UMANA_CACHE["map"].get(chiave, "")
    if not nome_file:
        return ""
    try:
        url, _ = _supa_config()
        ris = _supa_storage("POST", f"object/sign/audio_tig/{urllib.parse.quote(nome_file)}", body_bytes=json.dumps({"expiresIn": 3600}).encode("utf-8"))
        signed = ris.get("signedURL") or ""
        if signed:
            return f"{url}/storage/v1{signed}"
    except Exception:
        pass
    return ""


def _ipa_a_espeak(ipa: str) -> str:
    p = (ipa or "").strip("/").strip()
    if not p:
        return ""
    out = []
    i, n = 0, len(p)
    while i < n:
        rem = p[i:]
        if rem.startswith("t\u0283"):
            out.append("tS"); i += 2; continue
        if rem.startswith("d\u0292"):
            out.append("dZ"); i += 2; continue
        ch = p[i]
        if ch == "\u02c8": out.append("'")
        elif ch == "\u02d0": out.append(":")
        elif ch == "\u0283": out.append("S")
        elif ch == "\u0292": out.append("Z")
        elif ch == "\u0272": out.append("n^")
        elif ch == "\u028e": out.append("l^")
        elif ch == "\u014b": out.append("N")
        elif ch == "\u025b": out.append("E")
        elif ch == "\u0254": out.append("O")
        elif ch == "y": out.append("(fr)y(it)")
        elif ch == "\u00f8": out.append("(fr)W(it)")
        elif ch in "aeioujwbdgfklmnprstvz": out.append(ch)
        i += 1
    return "".join(out)


def _testo_zen_a_espeak(testo: str) -> str:
    from morfologia import _parola_a_ipa
    pul = re.sub(r"\([^)]*\)", " ", str(testo or "")).replace("|", ", ")
    pezzi = re.split(r"([,;:.!?]+)", pul)
    out_parti = []
    for pz in pezzi:
        if not pz or not pz.strip():
            continue
        if re.fullmatch(r"[,;:.!?]+", pz.strip()):
            out_parti.append(pz.strip())
            continue
        toks = re.findall(r"[A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff\u00c6\u00e6\u0152\u0153\u0158\u0159]+(?:['\u2019\-][A-Za-z\u00c0-\u00d6\u00d8-\u00f6\u00f8-\u00ff\u00c6\u00e6\u0152\u0153\u0158\u0159]+)*", pz)
        ph_words = []
        for tk in toks:
            ipa = _parola_a_ipa(tk)
            esp = _ipa_a_espeak(ipa)
            if esp:
                ph_words.append(f"[[{esp}]]")
        if ph_words:
            out_parti.append(" ".join(ph_words))
    return " ".join(out_parti).strip()


@app.get("/api/pronuncia")
def api_pronuncia(request: Request, q: str = ""):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    import shutil
    q_clean = re.sub(r"\([^)]*\)", "", str(q or "")).split("|")[0].strip()
    if not q_clean:
        return {"attiva": False, "url": "", "messaggio": "Nessun testo da pronunciare."}
    url_umana = _cerca_audio_umano_pronuncia(q_clean)
    if url_umana:
        return {"attiva": True, "url": url_umana, "tipo": "umana"}
    if not shutil.which("espeak-ng"):
        return {"attiva": False, "url": "", "messaggio": "Pronuncia sintetica non ancora disponibile sul server."}
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "https").split(",")[0].strip()
    host = (request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc).split(",")[0].strip()
    audio_url = f"{proto}://{host}/api/pronuncia_audio?q={urllib.parse.quote(q_clean[:180])}"
    return {"attiva": True, "url": audio_url, "tipo": "ipa"}


@app.get("/api/pronuncia_audio")
def api_pronuncia_audio(request: Request, q: str = ""):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    import shutil, subprocess
    q_clean = (q or "").strip()[:180]
    if not q_clean or not shutil.which("espeak-ng"):
        raise HTTPException(status_code=404, detail="Pronuncia non disponibile")
    if q_clean in _PRONUNCIA_WAV_CACHE:
        return Response(content=_PRONUNCIA_WAV_CACHE[q_clean], media_type="audio/wav", headers={"Cache-Control": "public, max-age=3600"})
    phon_txt = _testo_zen_a_espeak(q_clean)
    if not phon_txt:
        raise HTTPException(status_code=404, detail="Testo non pronunciabile")
    proc = subprocess.run(
        ["espeak-ng", "-v", "it", "-s", "130", "-p", "48", "--stdout", phon_txt],
        capture_output=True,
        timeout=10,
    )
    if proc.returncode != 0 or not proc.stdout:
        raise HTTPException(status_code=500, detail="Errore sintesi vocale")
    wav_bytes = proc.stdout
    if len(_PRONUNCIA_WAV_CACHE) >= 120:
        _PRONUNCIA_WAV_CACHE.clear()
    _PRONUNCIA_WAV_CACHE[q_clean] = wav_bytes
    return Response(content=wav_bytes, media_type="audio/wav", headers={"Cache-Control": "public, max-age=3600"})




class RichiestaRenderCard(BaseModel):
    lij: str
    it: str
    tema: dict = {}
    font_nome: str = "Moderno"
    layout: str = "box_round"
    deco: str = "none"
    scale: float = 1.0
    lang: str = "it"


def _hex_rgba(val, fallback=(15, 41, 66, 255)):
    s = str(val or "").strip().lstrip("#")
    try:
        if len(s) == 6:
            return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16), 255)
        if len(s) == 8:
            # Flutter AARRGGBB -> RGBA
            return (int(s[2:4], 16), int(s[4:6], 16), int(s[6:8], 16), int(s[0:2], 16))
    except Exception:
        pass
    return fallback


def _carica_font_card(font_nome: str, size: int, italic: bool = False):
    from PIL import ImageFont
    fdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
    fam = (font_nome or "Moderno").lower()
    if "mano" in fam:
        cands = [os.path.join(fdir, "Caveat-Bold.ttf"), os.path.join(fdir, "roboto-bold.ttf")]
    elif "poetico" in fam or "corsivo" in fam or "script" in fam:
        cands = [os.path.join(fdir, "DancingScript-Bold.ttf"), os.path.join(fdir, "roboto-bolditalic.ttf")]
    elif "elegante" in fam:
        cands = [os.path.join(fdir, "PlayfairDisplay-Bold.ttf"), os.path.join(fdir, "roboto-bold.ttf")]
    elif "manifesto" in fam:
        cands = [os.path.join(fdir, "roboto-black.ttf"), os.path.join(fdir, "roboto-bold.ttf")]
    elif "classico" in fam or "calligraf" in fam:
        cands = (
            [
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif-BoldItalic.ttf",
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
                r"C:\Windows\Fonts\georgiai.ttf",
                os.path.join(fdir, "roboto-bolditalic.ttf"),
                os.path.join(fdir, "roboto-italic.ttf"),
            ]
            if italic else
            [
                "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
                r"C:\Windows\Fonts\georgiab.ttf",
                os.path.join(fdir, "roboto-bold.ttf"),
            ]
        )
    elif "editorial" in fam:
        cands = [
            "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
            r"C:\Windows\Fonts\courbd.ttf",
            os.path.join(fdir, "roboto-bold.ttf"),
        ]
    else:
        cands = [
            os.path.join(fdir, "roboto-bold.ttf"),
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
        ]
    cands += [
        os.path.join(fdir, "roboto-bold.ttf"),
        os.path.join(fdir, "roboto-regular.ttf"),
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for p in cands:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _cap_first(s: str) -> str:
    s = (s or "").strip()
    if not s:
        return ""
    return re.sub(r'^([«"\'\(\s]*)([a-zàèéìòóùîâêôûæ])', lambda m: m.group(1) + m.group(2).upper(), s)


def _wrap_pil(draw, text: str, font, max_w: int):
    words = (text or "").split()
    lines, cur = [], ""
    for w in words:
        test = (cur + " " + w).strip()
        bbox = draw.textbbox((0, 0), test, font=font)
        if (bbox[2] - bbox[0]) > max_w and cur:
            lines.append(cur)
            cur = w
        else:
            cur = test
    if cur:
        lines.append(cur)
    return lines


def _genera_png_card_pillow(req: RichiestaRenderCard) -> bytes:
    import math
    from PIL import Image, ImageDraw
    W, H = 1080, 1080
    t = req.tema or {}
    bg1 = _hex_rgba(t.get("bg1"), (15, 41, 66, 255))
    bg2 = _hex_rgba(t.get("bg2"), (27, 73, 101, 255))
    top_c = _hex_rgba(t.get("top"), (10, 29, 48, 255))
    band_c = _hex_rgba(t.get("band"), (186, 10, 48, 255))
    card_c = _hex_rgba(t.get("card"), (255, 255, 255, 245))
    border_c = _hex_rgba(t.get("border"), (186, 10, 48, 255))
    lij_c = _hex_rgba(t.get("lij"), (186, 10, 48, 255))
    it_c = _hex_rgba(t.get("it"), (30, 41, 59, 255))
    head_c = _hex_rgba(t.get("head"), (255, 255, 255, 255))
    sub_c = _hex_rgba(t.get("sub"), (203, 213, 225, 255))
    foot_c = _hex_rgba(t.get("foot"), (226, 232, 240, 255))
    mode = str(t.get("mode") or "std")

    img = Image.new("RGBA", (W, H), bg1)
    draw = ImageDraw.Draw(img, "RGBA")

    if mode == "split_v":
        draw.rectangle([0, 0, 540, H], fill=bg1)
        draw.rectangle([540, 0, W, H], fill=bg2)
    elif mode == "split_h":
        draw.rectangle([0, 0, W, 540], fill=bg1)
        draw.rectangle([0, 540, W, H], fill=bg2)
    elif mode == "stripes_v":
        for i in range(8):
            draw.rectangle([i * 135, 0, (i + 1) * 135, H], fill=bg1 if i % 2 == 0 else bg2)
    elif mode == "stripes_h":
        for i in range(8):
            draw.rectangle([0, i * 135, W, (i + 1) * 135], fill=bg1 if i % 2 == 0 else bg2)
    elif mode == "tricolor":
        draw.rectangle([0, 0, 360, H], fill=bg1)
        draw.rectangle([360, 0, 720, H], fill=bg2)
        draw.rectangle([720, 0, W, H], fill=top_c)
    elif mode == "5terre":
        # Orizzontali verde (sopra), celeste (sotto), vinaccia ai lati
        lw = int(W * 0.14)
        draw.rectangle([0, 0, W, H // 2], fill=bg1)
        draw.rectangle([0, H // 2, W, H], fill=bg2)
        draw.rectangle([0, 0, lw, H], fill=top_c)
        draw.rectangle([W - lw, 0, W, H], fill=top_c)
    elif mode == "carciofo":
        # Spicchi radiali alternati (viola e verde come un carciofo)
        cx, cy = W / 2.0, H / 2.0
        n_spicchi = 16
        r_ext = W * 0.9
        for i in range(n_spicchi):
            a0 = (2 * math.pi * i) / n_spicchi
            a1 = (2 * math.pi * (i + 1)) / n_spicchi
            p1 = (cx + r_ext * math.cos(a0), cy + r_ext * math.sin(a0))
            p2 = (cx + r_ext * math.cos(a1), cy + r_ext * math.sin(a1))
            draw.polygon([(cx, cy), p1, p2], fill=bg1 if i % 2 == 0 else bg2, outline=band_c)
    elif mode == "diamonds":
        # Losanghe / rombi araldici
        draw.rectangle([0, 0, W, H], fill=bg1)
        step = 135
        for ry in range(-1, H // step + 2):
            for rx in range(-1, W // step + 2):
                cx = rx * step + (step // 2 if ry % 2 else 0)
                cy = ry * step
                pts = [(cx, cy - step // 2), (cx + step // 2, cy), (cx, cy + step // 2), (cx - step // 2, cy)]
                draw.polygon(pts, fill=bg2, outline=band_c)
    elif mode == "onde_bg":
        draw.rectangle([0, 0, W, H], fill=bg1)
        fasce_onde = [(0.20, bg2), (0.38, band_c), (0.56, bg1), (0.76, bg2)]
        for idx_o, (yf, col_o) in enumerate(fasce_onde):
            pts = []
            for x in range(0, W + 24, 24):
                yy = int(H * yf + math.sin(x * 0.011 + idx_o * 1.4) * 34)
                pts.append((x, yy))
            pts.extend([(W, H), (0, H)])
            draw.polygon(pts, fill=col_o)
    elif mode == "diag_split":
        draw.polygon([(0, 0), (W, 0), (0, H)], fill=bg1)
        draw.polygon([(W, 0), (W, H), (0, H)], fill=bg2)
        draw.line([(0, H), (W, 0)], fill=band_c, width=14)
    elif mode == "stripes_d":
        draw.rectangle([0, 0, W, H], fill=bg1)
        sw = 135
        for k in range(-H, W + H, sw * 2):
            draw.polygon([(k, 0), (k + sw, 0), (k + sw - H, H), (k - H, H)], fill=bg2)
    elif mode == "quadri":
        draw.rectangle([0, 0, 540, 540], fill=bg1)
        draw.rectangle([540, 0, W, 540], fill=bg2)
        draw.rectangle([0, 540, 540, H], fill=bg2)
        draw.rectangle([540, 540, W, H], fill=bg1)
    elif mode == "blucerchiato":
        BLU = (0, 82, 165, 255)
        BIA = (255, 255, 255, 255)
        ROS = (206, 17, 38, 255)
        NER = (17, 17, 17, 255)
        fasce = [BLU, BLU, BLU, BIA, BIA, ROS, NER, BIA, BIA, BLU, BLU, BLU]
        fh = H / len(fasce)
        for i, col in enumerate(fasce):
            draw.rectangle([0, int(i * fh), W, int((i + 1) * fh) + 1], fill=col)
    elif mode == "savona":
        ROS = (200, 16, 46, 255)
        BIA = (255, 255, 255, 255)
        bande = [ROS, ROS, ROS, BIA, BIA, ROS, ROS, ROS]
        bw = W / len(bande)
        for i, col in enumerate(bande):
            draw.rectangle([int(i * bw), 0, int((i + 1) * bw) + 1, H], fill=col)
    else:
        for y in range(0, H, 4):
            f = y / H
            c = tuple(int(bg1[k] * (1 - f) + bg2[k] * f) for k in range(4))
            draw.rectangle([0, y, W, y + 4], fill=c)

    # Decorazione
    if req.deco == "mare":
        for y_base in range(int(H * 0.77), int(H * 0.96), int(H * 0.042)):
            pts = [(x, int(y_base + math.sin(x * 0.015 + y_base) * 12)) for x in range(0, W + 24, 24)]
            draw.line(pts, fill=(255, 255, 255, 50), width=5)
    elif req.deco == "foglie":
        for i in range(7):
            cx_f = int(W * (0.11 + i * 0.13))
            cy_f = int(H * (0.92 - (i % 2) * 0.02))
            draw.ellipse([cx_f - 36, cy_f - 16, cx_f + 36, cy_f + 16], fill=(255, 255, 255, 42))
    elif req.deco == "cornice":
        draw.rectangle([26, 26, W - 26, H - 26], outline=(band_c[0], band_c[1], band_c[2], 150), width=5)
    elif req.deco == "stelle":
        for px, py in [(120, 220), (960, 240), (140, 860), (940, 890), (540, 185), (240, 980), (840, 980)]:
            draw.ellipse([px - 8, py - 8, px + 8, py + 8], fill=(255, 255, 255, 65))
    elif req.deco == "virgolette":
        f_q = _carica_font_card("Classico", 180)
        draw.text((76, 175), "«", font=f_q, fill=(band_c[0], band_c[1], band_c[2], 55))
        draw.text((W - 190, 710), "»", font=f_q, fill=(band_c[0], band_c[1], band_c[2], 55))

    fam_low = (req.font_nome or "").lower()
    is_callig = ("mano" in fam_low or "poetico" in fam_low or "corsivo" in fam_low or "script" in fam_low)
    callig_head = 1.18 if is_callig else 1.0
    callig_lij = 1.35 if is_callig else 1.0
    callig_it = 1.46 if is_callig else 1.0

    # Header
    f_head = _carica_font_card(req.font_nome, int(46 * callig_head))
    f_sub = _carica_font_card(req.font_nome, int(22 * callig_head))
    if req.layout == "pill_top":
        draw.rounded_rectangle([240, 38, 840, 130], radius=46, fill=top_c, outline=band_c, width=4)
        bb = draw.textbbox((0, 0), "teIGa  ·  ZENÉIZE", font=f_head)
        draw.text(((W - (bb[2] - bb[0])) // 2, 38 + (92 - (bb[3] - bb[1])) // 2 - 4), "teIGa  ·  ZENÉIZE", font=f_head, fill=head_c)
    else:
        draw.rectangle([0, 0, W, 146], fill=top_c)
        draw.rectangle([0, 146, W, 158], fill=band_c)
        bb = draw.textbbox((0, 0), "teIGa  ·  ZENÉIZE", font=f_head)
        draw.text(((W - (bb[2] - bb[0])) // 2, 26), "teIGa  ·  ZENÉIZE", font=f_head, fill=head_c)
        bb2 = draw.textbbox((0, 0), "CARD IN GRAFÎA OFIÇIÂ", font=f_sub)
        draw.text(((W - (bb2[2] - bb2[0])) // 2, 96), "CARD IN GRAFÎA OFIÇIÂ", font=f_sub, fill=sub_c)

    # Card centrale
    rad = 10 if req.layout == "box_double" else 32
    bw = 3 if req.layout == "minimal_open" else 6
    draw.rounded_rectangle([66, 198, W - 66, 964], radius=rad, fill=card_c, outline=border_c, width=bw)
    if req.layout == "box_double":
        draw.rectangle([86, 218, W - 86, 944], outline=band_c, width=3)

    lij_ok = _cap_first(req.lij)
    it_ok = _cap_first(req.it)
    sc = max(0.75, min(1.65, float(req.scale or 1.0)))
    fs_lij = int((48 if len(lij_ok) > 95 else (58 if len(lij_ok) > 48 else 66)) * sc * callig_lij)
    fs_it = int((44 if len(it_ok) > 110 else 52) * sc * callig_it)

    while True:
        f_lij = _carica_font_card(req.font_nome, fs_lij, italic=("calligraf" in fam_low))
        f_it = _carica_font_card(req.font_nome, fs_it, italic=("classic" in fam_low))
        lij_lines = _wrap_pil(draw, f"«{lij_ok}»", f_lij, 820)
        it_lines = _wrap_pil(draw, it_ok, f_it, 820)
        lh_lij = int(fs_lij * 1.24)
        lh_it = int(fs_it * 1.28)
        tot_h = len(lij_lines) * lh_lij + 56 + len(it_lines) * lh_it
        if tot_h <= 690 or fs_lij <= 26:
            break
        fs_lij = max(26, int(fs_lij * 0.90))
        fs_it = max(22, int(fs_it * 0.90))
    y = 198 + max(36, (766 - tot_h) // 2)

    for ln in lij_lines:
        bb = draw.textbbox((0, 0), ln, font=f_lij)
        draw.text(((W - (bb[2] - bb[0])) // 2, y), ln, font=f_lij, fill=lij_c)
        y += lh_lij
    draw.rectangle([420, y + 14, 660, y + 18], fill=(band_c[0], band_c[1], band_c[2], 160))
    y += 42
    for ln in it_lines:
        bb = draw.textbbox((0, 0), ln, font=f_it)
        draw.text(((W - (bb[2] - bb[0])) // 2, y), ln, font=f_it, fill=it_c)
        y += lh_it

    # Footer + QR segnaposto
    _ln_rc = (getattr(req, "lang", "it") or "it").strip().lower()
    foot_txt = {"es": "teIGa - descarga la app", "fr": "teIGa - téléchargez l'app", "en": "teIGa - download the app"}.get(_ln_rc, "teIGa - scarica l'app")
    f_sz = 44
    while f_sz > 24:
        f_f1 = _carica_font_card(req.font_nome, f_sz)
        bb_f = draw.textbbox((0, 0), foot_txt, font=f_f1)
        if (bb_f[2] - bb_f[0]) <= (W - 270):
            break
        f_sz -= 2
    tw_f, th_f = bb_f[2] - bb_f[0], bb_f[3] - bb_f[1]
    lum1 = (0.299 * bg1[0] + 0.587 * bg1[1] + 0.114 * bg1[2]) / 255.0
    lum2 = (0.299 * bg2[0] + 0.587 * bg2[1] + 0.114 * bg2[2]) / 255.0
    needs_pill = lum1 > 0.42 or lum2 > 0.42 or mode != "grad"
    if needs_pill:
        px0, py0 = 60, 980
        px1, py1 = px0 + tw_f + 44, py0 + max(58, th_f + 26)
        draw.rounded_rectangle([px0, py0, px1, py1], radius=32, fill=(top_c[0], top_c[1], top_c[2], 235), outline=band_c, width=3)
        draw.text((px0 + 22, py0 + (py1 - py0 - th_f) // 2 - 4), foot_txt, font=f_f1, fill=head_c)
    else:
        draw.text((68, 992), foot_txt, font=f_f1, fill=foot_c)

    qx, qy, qs = W - 156, 974, 8
    draw.rounded_rectangle([qx - 6, qy - 6, qx + 11 * qs + 6, qy + 11 * qs + 6], radius=8, fill=(255, 255, 255, 255))
    qr_mat = ["11111011111","10001010001","10101010101","10001010001","11111011111","00000101000","10110110110","11111010101","10001001010","10101011001","11111010111"]
    for ry, row in enumerate(qr_mat):
        for cx, ch in enumerate(row):
            if ch == "1":
                draw.rectangle([qx + cx * qs, qy + ry * qs, qx + (cx + 1) * qs - 1, qy + (ry + 1) * qs - 1], fill=(17, 17, 17, 255))

    out = io.BytesIO()
    img.convert("RGB").save(out, format="PNG", compress_level=1)
    return out.getvalue()


@app.post("/api/scopri/render_card")
def api_scopri_render_card(request: Request, req: RichiestaRenderCard, mode: str = "json"):
    _controlla_rate_limit(request, "scopri_min", 40, 60)
    try:
        raw = _genera_png_card_pillow(req)
    except Exception as ex:
        raise HTTPException(status_code=500, detail=f"RENDER_ERR: {type(ex).__name__}: {ex}")
    if mode == "url":
        ora = time.time()
        scad = [k for k, v in _CART_TMP.items() if v["ts"] < ora - 300]
        for k in scad:
            del _CART_TMP[k]
        tok = secrets.token_urlsafe(12)
        _CART_TMP[tok] = {"ts": ora, "data": raw}
        return {"url": f"/api/scopri/cartolina_png/{tok}.png"}
    return Response(content=raw, media_type="image/png", headers={"Cache-Control": "no-store"})



class RichiestaTxtTmp(BaseModel):
    testo: str

@app.post("/api/scopri/txt_tmp")
def api_scopri_txt_tmp(request: Request, req: RichiestaTxtTmp):
    _controlla_rate_limit(request, "scopri_min", 40, 60)
    ora = time.time()
    scad = [k for k, v in _CART_TMP.items() if v["ts"] < ora - 300]
    for k in scad:
        del _CART_TMP[k]
    tok = secrets.token_urlsafe(12)
    _CART_TMP[tok] = {"ts": ora, "data": (req.testo or "").encode("utf-8")}
    return {"url": f"/api/scopri/txt_file/{tok}.txt"}

@app.get("/api/scopri/txt_file/{tok}.txt")
def api_scopri_txt_file(tok: str):
    item = _CART_TMP.get(tok)
    if not item:
        raise HTTPException(status_code=404, detail="File scaduto.")
    return Response(content=item["data"], media_type="text/plain; charset=utf-8", headers={
        "Content-Disposition": 'attachment; filename="card_tigpiu.txt"',
        "Cache-Control": "no-store"
    })


class RichiestaControlloGrafia(BaseModel):
    testo: str


class VoceCorrezioneGrafia(BaseModel):
    errata: str
    corretta: str
    motivo: str


class RispostaControlloGrafia(BaseModel):
    testo_corretto: str
    giudizio: str
    correzioni: list[VoceCorrezioneGrafia]


class RichiestaControlloGrafiaFile(BaseModel):
    nome_file: str
    contenuto_base64: str


def _esegui_controllo_grafia(testo: str) -> dict:
    from morfologia import testo_a_ipa
    graf_esatta_adm, graf_parole_adm = _trova_grafie_fisse_per_frase(testo)
    if graf_esatta_adm:
        uguale = (_norm_testo_confronto(graf_esatta_adm) == _norm_testo_confronto(testo) and graf_esatta_adm.strip() == testo.strip())
        return {
            "testo_corretto": graf_esatta_adm,
            "ipa": testo_a_ipa(graf_esatta_adm),
            "giudizio": "Grafîa Ofiçiâ già verificata e approvata manualmente." if uguale else "Applicata la Grafîa Ofiçiâ verificata dall'amministratore.",
            "correzioni": [] if uguale else [{"errata": testo.strip(), "corretta": graf_esatta_adm, "motivo": "Correzione approvata dall'amministratore su Grafîa Ofiçiâ."}],
        }
    nota_adm = ("\n- Correzioni verificate dall\'Admin (priorità assoluta): " + "; ".join(graf_parole_adm)) if graf_parole_adm else ""
    prompt = (
        "Analizza e correggi questo testo genovese secondo la Grafîa Ofiçiâ dell'Académia Ligùstica do Brénno e il TIG:\n"
        "- Mai '-u' finale nei nomi (sempre '-o', es. òmmo; ammesse forme contratte tipo 'chò-u', 'mandòu').\n"
        "- Sempre 'np'/'nb' invece di 'mp'/'mb' (es. ténpo, gànba).\n"
        "- Accenti corretti (é/è/ê/ò/ó/ô/û/æ), nn- intervocalica (cànn-a), niente doppie pretoniche (camìn), niente 'gl', clitici obbligatori (o/a/ti/i).\n"
        "- Restituisci:\n"
        "  * 'testo_corretto': il testo riscritto in perfetta Grafîa Ofiçiâ (se già corretto, lascialo invariato).\n"
        "  * 'giudizio': un breve commento chiaro in italiano (1-2 frasi).\n"
        "  * 'correzioni': elenco puntuale di ogni parola o espressione modificata ('errata', 'corretta', 'motivo' breve in italiano). Se non ci sono errori, restituisci lista vuota.\n\n"
        f"{nota_adm}\nTESTO DA CONTROLLARE:\n{testo}"
    )
    try:
        raw_txt, _ = _chiama_gemini(prompt, SYSTEM_INSTRUCTION_IT_TO_LIJ, schema=RispostaControlloGrafia)
        dati = json.loads(raw_txt)
        corretto = _post_pulisci_genovese(dati.get("testo_corretto") or testo) or testo
        correzioni = []
        for c in (dati.get("correzioni") or []):
            if isinstance(c, dict):
                e_s = (c.get("errata") or "").strip()
                c_s = _post_pulisci_genovese((c.get("corretta") or "").strip()) or (c.get("corretta") or "").strip()
                m_s = (c.get("motivo") or "").strip()
                if e_s or c_s:
                    correzioni.append({"errata": e_s, "corretta": c_s, "motivo": m_s})
        giudizio = (dati.get("giudizio") or "Controllo completato.").strip()
        return {"testo_corretto": corretto, "ipa": testo_a_ipa(corretto), "giudizio": giudizio, "correzioni": correzioni}
    except Exception:
        raise HTTPException(status_code=503, detail="Servizio di controllo momentaneamente occupato, riprova tra poco.")


@app.post("/api/scopri/controlla_grafia")
def api_scopri_controlla_grafia(request: Request, req: RichiestaControlloGrafia):
    _controlla_rate_limit(request, "scopri_min", 25, 60)
    _controlla_rate_limit(request, "scopri_ora", 180, 3600)
    testo = (req.testo or "").strip()
    if not testo:
        raise HTTPException(status_code=400, detail="Inserisci un testo da controllare.")
    if len(testo) > 1500:
        raise HTTPException(status_code=400, detail="Testo troppo lungo (massimo 1500 caratteri).")
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=503, detail="Servizio di controllo momentaneamente non disponibile.")
    return _esegui_controllo_grafia(testo)


@app.post("/api/scopri/controlla_grafia_file")
def api_scopri_controlla_grafia_file(request: Request, req: RichiestaControlloGrafiaFile):
    _controlla_rate_limit(request, "scopri_file_min", 10, 60)
    _controlla_rate_limit(request, "scopri_file_ora", 50, 3600)
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=503, detail="Servizio di controllo momentaneamente non disponibile.")
    testo_estratto, troncato = _estrai_testo_da_file(req.nome_file, req.contenuto_base64, "lij_to_it")
    ris = _esegui_controllo_grafia(testo_estratto)
    return {**ris, "testo_riconosciuto": testo_estratto, "troncato": troncato}


_SCOPRI_SUGG_CACHE = None


def _chiave_tollerante_zen(testo: str) -> str:
    t = unicodedata.normalize("NFKD", (testo or "").lower().replace("æ", "e").replace("ç", "s"))
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"[^\w\s]", " ", t)
    t = t.replace("ae", "e").replace("sc", "s").replace("x", "s").replace("z", "s")
    t = t.replace("u", "o").replace("mp", "np").replace("mb", "nb")
    t = re.sub(r"(.)\1+", r"\1", t)
    return re.sub(r"\s+", " ", t).strip()


def _pulisci_gloss_breve(it_key: str) -> str:
    s = re.sub(r"/\d+\b", "", str(it_key or "")).strip()
    s = re.sub(r"\([^)]*\)", "", s).strip()
    s = re.split(r"[;|]", s)[0].strip()
    parti = [p.strip() for p in s.split(",") if p.strip()]
    if len(parti) > 2:
        s = ", ".join(parti[:2])
    if len(s) > 36:
        s = s[:34].rstrip(" ,;") + "..."
    return s


def _get_scopri_suggerimenti_idx():
    global _SCOPRI_SUGG_CACHE
    if _SCOPRI_SUGG_CACHE is not None:
        return _SCOPRI_SUGG_CACHE
    pool = _get_frasi_scopri_pool()
    cnt_exact = {}
    for m in pool:
        viste_frase = set()
        for raw_w in re.findall(r"[A-Za-zÀ-ÖØ-öø-ÿ’'\-]+", m.get("lij") or ""):
            w = raw_w.strip("’'-").lower()
            if len(w) < 2:
                continue
            if w not in viste_frase:
                viste_frase.add(w)
                cnt_exact[w] = cnt_exact.get(w, 0) + 1

    tig_best = {}
    for zen_norm_full, varianti_norm, n_words, is_not_tig, is_v_hint, it_key, zen_val in TIG_ZEN_LISTA:
        if is_not_tig != 0:
            continue
        it_br = _pulisci_gloss_breve(it_key)
        if not it_br or len(it_br.split()) > 3:
            continue
        zen_pul = re.sub(r"\([^)]*\)", "", zen_val)
        forme_raw = [p.strip() for p in re.split(r"[|,;/]", zen_pul) if p.strip()]
        is_unica = 0 if len(forme_raw) == 1 else 1
        is_num1 = 0 if ("/1" in it_key or "/" not in it_key) else 1
        it_n = normalizza_it(it_br).strip()
        for fr in forme_raw:
            if " " in fr or len(fr) < 2:
                continue
            fr_low = fr.lower()
            if fr_low not in cnt_exact:
                continue
            fr_n = normalizza_zen(fr_low).strip()
            rad_aff = 0 if (len(it_n) >= 2 and len(fr_n) >= 2 and it_n[:2] == fr_n[:2]) else 1
            rank = (is_unica, is_num1, rad_aff, len(it_br), it_br)
            cur = tig_best.get(fr_low)
            if cur is None or rank < cur[0]:
                tig_best[fr_low] = (rank, fr, it_br)

    idx = []
    skip_exact = {"de", "in", "pe", "da", "su", "co", "no", "se", "un", "na", "ti", "mi", "le", "lo", "la", "ch", "gh", "ma", "do", "da", "a", "o", "e", "i", "u"}
    for w_low, n_cards in cnt_exact.items():
        if w_low in skip_exact:
            continue
        info = tig_best.get(w_low)
        if not info:
            continue
        _, lij_uff, it_br = info
        idx.append({
            "lij": lij_uff,
            "it": it_br,
            "zn": re.sub(r"\s+", "", normalizza_zen(lij_uff)),
            "zt": _chiave_tollerante_zen(lij_uff).replace(" ", ""),
            "in": re.sub(r"\s+", " ", normalizza_it(it_br)).strip(),
            "n": n_cards,
        })
    idx.sort(key=lambda x: (-x["n"], len(x["lij"])))
    _SCOPRI_SUGG_CACHE = idx
    return idx


@app.get("/api/scopri/suggerimenti")
def api_scopri_suggerimenti(request: Request, q: str = "", limit: int = 16, lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 120, 60)
    q_clean = (q or "").strip()
    if len(q_clean) < 2:
        return {"items": []}
    limit = max(1, min(24, limit))
    lang_norm = (lang or "it").strip().lower()
    qn_zen = re.sub(r"\s+", "", normalizza_zen(q_clean))
    qn_tol = _chiave_tollerante_zen(q_clean).replace(" ", "")
    it_queries = []
    qn_it_orig = re.sub(r"\s+", " ", normalizza_it(q_clean)).strip()
    if qn_it_orig:
        it_queries.append(qn_it_orig)
    if lang_norm in ("es", "fr", "en"):
        tr_it = _diz_straniera_a_it(q_clean, lang_norm)
        for p_it in (tr_it or "").split(","):
            pn = re.sub(r"\s+", " ", normalizza_it(p_it)).strip()
            if pn and pn not in it_queries:
                it_queries.append(pn)
    idx = _get_scopri_suggerimenti_idx()
    cand = []
    for item in idx:
        score = None
        it_parts = [x.strip() for x in item["in"].split(",") if x.strip()]
        if qn_zen and item["zn"] == qn_zen:
            score = 0
        elif any(qi == p for qi in it_queries for p in it_parts) or any(qi == item["in"] for qi in it_queries):
            score = 1
        elif qn_tol and item["zt"] == qn_tol:
            score = 2
        elif qn_zen and item["zn"].startswith(qn_zen):
            score = 3
        elif any((p.startswith(qi) or f" {qi}" in p) for qi in it_queries for p in it_parts if len(qi) >= 2):
            score = 4
        elif qn_tol and item["zt"].startswith(qn_tol):
            score = 5
        elif len(qn_zen) >= 3 and qn_zen in item["zn"]:
            score = 6
        elif len(qn_tol) >= 3 and qn_tol in item["zt"]:
            score = 7
        if score is not None:
            cand.append((score, -item["n"], len(item["lij"]), item))
    cand.sort(key=lambda x: (x[0], x[1], x[2]))
    out = [{"lij": c[3]["lij"], "it": c[3]["it"], "n": c[3]["n"]} for c in cand[:limit]]
    if lang_norm in ("es", "fr", "en") and out:
        mp_it = _diz_batch_it_a_straniera([o["it"] for o in out if o.get("it")], lang_norm)
        for o in out:
            if o.get("it") in mp_it:
                o["it"] = mp_it[o["it"]]
    return {"items": out}



_MODULO_TITOLI_L10N = {}

def _lookup_trad_statica(txt: str, ln: str):
    t = (txt or "").strip()
    if not t or ln not in ("es", "fr", "en"):
        return ""
    for m in (METAFORE if "METAFORE" in globals() and METAFORE else []):
        if (m.get("it") or "").strip() == t and m.get(ln):
            return str(m[ln]).strip()
    for p in (PROVERBI_FRISONI if "PROVERBI_FRISONI" in globals() and PROVERBI_FRISONI else []):
        if (p.get("it") or "").strip() == t and p.get(ln):
            return str(p[ln]).strip()
    return ""

def _localizza_risposta_scopri(res, lang: str = "it"):
    ln = (lang or "it").strip().lower()
    if ln not in ("es", "fr", "en") or not isinstance(res, dict):
        return res
    da_tr = []
    for x in (res.get("items") or []):
        if isinstance(x, dict):
            pre_tr = str(x.pop(ln, "") or "").strip()
            for _lc in ("es", "fr", "en"):
                x.pop(_lc, None)
            if pre_tr:
                x["it"] = pre_tr
            elif x.get("it"):
                da_tr.append(str(x["it"]))
            if x.get("titolo"): da_tr.append(str(x["titolo"]))
    for d in (res.get("domande") or []):
        if isinstance(d, dict):
            if d.get("domanda") and not d.get("_domanda_ok"): da_tr.append(str(d["domanda"]))
            if d.get("spiegazione") and not d.get("_spieg_ok"): da_tr.append(str(d["spiegazione"]))
            if d.get("tradurre_opzioni") is True:
                for op in (d.get("opzioni") or []):
                    if isinstance(op, str) and op.strip():
                        da_tr.append(op.strip())
    for k_top in ("categoria", "it"):
        if res.get(k_top) and isinstance(res[k_top], str):
            da_tr.append(res[k_top])
    da_tr = list(dict.fromkeys([t for t in da_tr if t.strip()]))[:60]
    if not da_tr:
        return res
    mp = {}
    da_tr_rem = []
    for _s in da_tr:
        _st = _lookup_trad_statica(_s, ln)
        if _st: mp[_s] = _st
        else: da_tr_rem.append(_s)
    if da_tr_rem:
        mp.update(_diz_batch_it_a_straniera(da_tr_rem, ln))
    for x in (res.get("items") or []):
        if isinstance(x, dict):
            if x.get("it") in mp: x["it"] = mp[x["it"]]
            if x.get("titolo") in mp: x["titolo"] = mp[x["titolo"]]
    for d in (res.get("domande") or []):
        if isinstance(d, dict):
            if not d.pop("_domanda_ok", False) and d.get("domanda") in mp:
                d["domanda"] = mp[d["domanda"]]
            if not d.pop("_spieg_ok", False) and d.get("spiegazione") in mp:
                d["spiegazione"] = mp[d["spiegazione"]]
            tr_ops = d.pop("tradurre_opzioni", False)
            if tr_ops is True and isinstance(d.get("opzioni"), list):
                d["opzioni"] = [mp.get(str(op).strip(), op) for op in d["opzioni"]]
    for k_top in ("categoria", "it"):
        if res.get(k_top) in mp:
            res[k_top] = mp[res[k_top]]
    return res

@app.get("/api/scopri/metafore")
def api_scopri_metafore(request: Request, q: str = "", offset: int = 0, limit: int = 30, rnd: int = 0, lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    lista = _get_frasi_scopri_pool()
    offset = max(0, offset)
    limit = max(1, min(50, limit))
    giorno = None
    if lista:
        oggi_obj = datetime.date.today()
        idx_g = oggi_obj.toordinal() % len(lista)
        g = lista[idx_g]
        g_lij = g.get("lij", "")
        g_it = g.get("it", "")
        g_es = (g.get("es") or "").strip()
        g_langs = {"es": g_es, "fr": str(g.get("fr") or "").strip(), "en": str(g.get("en") or "").strip()}
        for lc, lnome in (("es", "spagnolo"), ("fr", "francese"), ("en", "inglese")):
            if not g_langs[lc] and g_it:
                k_fg = (oggi_obj.isoformat(), g_lij, lc)
                if k_fg in _FRASE_GIORNO_TRAD_CACHE:
                    g_langs[lc] = _FRASE_GIORNO_TRAD_CACHE[k_fg]
                else:
                    tr_fg = _traduci_fallback_web(g_it, "it", lc) or _traduci_uscita_straniera(g_it, lnome)
                    if tr_fg and tr_fg != g_it:
                        if len(_FRASE_GIORNO_TRAD_CACHE) > 60:
                            _FRASE_GIORNO_TRAD_CACHE.clear()
                        _FRASE_GIORNO_TRAD_CACHE[k_fg] = tr_fg
                        g_langs[lc] = tr_fg
        giorno = {"lij": g_lij, "it": g_it, "es": g_langs["es"], "fr": g_langs["fr"], "en": g_langs["en"], "titolo": g.get("titolo", "")}
    def _parola_intera_in(testo_n, term_n):
        if not testo_n or not term_n:
            return False
        return re.search(r"(?<!\w)" + re.escape(term_n) + r"(?!\w)", testo_n) is not None

    q_clean = (q or "").strip()
    lang_norm = (lang or "it").strip().lower()
    if q_clean:
        qn_it = normalizza_it(q_clean).strip()
        qn_zen = normalizza_zen(q_clean).strip()
        qn_tol = _chiave_tollerante_zen(q_clean)
        it_cands = [qn_it] if qn_it else []
        if lang_norm in ("es", "fr", "en"):
            tr_it = _diz_straniera_a_it(q_clean, lang_norm)
            for p_it in (tr_it or "").split(","):
                pn = normalizza_it(p_it).strip()
                if pn and pn not in it_cands:
                    it_cands.append(pn)
        tier1, tier2, tier3 = [], [], []
        for m in lista:
            m_it = normalizza_it(m.get("it", ""))
            m_zen = normalizza_zen(m.get("lij", ""))
            m_tit = (m.get("titolo", "") or "").lower()
            m_loc = normalizza_it(m.get(lang_norm, "")) if lang_norm in ("es", "fr", "en") else ""
            if (m_loc and _parola_intera_in(m_loc, qn_it)) or any(_parola_intera_in(m_it, ic) for ic in it_cands) or (qn_zen and _parola_intera_in(m_zen, qn_zen)):
                tier1.append(m)
            elif (m_loc and qn_it and qn_it in m_loc) or any(ic in m_it for ic in it_cands if len(ic) >= 2) or (qn_zen and qn_zen in m_zen) or (q_clean.lower() in m_tit):
                tier2.append(m)
            elif qn_tol and len(qn_tol) >= 2:
                parole_t = _chiave_tollerante_zen(m.get("lij", "")).split()
                if any(pw == qn_tol or (len(qn_tol) >= 3 and pw.startswith(qn_tol)) for pw in parole_t):
                    tier3.append(m)
        filtrati = tier1 + tier2 + tier3
    else:
        filtrati = lista
    tot = len(filtrati)
    if rnd == 1 and filtrati:
        scelte = random.sample(filtrati, min(limit, len(filtrati)))
        slice_m = [{"lij": sc.get("lij", ""), "it": sc.get("it", ""), "es": sc.get("es", ""), "fr": sc.get("fr", ""), "en": sc.get("en", ""), "titolo": sc.get("titolo", "")} for sc in scelte]
    else:
        slice_m = [{"lij": m.get("lij", ""), "it": m.get("it", ""), "es": m.get("es", ""), "fr": m.get("fr", ""), "en": m.get("en", ""), "titolo": m.get("titolo", "")} for m in filtrati[offset:offset + limit]]
    return _localizza_risposta_scopri({"totale": tot, "giorno": giorno, "items": slice_m}, lang)


_QUIZ_ERRORI_TIPICI = {
    "accenti": [
        {
            "domanda": "Come si scrive correttamente «adesso» in Grafîa Ofiçiâ?",
            "opzioni": ["òua", "ôa", "òa", "óua"],
            "corretta": 0,
            "spiegazione": "«òua» (con ò aperta e u) significa «adesso»; «ôa» significa «ora» (60 minuti).",
        },
        {
            "domanda": "Qual è la grafia corretta per «ora» (60 minuti)?",
            "opzioni": ["ôa", "òua", "óua", "oa"],
            "corretta": 0,
            "spiegazione": "«ôa» porta l'accento circonflesso perché la vocale o chiusa è lunga.",
        },
        {
            "domanda": "Come si scrive «Genova» in Grafîa Ofiçiâ?",
            "opzioni": ["Zêna", "Zèna", "Zéna", "Zena"],
            "corretta": 0,
            "spiegazione": "«Zêna» vuole l'accento circonflesso «ê» sulla e chiusa lunga.",
        },
        {
            "domanda": "Come si scrive «medico» in Grafîa Ofiçiâ?",
            "opzioni": ["mêgo", "mègo", "mégo", "mêgu"],
            "corretta": 0,
            "spiegazione": "In Grafîa Ofiçiâ si scrive «mêgo» (e chiusa lunga + -o finale).",
        },
        {
            "domanda": "Come si scrive «tavola / tavolo»?",
            "opzioni": ["töa", "tòa", "tôa", "toà"],
            "corretta": 0,
            "spiegazione": "La dieresi su «ö» indica il suono arrotondato lungo tipico del genovese (/ˈtøːa/).",
        },
        {
            "domanda": "Quale forma è corretta per «casa»?",
            "opzioni": ["câza", "càza", "cáza", "caza"],
            "corretta": 0,
            "spiegazione": "La «a» tonica lunga di «câza» porta sempre l'accento circonflesso «â».",
        },
        {
            "domanda": "Come si scrive «ufficio / studio»?",
            "opzioni": ["scàgno", "scâgno", "scágno", "scagno"],
            "corretta": 0,
            "spiegazione": "«scàgno» ha una «a» breve accentata, quindi vuole l'accento grave «à».",
        },
        {
            "domanda": "Come si scrive «bicchiere» in Grafîa Ofiçiâ?",
            "opzioni": ["gòtto", "gótto", "gôtto", "gotto"],
            "corretta": 0,
            "spiegazione": "«gòtto» ha la «o» aperta breve e vuole l'accento grave «ò».",
        },
        {
            "domanda": "Quale grafia distingue «piatto» (da tavola) da «piatto» (liscio)?",
            "opzioni": ["piâto (stoviglia) / ciàtto (agg.)", "piàto / ciâto", "piáto / ciàtto", "piâto / ciâtto"],
            "corretta": 0,
            "spiegazione": "«piâto» ha la «a» lunga (accento circonflesso), mentre l'aggettivo «ciàtto» ha «a» breve.",
        },
        {
            "domanda": "Come si scrive «focaccia»?",
            "opzioni": ["fugàssa", "fugâssa", "fugássa", "fùgassa"],
            "corretta": 0,
            "spiegazione": "In «fugàssa» l'accento cade sulla «a» breve (grave) prima della doppia ss.",
        },
        {
            "domanda": "Come si scrive «treno» in Grafîa Ofiçiâ?",
            "opzioni": ["trêno", "tréno", "trèno", "treno"],
            "corretta": 0,
            "spiegazione": "«trêno» ha la «e» chiusa lunga e vuole il circonflesso «ê».",
        },
        {
            "domanda": "Come si scrive «buona» (es. buona sera: ___ séia)?",
            "opzioni": ["bónn-a", "bònn-a", "bônn-a", "bónna"],
            "corretta": 0,
            "spiegazione": "«bónn-a» ha la «o» chiusa breve («ó») e il gruppo nasale intervocalico «nn-».",
        },
    ],
    "ortografia": [
        {
            "domanda": "Come si scrive «tempo» secondo la regola np/nb?",
            "opzioni": ["ténpo", "témpo", "tèmpu", "tempo"],
            "corretta": 0,
            "spiegazione": "In Grafîa Ofiçiâ davanti a «p» e «b» si scrive sempre «n» (np, nb), mai «m»!",
        },
        {
            "domanda": "Qual è la grafia corretta per «uomo»?",
            "opzioni": ["òmmo", "òmmu", "òmo", "ómmo"],
            "corretta": 0,
            "spiegazione": "In Grafîa Ofiçiâ i nomi finiscono in «-o» (mai «-u») e dopo vocale tonica breve si raddoppia la «m».",
        },
        {
            "domanda": "Come si scrive «gamba»?",
            "opzioni": ["gànba", "gàmba", "gànpa", "gàmmba"],
            "corretta": 0,
            "spiegazione": "Davanti a «b» in genovese si scrive sempre «n» («nb»), quindi «gànba».",
        },
        {
            "domanda": "Come si scrive «canna» (con la n nasale velare)?",
            "opzioni": ["cànn-a", "cànna", "càna", "cânn-a"],
            "corretta": 0,
            "spiegazione": "Il trattino in «nn-» indica il suono nasale velare seguito da vocale (come in «Zêna», «lùnn-a», «bónn-a»).",
        },
        {
            "domanda": "Come si scrive «figlio» in Grafîa Ofiçiâ?",
            "opzioni": ["fìggio", "fìglio", "fìgio", "fìggiu"],
            "corretta": 0,
            "spiegazione": "Il gruppo italiano «gl» non si usa: il suono corrispondente in genovese si scrive «gg» («fìggio»).",
        },
        {
            "domanda": "Come si scrive «cammino / percorso» (senza doppie pretoniche)?",
            "opzioni": ["camìn", "cammìn", "camìnn", "càmmin"],
            "corretta": 0,
            "spiegazione": "In genovese non si scrivono le doppie consonanti prima della sillaba accentata (pretoniche): «camìn», non «cammìn».",
        },
        {
            "domanda": "Come si scrive «ubriaco» in Grafîa Ofiçiâ?",
            "opzioni": ["inbriægo", "imbriægo", "inbriægu", "imbriego"],
            "corretta": 0,
            "spiegazione": "Si applicano tre regole insieme: «nb» (mai mb), «æ» per il suono aperto lungo, e «-o» finale!",
        },
        {
            "domanda": "Qual è il participio corretto di «tradûe» (tradotto)?",
            "opzioni": ["tradûto", "tradùtto", "tradòuto", "tradûtu"],
            "corretta": 0,
            "spiegazione": "Il participio è «tradûto» (con «û» alla francese lunga e «-o» finale).",
        },
        {
            "domanda": "Qual è il participio corretto di «piâxe» (piaciuto/a/e)?",
            "opzioni": ["piâxûo / piâxûe", "piaciûo / piaciûe", "piâxiùo", "piâxûu"],
            "corretta": 0,
            "spiegazione": "Si usa la «x» (/ʒ/) e non «ci» italianizzato: quindi «piâxûo / piâxûe», mai «piaciûe».",
        },
        {
            "domanda": "Come si scrive «appoggiato»?",
            "opzioni": ["arenbòu", "arembòu", "arrembòu", "arenbòo"],
            "corretta": 0,
            "spiegazione": "Niente doppia pretonica («ar», non «arr»), «nb» («nb», non mb) e finale «-òu»!",
        },
    ],
    "clitici": [
        {
            "domanda": "Completa: «Ti ___ pàrli bén zenéize» (Tu parli bene genovese)",
            "opzioni": ["ti", "o", "a", "(nessuno)"],
            "corretta": 0,
            "spiegazione": "Alla 2ª persona singolare il clitico soggetto «ti» è obbligatorio davanti al verbo: «Ti ti pàrli».",
        },
        {
            "domanda": "Completa: «O Màrio ___ travàggia a Zêna»",
            "opzioni": ["o", "a", "ti", "(nessuno)"],
            "corretta": 0,
            "spiegazione": "Alla 3ª persona maschile singolare serve il clitico «o» davanti a consonante: «O Màrio o travàggia».",
        },
        {
            "domanda": "Completa: «A Màia ___ l'é partîa vêi» (Maria è partita ieri)",
            "opzioni": ["a", "o", "ti", "i"],
            "corretta": 0,
            "spiegazione": "Alla 3ª persona femminile singolare serve il clitico «a» (seguito da l' davanti al verbo ése): «A Màia a l'é...».",
        },
        {
            "domanda": "Completa: «Lê ___ l'à dîto a veitæ» (Lui ha detto la verità)",
            "opzioni": ["o", "a", "ti", "(nessuno)"],
            "corretta": 0,
            "spiegazione": "Con soggetto maschile («lê» = lui) e verbo iniziato per vocale serve «o l'»: «Lê o l'à dîto».",
        },
        {
            "domanda": "Completa: «Ti ___ ê arivòu prèsto!» (Sei arrivato presto!)",
            "opzioni": ["t'", "o", "a", "l'"],
            "corretta": 0,
            "spiegazione": "Davanti a vocale del verbo «êse», il clitico «ti» di 2ª persona si elide in «t'»: «Ti t'ê arivòu».",
        },
        {
            "domanda": "Quale di queste frasi è corretta per dire «Il tempo è bello»?",
            "opzioni": ["O ténpo o l'é bèllo", "O ténpo é bèllo", "O témpo o l'é bèllo", "O ténpo l'é bèllo"],
            "corretta": 0,
            "spiegazione": "Servono sia il clitico «o» che «l'» davanti a «é» («o l'é»), oltre a «np» in «ténpo».",
        },
        {
            "domanda": "Completa: «A câza ___ l'é vixìn a-o mâ» (La casa è vicino al mare)",
            "opzioni": ["a", "o", "ti", "i"],
            "corretta": 0,
            "spiegazione": "«Câza» è femminile singolare, quindi il verbo vuole il clitico «a» (+ «l'» davanti a «é»): «a l'é».",
        },
        {
            "domanda": "Completa: «Ti ___ væ a-o mercòu?» (Vai al mercato?)",
            "opzioni": ["ti", "o", "a", "(nessuno)"],
            "corretta": 0,
            "spiegazione": "La 2ª persona singolare con verbo per consonante richiede sempre il clitico «ti»: «Ti ti væ».",
        },
    ],
}


def _applica_trad_modulo_json(key: str, out: dict, ln: str):
    if ln not in ("es", "fr", "en") or not isinstance(out, dict):
        return
    if key == "cuciniera":
        for c in (out.get("categorie") or []):
            if isinstance(c, dict) and c.get(f"titolo_{ln}"):
                c["titolo"] = c[f"titolo_{ln}"]
        for c in (out.get("alimenti_categorie") or []):
            if isinstance(c, dict) and c.get(f"titolo_{ln}"):
                c["titolo"] = c[f"titolo_{ln}"]
        for a in (out.get("alimenti") or []):
            if isinstance(a, dict):
                if a.get(ln): a["it"] = a[ln]
                if a.get(f"nota_{ln}"): a["nota"] = a[f"nota_{ln}"]
        for t in (out.get("timeline_pesto") or []):
            if isinstance(t, dict):
                if t.get(f"titolo_{ln}"): t["titolo"] = t[f"titolo_{ln}"]
                if t.get(f"dettaglio_{ln}"): t["dettaglio"] = t[f"dettaglio_{ln}"]
        for r in (out.get("ricette") or []):
            if isinstance(r, dict):
                for src_k, dst_k in [(f"titolo_{ln}", "titolo_it"), (f"sottosezione_{ln}", "sottosezione"),
                                     (f"tempo_{ln}", "tempo"), (f"difficolta_{ln}", "difficolta"),
                                     (f"nota_storica_{ln}", "nota_storica"), (f"preparazione_{ln}", "preparazione_it")]:
                    if r.get(src_k): r[dst_k] = r[src_k]
                if r.get(f"ingredienti_{ln}") is not None:
                    r["ingredienti"] = r[f"ingredienti_{ln}"]
                elif isinstance(r.get("ingredienti"), list):
                    for el in r["ingredienti"]:
                        if isinstance(el, dict):
                            for k in ("it", "nome", "qta", "nota"):
                                if el.get(f"{k}_{ln}"): el[k] = el[f"{k}_{ln}"]
    elif key == "tempo":
        for catk in ("categorie_cronologiche", "categorie_tematiche", "menu_tematico", "aree_territoriali", "rami_territoriali"):
            for el in (out.get(catk) or []):
                if isinstance(el, dict):
                    if el.get(f"titolo_{ln}"): el["titolo"] = el[f"titolo_{ln}"]
                    for subk in ("sottocategorie", "territori"):
                        if isinstance(el.get(subk), list):
                            for s_el in el[subk]:
                                if isinstance(s_el, dict):
                                    if s_el.get(f"titolo_{ln}"): s_el["titolo"] = s_el[f"titolo_{ln}"]
                                    if s_el.get(f"nome_{ln}"): s_el["nome"] = s_el[f"nome_{ln}"]
        if out.get(f"premessa_grafia_{ln}"):
            out["premessa_grafia"] = out[f"premessa_grafia_{ln}"]
        for t in (out.get("tappe") or []):
            if isinstance(t, dict):
                for k in ("titolo", "epoca", "descrizione", "citazione_it", "autore"):
                    if t.get(f"{k}_{ln}"): t[k] = t[f"{k}_{ln}"]
        for sec in ("pubblicazioni", "opere_teatro", "film_cinema", "gruppi_comici", "canzoni", "album", "poesia_prosa", "festival", "canti_pd", "web_fonti"):
            for el in (out.get(sec) or []):
                if isinstance(el, dict):
                    for k in ("nota", "note", "nota_grafia", "variante_linguistica", "lingua_area", "formato", "tipo", "stato"):
                        if el.get(f"{k}_{ln}"): el[k] = el[f"{k}_{ln}"]
                    if el.get(f"trad_{ln}"): el["trad_it"] = el[f"trad_{ln}"]
    elif key == "spazio":
        if out.get(f"premessa_pronunce_{ln}"):
            out["premessa_pronunce"] = out[f"premessa_pronunce_{ln}"]
        if out.get(f"sottosezioni_l10n_{ln}"):
            out["sottosezioni_l10n"] = out[f"sottosezioni_l10n_{ln}"]
        for c in (out.get("categorie") or []):
            if isinstance(c, dict) and c.get(f"titolo_{ln}"):
                c["titolo"] = c[f"titolo_{ln}"]
        for pr in (out.get("pronunce") or []):
            if isinstance(pr, dict):
                for k in ("it", "descrizione", "sottosezione"):
                    if pr.get(f"{k}_{ln}"): pr[k] = pr[f"{k}_{ln}"]
        for v in (out.get("voci") or []):
            if isinstance(v, dict):
                for k in ("descrizione", "tipo_breve", "it"):
                    if v.get(f"{k}_{ln}"): v[k] = v[f"{k}_{ln}"]

@app.get("/api/scopri/modulo/{nome}")
def api_scopri_modulo(request: Request, nome: str, lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    ammessi = {
        "spazio": "scopri_spazio.json",
        "tempo": "scopri_tempo.json",
        "modi": "scopri_modi.json",
        "cuciniera": "scopri_cuciniera.json",
    }
    key = (nome or "").strip().lower()
    if key not in ammessi:
        raise HTTPException(status_code=404, detail="Modulo Scopri non trovato.")
    data = _leggi_json_locale(ammessi[key], default={})
    if not isinstance(data, dict):
        return {}
    ln = (lang or "it").strip().lower()
    if ln not in ("es", "fr", "en"):
        return data
    ck = (key, ln)
    if ck in _MODULO_TITOLI_L10N:
        return _MODULO_TITOLI_L10N[ck]
    import copy
    out = copy.deepcopy(data)
    _applica_trad_modulo_json(key, out, ln)
    out["_lang"] = ln
    da_tr = [] if key in ("cuciniera", "tempo", "spazio") else [str(c["titolo"]) for c in (out.get("categorie") or []) if isinstance(c, dict) and c.get("titolo")]
    for k_prem in ("premessa_pronunce", "premessa_grafia"):
        if out.get(k_prem): da_tr.append(str(out[k_prem]))
    if da_tr:
        mp = _diz_batch_it_a_straniera(da_tr, ln)
        if key not in ("cuciniera", "tempo", "spazio"):
            for c in (out.get("categorie") or []):
                if isinstance(c, dict) and c.get("titolo") in mp: c["titolo"] = mp[c["titolo"]]
        for k_prem in ("premessa_pronunce", "premessa_grafia"):
            if out.get(k_prem) in mp: out[k_prem] = mp[out[k_prem]]
    _MODULO_TITOLI_L10N[ck] = out
    return out


@app.get("/api/scopri/modi")
def api_scopri_modi(request: Request, cat: str = "tutti", q: str = "", offset: int = 0, limit: int = 30, rnd: int = 0, lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    cfg_modi = _leggi_json_locale("scopri_modi.json", default={})
    import copy as _cp_m
    cats = _cp_m.deepcopy(cfg_modi.get("categorie", [])) if isinstance(cfg_modi, dict) else []
    if (lang or "it").strip().lower() in ("es", "fr", "en"):
        _ln_cm = (lang or "it").strip().lower()
        for _cm in cats:
            if isinstance(_cm, dict) and _cm.get(f"titolo_{_ln_cm}"): _cm["titolo"] = _cm[f"titolo_{_ln_cm}"]
    kw = []
    cat_clean = (cat or "tutti").strip().lower()
    for c in cats:
        if isinstance(c, dict) and str(c.get("id", "")).strip().lower() == cat_clean:
            kw = [str(k).strip().lower() for k in (c.get("keywords") or []) if str(k).strip()]
            break
    pool = []
    src_p = PROVERBI_FRISONI if "PROVERBI_FRISONI" in globals() and PROVERBI_FRISONI else []
    ln_m = (lang or "it").strip().lower()
    for p in src_p:
        if not isinstance(p, dict):
            continue
        lij = str(p.get("lij") or "").strip()
        it_orig = str(p.get("it") or "").strip()
        tema = str(p.get("tema") or "").strip()
        tit_orig = f"Proverbio · {tema} (Frisoni 1910)" if tema else "Proverbio (Frisoni 1910)"
        it_out = str(p.get(ln_m) or it_orig).strip() if ln_m in ("es", "fr", "en") else it_orig
        tit_out = str(p.get(f"titolo_{ln_m}") or tit_orig).strip() if ln_m in ("es", "fr", "en") else tit_orig
        if not lij or not it_orig:
            continue
        if cat_clean != "proverbi" and kw:
            blob = f"{lij} {it_orig} {it_out} {tema}".lower()
            if not any(k in blob for k in kw):
                continue
        pool.append({"lij": lij, "it": it_out, "titolo": tit_out})
    if cat_clean != "proverbi":
        src_m = METAFORE if "METAFORE" in globals() and METAFORE else []
        for m in src_m:
            if not isinstance(m, dict):
                continue
            lij = str(m.get("lij") or "").strip()
            it_orig = str(m.get("it") or "").strip()
            tit_orig = str(m.get("titolo") or "").strip()
            it_out = str(m.get(ln_m) or it_orig).strip() if ln_m in ("es", "fr", "en") else it_orig
            tit_out = str(m.get(f"titolo_{ln_m}") or tit_orig).strip() if ln_m in ("es", "fr", "en") else tit_orig
            if not lij or not it_orig:
                continue
            if kw:
                blob = f"{lij} {it_orig} {it_out} {tit_orig}".lower()
                if not any(k in blob for k in kw):
                    continue
            pool.append({"lij": lij, "it": it_out, "titolo": tit_out})

    q_clean = (q or "").strip()
    if q_clean:
        qn_it = normalizza_it(q_clean).strip()
        qn_zen = normalizza_zen(q_clean).strip()
        qn_tol = _chiave_tollerante_zen(q_clean)
        esatti, tolleranti = [], []
        for m in pool:
            m_it = normalizza_it(m["it"])
            m_zen = normalizza_zen(m["lij"])
            m_tit = m["titolo"].lower()
            if (qn_it and qn_it in m_it) or (qn_zen and qn_zen in m_zen) or (q_clean.lower() in m_tit):
                esatti.append(m)
            elif qn_tol and len(qn_tol) >= 2:
                parole_t = _chiave_tollerante_zen(m["lij"]).split()
                if any(qn_tol in pt or pt.startswith(qn_tol) for pt in parole_t):
                    tolleranti.append(m)
        pool = esatti + tolleranti

    totale = len(pool)
    limit = max(1, min(60, limit))
    offset = max(0, offset)
    if rnd == 1 and pool:
        k = min(limit, len(pool))
        items = random.sample(pool, k)
    else:
        items = pool[offset:offset + limit]
    if ln_m in ("es", "fr", "en"):
        return {"totale": totale, "categorie": cats, "items": items}
    return _localizza_risposta_scopri({"totale": totale, "categorie": cats, "items": items}, lang)



def _estrai_persone_verbo(testo_tempo: str, is_cong: bool = False) -> list:
    if not testo_tempo:
        return []
    txt = re.sub(r"\s+", " ", testo_tempo.strip())
    marcatori = [
        ("1ª sing.", "mi",       r"(?:^|\s)(?:che\s+)?mi\s+"),
        ("2ª sing.", "ti",       r"\s+(?:che\s+)?ti(?:\s+ti)?\s+"),
        ("3ª sing.", "lê o/a",   r"\s+(?:che\s+)?lê\s+o/a\s+"),
        ("1ª plur.", "noî",      r"\s+(?:che\s+)?noî\s+"),
        ("2ª plur.", "voî",      r"\s+(?:che\s+)?voî\s+"),
        ("3ª plur.", "lô",       r"\s+(?:che\s+)?lô\s+"),
    ]
    pos = []
    cur = 0
    for lbl, pron, pat in marcatori:
        m = re.search(pat, txt[cur:])
        if not m:
            return []
        pos.append((lbl, pron, cur + m.start(), cur + m.end()))
        cur = cur + m.end()
    out = []
    for i, (lbl, pron, _, v_start) in enumerate(pos):
        v_end = pos[i + 1][2] if i + 1 < len(pos) else len(txt)
        raw_val = txt[v_start:v_end].strip()
        # Prima variante principale se ci sono alternative con '-' o doppio spazio
        raw_val = raw_val.replace("//", "/")
        prima = re.split(r"\s+-\s*|-\s+", raw_val)[0].strip()
        if not prima or len(prima) > 28:
            return []
        pron_show = f"che {pron}" if is_cong else ( "ti ti" if pron == "ti" and not prima.startswith(("t'", "t’")) else pron )
        out.append((lbl, pron_show, prima))
    return out


def _genera_quiz_verbi(n: int = 5, lang: str = "it") -> list:
    if not TABELLE_VERBI:
        return []
    verbi_ok = [v for v in TABELLE_VERBI.values() if isinstance(v, dict) and v.get("zen") and v.get("it")]
    if len(verbi_ok) < 6:
        return []
    domande = []
    tentativi = 0
    usate = set()
    tutti_inf = [(v["zen"], (v["it"][0] if isinstance(v["it"], list) and v["it"] else str(v["it"]))) for v in verbi_ok]
    tutti_part = []
    for v in verbi_ok:
        pm = re.search(r"Passato:\s*(.+)$", str(v.get("participio") or ""))
        if pm:
            pp = pm.group(1).replace("//", "/").strip()
            if pp and len(pp) <= 26:
                tutti_part.append((v["zen"], pp))

    while len(domande) < n and tentativi < 120:
        tentativi += 1
        v = random.choice(verbi_ok)
        zen = v["zen"].strip()
        it_list = v["it"] if isinstance(v["it"], list) else [str(v["it"])]
        it_main_orig = it_list[0].strip()
        it_main = it_main_orig
        if lang in ("es", "fr", "en"):
            _mp_v = _diz_batch_it_a_straniera([it_main_orig], lang)
            it_main = _mp_v.get(it_main_orig, it_main_orig)
        tipo_q = random.choice(["coniug", "coniug", "riconosci", "infinito", "participio"])

        if tipo_q in ("coniug", "riconosci"):
            candidati_tempi = []
            for tname, tstr in (v.get("indicativo") or {}).items():
                candidati_tempi.append(("Indicativo", tname, tstr, False))
            for tname, tstr in (v.get("congiuntivo") or {}).items():
                candidati_tempi.append(("Congiuntivo", tname, tstr, True))
            if not candidati_tempi:
                continue
            modo, tempo, tstr, is_cong = random.choice(candidati_tempi)
            persone = _estrai_persone_verbo(tstr, is_cong=is_cong)
            if len(persone) != 6:
                continue
            lbl, pron, forma_ok = random.choice(persone)

            if tipo_q == "coniug":
                q_key = ("c", zen, modo, tempo, lbl)
                if q_key in usate:
                    continue
                # Distrattori dalle altre forme dello stesso verbo (tempi/persone diverse)
                altre = []
                for _, _, f_alt in persone:
                    if f_alt.lower() != forma_ok.lower():
                        altre.append(f_alt)
                for m2_dict, is_c2 in ((v.get("indicativo") or {}, False), (v.get("congiuntivo") or {}, True)):
                    for ts2 in m2_dict.values():
                        for _, _, f_alt in _estrai_persone_verbo(ts2, is_cong=is_c2):
                            if f_alt.lower() != forma_ok.lower():
                                altre.append(f_alt)
                distr = []
                visti = {forma_ok.lower()}
                random.shuffle(altre)
                for a in altre:
                    if a.lower() not in visti:
                        visti.add(a.lower())
                        distr.append(a)
                    if len(distr) == 3:
                        break
                if len(distr) < 3:
                    continue
                opzioni = [forma_ok] + distr
                random.shuffle(opzioni)
                riep_tempi = " · ".join(f"{pr} {fm}" for _, pr, fm in persone)
                domande.append({
                    "domanda": f"Completa il {tempo} {modo} di «{zen}» ({it_main}): {pron} _____",
                    "opzioni": opzioni,
                    "corretta": opzioni.index(forma_ok),
                    "spiegazione": f"«{zen}» ({it_main}) — {modo} {tempo}: {riep_tempi}.",
                })
                usate.add(q_key)
            else:
                q_key = ("r", zen, forma_ok.lower())
                if q_key in usate:
                    continue
                risp_ok = f"{modo} {tempo} ({lbl})"
                altri_slot = []
                for m_alt in ("Indicativo Presente", "Indicativo Imperfetto", "Indicativo Futuro", "Congiuntivo Presente", "Congiuntivo Imperfetto"):
                    for l_alt in ("1ª sing.", "2ª sing.", "3ª sing.", "1ª plur.", "2ª plur.", "3ª plur."):
                        cand = f"{m_alt} ({l_alt})"
                        if cand != risp_ok:
                            altri_slot.append(cand)
                distr = random.sample(altri_slot, 3)
                opzioni = [risp_ok] + distr
                random.shuffle(opzioni)
                domande.append({
                    "domanda": f"Che modo, tempo e persona è «{pron} {forma_ok}» (verbo «{zen}», {it_main})?",
                    "opzioni": opzioni,
                    "corretta": opzioni.index(risp_ok),
                    "spiegazione": f"«{pron} {forma_ok}» è {risp_ok} di «{zen}» ({it_main}).",
                    "tradurre_opzioni": True,
                })
                usate.add(q_key)

        elif tipo_q == "infinito":
            q_key = ("i", zen)
            if q_key in usate:
                continue
            altri = [z for z, _ in random.sample(tutti_inf, min(15, len(tutti_inf))) if z.lower() != zen.lower()]
            distr = []
            visti = {zen.lower()}
            for a in altri:
                if a.lower() not in visti:
                    visti.add(a.lower())
                    distr.append(a)
                if len(distr) == 3:
                    break
            if len(distr) < 3:
                continue
            opzioni = [zen] + distr
            random.shuffle(opzioni)
            ger = (v.get("gerundio") or "").strip()
            extra_ger = f" (gerundio: {ger})" if ger else ""
            domande.append({
                "domanda": f"Come si dice all'infinito in genovese «{it_main}»?",
                "opzioni": opzioni,
                "corretta": opzioni.index(zen),
                "spiegazione": f"«{zen}» significa «{', '.join(it_list)}»{extra_ger}.",
            })
            usate.add(q_key)

        elif tipo_q == "participio":
            pm = re.search(r"Passato:\s*(.+)$", str(v.get("participio") or ""))
            if not pm or len(tutti_part) < 6:
                continue
            pp_ok = pm.group(1).replace("//", "/").strip()
            if not pp_ok or len(pp_ok) > 26:
                continue
            q_key = ("p", zen)
            if q_key in usate:
                continue
            altri = [p for z, p in random.sample(tutti_part, min(15, len(tutti_part))) if p.lower() != pp_ok.lower()]
            distr = []
            visti = {pp_ok.lower()}
            for a in altri:
                if a.lower() not in visti:
                    visti.add(a.lower())
                    distr.append(a)
                if len(distr) == 3:
                    break
            if len(distr) < 3:
                continue
            opzioni = [pp_ok] + distr
            random.shuffle(opzioni)
            domande.append({
                "domanda": f"Qual è il Participio Passato di «{zen}» ({it_main})?",
                "opzioni": opzioni,
                "corretta": opzioni.index(pp_ok),
                "spiegazione": f"Il Participio Passato di «{zen}» ({it_main}) è «{pp_ok}».",
            })
            usate.add(q_key)
    return domande


@app.get("/api/scopri/quiz")
def api_scopri_quiz(request: Request, tipo: str = "misto", lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    t_norm = (tipo or "misto").strip().lower()
    ln_q = (lang or "it").strip().lower()
    if t_norm == "verbi":
        return _localizza_risposta_scopri({"tipo": "verbi", "domande": _genera_quiz_verbi(5, lang=ln_q)}, lang)
    if t_norm in _QUIZ_ERRORI_TIPICI:
        banca = list(_QUIZ_ERRORI_TIPICI[t_norm])
        scelte = random.sample(banca, min(5, len(banca)))
        domande = []
        for q in scelte:
            _op_map = {
                "(nessuno)": {"es": "(ninguno)", "fr": "(aucun)", "en": "(none)"},
                "piâto (stoviglia) / ciàtto (agg.)": {"es": "piâto (plato) / ciàtto (adj.)", "fr": "piâto (assiette) / ciàtto (adj.)", "en": "piâto (dish) / ciàtto (adj.)"},
            }
            opts = [(_op_map[o][ln_q] if (ln_q in ("es", "fr", "en") and o in _op_map) else o) for o in q["opzioni"]]
            ans_txt = opts[q["corretta"]]
            random.shuffle(opts)
            domande.append({
                "domanda": q["domanda"],
                "opzioni": opts,
                "corretta": opts.index(ans_txt),
                "spiegazione": q.get("spiegazione", ""),
                "tradurre_opzioni": False,
            })
        return _localizza_risposta_scopri({"tipo": t_norm, "domande": domande}, lang)

    ln_qz = (lang or "it").strip().lower()
    pool = []
    if "METAFORE" in globals() and METAFORE:
        for m in METAFORE:
            lij = (m.get("lij") or "").strip()
            it = ((m.get(ln_qz) if ln_qz in ("es", "fr", "en") else None) or m.get("it") or "").strip()
            if 10 <= len(lij) <= 130 and 10 <= len(it) <= 150:
                pool.append((lij, it))
    if len(pool) < 20:
        for k, v in (GLOSSARIO_TIG or {}).items():
            it_p = re.sub(r"/\d+\b|\([^)]*\)", "", k).strip()
            lij_p = re.sub(r"\([^)]*\)", "", v.split("|")[0].split(",")[0]).strip()
            if 3 <= len(it_p) <= 40 and 3 <= len(lij_p) <= 40:
                pool.append((lij_p, it_p))
    if len(pool) < 10:
        return _localizza_risposta_scopri({"tipo": "misto", "domande": []}, lang)
    scelte = random.sample(pool, min(5, len(pool)))
    domande = []
    for lij_ok, it_ok in scelte:
        altri = [p[1] for p in random.sample(pool, min(15, len(pool))) if p[1].lower() != it_ok.lower()]
        distr = []
        visti = {it_ok.lower()}
        for a in altri:
            if a.lower() not in visti:
                visti.add(a.lower())
                distr.append(a)
            if len(distr) == 3:
                break
        opzioni = [it_ok] + distr
        random.shuffle(opzioni)
        domande.append({
            "domanda": lij_ok,
            "_domanda_ok": True,
            "opzioni": opzioni,
            "corretta": opzioni.index(it_ok),
            "spiegazione": "",
            "tradurre_opzioni": False,
        })
    return _localizza_risposta_scopri({"tipo": "misto", "domande": domande}, lang)


_AUDIO_TESTO_CACHE = {}
_AUDIO_SIGN_CACHE = {}


def _scarica_testo_storage(path_txt: str) -> str:
    url, key = _supa_config()
    if not url or not key:
        return ""
    endpoint = f"{url}/storage/v1/object/audio_tig/{urllib.parse.quote(path_txt.lstrip('/'), safe='/')}"
    headers = {"apikey": key}
    if key.startswith("eyJ"):
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read()
            try:
                return raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                return raw.decode("cp1252", errors="replace").strip()
    except Exception:
        return ""


def _pulisci_testo_audio_txt(raw_txt: str, path: str) -> str:
    if not raw_txt:
        return ""
    t = raw_txt.replace("\r\n", "\n").strip()
    t = re.sub(r"^TITOLO WIKIPEDIA:\s*[^\n]+\n*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"===\s*PAGINA\s*\d+\s*===\s*", "", t, flags=re.IGNORECASE)
    t = re.sub(r"^\s*\d+\s+", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    if len(t) > 1800:
        t = t[:1800].rsplit(" ", 1)[0].strip() + "..."
    return t


def _ottieni_testo_audio_bilingue(path: str):
    if path in _AUDIO_TESTO_CACHE:
        return _AUDIO_TESTO_CACHE[path]

    lij_txt, it_txt = "", ""
    if path.startswith("archivio_papagallo/"):
        strofe = [e for e in ESEMPI_WIKI if "papagàllo" in (e.get("titolo") or "").lower()]
        if strofe:
            lij_txt = "\n\n".join((s.get("lij") or "").strip() for s in strofe if s.get("lij"))
            it_txt = "\n\n".join((s.get("it") or "").strip() for s in strofe if s.get("it"))
    else:
        base_no_ext = os.path.splitext(path)[0]
        raw = _scarica_testo_storage(base_no_ext + ".txt")
        lij_txt = _pulisci_testo_audio_txt(raw, path)
        if lij_txt:
            # Cerca prima eventuale corrispondenza in archivio o traduci fedelmente in italiano
            norm_start = normalizza_zen(lij_txt[:90])
            for e in ESEMPI_WIKI:
                if norm_start and norm_start[:45] in normalizza_zen(e.get("lij") or ""):
                    it_txt = (e.get("it") or "").strip()
                    break
            if not it_txt and os.environ.get("GEMINI_API_KEY"):
                try:
                    prompt = (
                        "Traduci fedelmente in italiano naturale e chiaro questo testo genovese "
                        "(restituisci SOLO la traduzione italiana, senza note né IPA):\n\n" + lij_txt
                    )
                    res_it, _ = _chiama_gemini(prompt, SYSTEM_INSTRUCTION_LIJ_TO_IT)
                    # Se _chiama_gemini risponde con testo libero
                    it_txt = (res_it or "").strip()
                except Exception:
                    it_txt = ""

    ris = (lij_txt or "Testo non disponibile per questo audio.", it_txt or "Traduzione non disponibile.")
    if lij_txt:
        _AUDIO_TESTO_CACHE[path] = ris
    return ris


def _lista_audio_archivio():
    ora = time.time()
    if _AUDIO_ARCHIVIO_CACHE["items"] and (ora - _AUDIO_ARCHIVIO_CACHE["ts"]) < 600:
        return _AUDIO_ARCHIVIO_CACHE["items"]
    items = []
    for folder, cat in _CARTELLE_AUDIO_PUB:
        try:
            body = json.dumps({"prefix": folder, "limit": 100, "sortBy": {"column": "name", "order": "asc"}}).encode("utf-8")
            rows = _supa_storage("POST", "object/list/audio_tig", body_bytes=body)
            if isinstance(rows, list):
                for r in rows:
                    nome = (r.get("name") or "").strip()
                    if not nome or nome.startswith(".") or not nome.lower().endswith((".mp3", ".m4a", ".ogg", ".wav")):
                        continue
                    items.append({"categoria": cat, "path": f"{folder}/{nome}"})
        except Exception:
            continue
    _AUDIO_ARCHIVIO_CACHE["ts"] = ora
    _AUDIO_ARCHIVIO_CACHE["items"] = items
    return items


@app.get("/api/scopri/audio_random")
def api_scopri_audio_random(request: Request, escludi: str = "", lang: str = "it"):
    _controlla_rate_limit(request, "scopri_min", 60, 60)
    items = _lista_audio_archivio()
    if not items:
        raise HTTPException(status_code=404, detail="Nessun audio d'archivio disponibile.")
    scelta_pool = [x for x in items if x["path"] != escludi] or items
    scelto = random.choice(scelta_pool)
    p = scelto["path"]
    url, _ = _supa_config()
    _now_s = time.time()
    _c_ent = _AUDIO_SIGN_CACHE.get(p)
    if _c_ent and (_now_s - _c_ent[0]) < 2400:
        signed_full = _c_ent[1]
    else:
        ris = _supa_storage("POST", f"object/sign/audio_tig/{urllib.parse.quote(p, safe='/')}", body_bytes=json.dumps({"expiresIn": 3600}).encode("utf-8"))
        signed = ris.get("signedURL") or ""
        if not signed:
            raise HTTPException(status_code=500, detail="Impossibile generare link audio.")
        signed_full = f"{url}/storage/v1{signed}"
        if len(_AUDIO_SIGN_CACHE) > 300:
            _AUDIO_SIGN_CACHE.clear()
        _AUDIO_SIGN_CACHE[p] = (_now_s, signed_full)
    lij_txt, it_txt = _ottieni_testo_audio_bilingue(p)
    ln_ar = (lang or "it").strip().lower()
    if ln_ar in ("es", "fr", "en"):
        _no_t = {"es": "Texto no disponible para este audio.", "fr": "Texte non disponible pour cet audio.", "en": "Text not available for this audio."}
        _no_tr = {"es": "Traducción no disponible.", "fr": "Traduction non disponible.", "en": "Translation not available."}
        if lij_txt == "Testo non disponibile per questo audio.": lij_txt = _no_t[ln_ar]
        if it_txt == "Traduzione non disponibile.": it_txt = _no_tr[ln_ar]
    if ln_ar in ("es", "fr", "en") and lij_txt:
        _fr_match = next((f for f in FRASI_LETTURA if f.get("lij") == lij_txt and f.get(ln_ar)), None)
        if _fr_match:
            return {
                "path": p,
                "categoria": scelto["categoria"],
                "url": signed_full,
                "lij": lij_txt,
                "it": _fr_match[ln_ar],
            }
    return _localizza_risposta_scopri({
        "path": p,
        "categoria": scelto["categoria"],
        "url": signed_full,
        "lij": lij_txt,
        "it": it_txt,
    }, lang)


@app.get("/scopri", response_class=HTMLResponse)
def pagina_scopri():
    return r"""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0">
<title>Scopri Zenéize — teIGa</title>
<style>
  :root{--red:#BA0A30;--navy:#0F2942;--bg:#F7F5F4;--card:#FFFFFF;--txt:#333;--muted:#666;--bd:#E6E0DE;--acc:#FCE8EC}
  *{box-sizing:border-box;margin:0;padding:0}
  body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--txt);padding:10px 11px 32px;line-height:1.45}
  .tabs{display:flex;gap:5px;margin-bottom:11px;position:sticky;top:0;background:var(--bg);padding:4px 0 8px;z-index:5}
  .tab{flex:1;border:1px solid var(--bd);background:var(--card);color:var(--txt);padding:9px 4px;border-radius:11px;font-weight:700;font-size:12px;cursor:pointer;text-align:center;white-space:nowrap}
  .tab.active{background:var(--red);color:#fff;border-color:var(--red)}
  .panel{display:none}.panel.active{display:block}
  .card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:13px 14px;margin-bottom:10px}
  .day{background:linear-gradient(135deg,#FFF6F7,#FFFFFF);border:1.5px solid #F3C4CE}
  .badge{display:inline-block;background:var(--acc);color:var(--red);font-size:11px;font-weight:800;padding:2px 8px;border-radius:99px;margin-bottom:6px;text-transform:uppercase}
  .lij{font-size:16px;font-weight:700;color:var(--red);margin-bottom:4px}
  .it{font-size:14px;color:var(--txt)}
  .meta{font-size:11px;color:var(--muted);margin-top:5px}
  .row-act{display:flex;gap:7px;flex-wrap:wrap;margin-top:9px;justify-content:center}
  input[type=search],textarea{width:100%;padding:10px 12px;border-radius:12px;border:1px solid var(--bd);font-size:14.5px;margin-bottom:9px;background:#fff;font-family:inherit}
  textarea{min-height:115px;resize:vertical}
  .btn{background:var(--red);color:#fff;border:none;padding:9px 13px;border-radius:10px;font-weight:700;font-size:12.5px;cursor:pointer;display:inline-flex;align-items:center;gap:5px}
  .btn.navy{background:var(--navy);color:#fff}
  .btn.sec{background:#EFECEB;color:#333}
  .btn.mini{padding:7px 11px;font-size:12px;border-radius:9px}
  .btn:disabled{opacity:0.55;cursor:default}
  .opt{display:block;width:100%;text-align:left;padding:10px 12px;margin-top:7px;border:1px solid var(--bd);border-radius:10px;background:#FAF8F7;font-size:14px;cursor:pointer}
  .opt.ok{background:#E8F5E9;border-color:#2E7D32;color:#1B5E20;font-weight:700}
  .opt.ko{background:#FFEBEE;border-color:#C62828;color:#B71C1C}
  audio{width:100%;margin-top:8px;height:38px}
  .muted{color:var(--muted);font-size:13px;text-align:center;padding:14px}
  .corr-item{border-left:3px solid var(--red);background:#FAF8F7;padding:8px 10px;border-radius:8px;margin-top:7px;font-size:13px}
  .cart-wrap{background:#fff;border:1px solid var(--bd);border-radius:14px;padding:10px;text-align:center;margin-bottom:10px}
  .cart-img{width:100%;max-width:460px;border-radius:12px;border:1px solid var(--bd);display:block;margin:0 auto;cursor:pointer;-webkit-touch-callout:default}
  .tap-hint{display:inline-block;margin-top:8px;padding:6px 12px;border-radius:99px;background:#FCE8EC;color:#BA0A30;font-size:12.5px;font-weight:800;cursor:pointer;border:1px solid #F3C4CE}
  .color-drawer{display:none;margin-top:10px;padding:10px;background:#FAF8F7;border:1px solid var(--bd);border-radius:12px;text-align:left}
  .color-drawer.open{display:block}
  .color-grid{display:flex;flex-wrap:wrap;gap:6px;margin-top:7px}
  .stile-chip{border:1.5px solid var(--bd);background:#FFFFFF;color:#333;padding:6px 10px;border-radius:99px;font-size:11.5px;font-weight:700;cursor:pointer;display:inline-flex;align-items:center;gap:5px}
  .stile-chip.active{border-color:var(--red);background:var(--acc);color:var(--red)}
  .dot{width:11px;height:11px;border-radius:50%;display:inline-block;border:1px solid rgba(0,0,0,0.2)}
  .pager{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;background:#fff;border:1px solid var(--bd);border-radius:11px;padding:7px 10px;font-size:12.5px;font-weight:700;color:var(--navy)}
  .modal-bg{display:none;position:fixed;inset:0;background:rgba(0,0,0,0.58);z-index:50;align-items:flex-end;justify-content:center;padding:12px}
  .modal-bg.open{display:flex}
  .sheet{background:#fff;border-radius:16px;padding:14px;max-width:420px;width:100%;box-shadow:0 12px 30px rgba(0,0,0,0.2)}
  .sheet-title{font-weight:800;font-size:14.5px;color:var(--navy);margin-bottom:10px;display:flex;justify-content:space-between;align-items:center}
  .sheet-btn{width:100%;text-align:left;padding:11px 12px;border:1px solid var(--bd);background:#FAF8F7;border-radius:10px;font-size:13.5px;font-weight:700;margin-bottom:7px;cursor:pointer;display:flex;align-items:center;gap:9px;color:#222;text-decoration:none}
  .sheet-btn:hover{background:#FCE8EC;border-color:#F3C4CE}
</style>
</head>
<body>
  <div class="tabs">
    <button class="tab active" onclick="apriTab('cards', this)">🃏 Cards</button>
    <button class="tab" onclick="apriTab('grafia', this)">✍️ Grafîa</button>
    <button class="tab" onclick="apriTab('audio', this)">🎧 Ascolta</button>
    <button class="tab" onclick="apriTab('quiz', this)">🎯 Quiz</button>
  </div>

  <!-- CARDS (1 sola alla volta direttamente come immagine) -->
  <div id="p-cards" class="panel active">
    <input id="q-cards" type="search" placeholder="Cerca una frase (es. gatto, belìn, mare...)" oninput="cercaFrasiConRitardo()">
    <div id="pager-cards" class="pager" style="display:none">
      <button class="btn sec mini" onclick="sfogliaFrase(-1)">◀ Prec</button>
      <span id="pager-lbl">1 / 1</span>
      <button class="btn sec mini" onclick="sfogliaFrase(1)">Succ ▶</button>
    </div>
    <div id="frase-wrap" class="cart-wrap">
      <div class="muted" id="frase-loading">Preparazione card...</div>
      <img id="img-frase" class="cart-img" style="display:none" alt="Card genovese" onclick="apriMenuAzioni()" oncontextmenu="event.preventDefault();apriMenuAzioni();return false;">
      <div id="tap-hint" class="tap-hint" style="display:none" onclick="apriMenuAzioni()">👆 Tocca l'immagine per scaricare e condividere</div>
      <div id="frase-meta" class="meta"></div>
      <div class="row-act">
        <button class="btn mini" onclick="fraseCasuale()">🎲 Cambia frase</button>
        <button class="btn navy mini" onclick="cambiaStileRandom()">✨ Cambia stile</button>
        <button class="btn sec mini" onclick="toggleColorDrawer()">🎨 Cambia colori</button>
      </div>
      <div id="color-drawer" class="color-drawer">
        <div style="display:flex;justify-content:space-between;align-items:center">
          <b style="font-size:12.5px;color:var(--navy)">Scegli colori e ispirazioni liguri:</b>
          <button class="btn mini" onclick="coloreCasuale()">🎲 A caso</button>
        </div>
        <div class="color-grid" id="stili-bar"></div>
      </div>
    </div>
  </div>

  <!-- CONTROLLORE GRAFIA -->
  <div id="p-grafia" class="panel">
    <div class="card">
      <div style="font-weight:700;font-size:15px;color:var(--red);margin-bottom:4px">Controllore Grafîa Ofiçiâ</div>
      <div style="font-size:12.5px;color:#555;margin-bottom:10px">Incolla un testo, una frase o una poesia in genovese (max 1500 caratteri): controlliamo accenti, <code>np/nb</code>, <code>-o</code> finale, doppie e lessico ufficiale.</div>
      <textarea id="txt-grafia" maxlength="1500" placeholder="Es: Ancheu son andetu a Zena con me bambin..."></textarea>
      <div style="display:flex;gap:8px">
        <button id="btn-ctrl" class="btn" onclick="controllaGrafia()">🔍 Controlla Grafîa</button>
        <button class="btn sec" onclick="document.getElementById('txt-grafia').value='';document.getElementById('res-grafia').innerHTML=''">Pulisci</button>
      </div>
    </div>
    <div id="res-grafia"></div>
  </div>

  <!-- ASCOLTA AUDIO -->
  <div id="p-audio" class="panel">
    <div class="card" style="text-align:center">
      <div style="font-weight:700;font-size:14.5px;margin-bottom:6px">Voci reali in Zenéize</div>
      <div style="font-size:12.5px;color:#666;margin-bottom:10px">Premi il bottone per ascoltare una registrazione d'archivio a caso e leggere il testo in Grafîa Ofiçiâ con la traduzione.</div>
      <button id="btn-audio-rnd" class="btn" onclick="ascoltaACaso()">🎲 Ascolta audio a caso</button>
    </div>
    <div id="box-audio-rnd"></div>
  </div>

  <!-- QUIZ -->
  <div id="p-quiz" class="panel">
    <div id="quiz-box"><div class="muted">Preparazione quiz...</div></div>
  </div>

  <!-- SHEET CONDIVISIONE / DOWNLOAD -->
  <div id="modal-azioni" class="modal-bg" onclick="if(event.target===this)chiudiMenuAzioni()">
    <div class="sheet">
      <div class="sheet-title">
        <span>Card teIGa</span>
        <button class="btn sec mini" onclick="chiudiMenuAzioni()">✕</button>
      </div>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();condividiSistema()">📤 Condividi immagine (WhatsApp, Facebook, Mail, ecc.)</button>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();scaricaCartolina()">💾 Scarica immagine PNG</button>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();apriWhatsApp()">💬 Invia frase su WhatsApp</button>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();apriFacebook()">📘 Condividi su Facebook</button>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();apriEmail()">✉️ Invia per Email</button>
      <button class="sheet-btn" onclick="chiudiMenuAzioni();copiaFraseCorrente()">📋 Copia testo della frase</button>
    </div>
  </div>

<script>
let timerFrasi = null, audioLoaded = false, quizLoaded = false;
let fraseCorrente = null, risultatiRicerca = [], idxRicerca = 0;
let cartDataUrl = "", cartText = "";
let colorIdx = 0, fontIdx = 0, layoutIdx = 0, decoIdx = 0, scaleIdx = 0;

// 29 temi colore (7 rinominati + 12 richiesti + 5 colori inventati + 5 localita liguri)
const COLORI = [
  // 7 rinominati
  { nome:'Zêna', bg1:'#0F2942', bg2:'#1B4965', top:'#0A1D30', band:'#BA0A30', card:'#FFFFFF', border:'#BA0A30', lij:'#BA0A30', it:'#1E293B', head:'#FFFFFF', sub:'#CBD5E1', foot:'#E2E8F0', mode:'std' },
  { nome:'Mâ', bg1:'#0C2D48', bg2:'#145DA0', top:'#081E30', band:'#F4A261', card:'rgba(255,255,255,0.94)', border:'#B1D4E0', lij:'#0C2D48', it:'#1E293B', head:'#FFFFFF', sub:'#B1D4E0', foot:'#E2E8F0', mode:'std' },
  { nome:'Lavàgna', bg1:'#1F262A', bg2:'#2D363B', top:'#14191C', band:'#D4AF37', card:'#262E33', border:'#D4AF37', lij:'#F5D76E', it:'#F1F5F9', head:'#F5D76E', sub:'#CBD5E1', foot:'#CBD5E1', mode:'std' },
  { nome:'Pergamena', bg1:'#F8F0DF', bg2:'#EBDCBE', top:'#6B2D26', band:'#B5894C', card:'#FCF8EE', border:'#C4A46B', lij:'#7A1C24', it:'#3B2F2F', head:'#FFF8EB', sub:'#F2DFC1', foot:'#5C473C', mode:'std' },
  { nome:'Pesto', bg1:'#244C35', bg2:'#3A6B4C', top:'#1A3827', band:'#E9C46A', card:'#F8FBF8', border:'#A7C9B2', lij:'#244C35', it:'#1E293B', head:'#FFFFFF', sub:'#D8EFE0', foot:'#E2EFE7', mode:'std' },
  { nome:'Boccadasse', bg1:'#FF9A76', bg2:'#BA0A30', top:'#5E1742', band:'#FFD166', card:'rgba(255,255,255,0.93)', border:'#FFD166', lij:'#8B0A30', it:'#1E293B', head:'#FFFFFF', sub:'#FFE5D9', foot:'#FFF1EC', mode:'std' },
  { nome:'Oro', bg1:'#0D0F14', bg2:'#1A1E29', top:'#11141B', band:'#E5C158', card:'#151922', border:'#E5C158', lij:'#F3D27A', it:'#E2E8F0', head:'#F3D27A', sub:'#94A3B8', foot:'#CBD5E1', mode:'std' },

  // 12 specifici richiesti
  { nome:'Genoa', bg1:'#BA0A30', bg2:'#0A2240', top:'#0A2240', band:'#BA0A30', card:'rgba(255,255,255,0.94)', border:'#D4AF37', lij:'#BA0A30', it:'#0A2240', head:'#FFFFFF', sub:'#FCE8EC', foot:'#FFFFFF', mode:'split_v' },
  { nome:'Doria', bg1:'#0052A5', bg2:'#003B7A', top:'#003366', band:'#FFFFFF', card:'rgba(255,255,255,0.95)', border:'#0052A5', lij:'#0052A5', it:'#111827', head:'#FFFFFF', sub:'#DBEAFE', foot:'#FFFFFF', mode:'blucerchiato' },
  { nome:'Entella', bg1:'#FFFFFF', bg2:'#5BC2E7', top:'#0077C8', band:'#5BC2E7', card:'rgba(255,255,255,0.95)', border:'#0077C8', lij:'#0077C8', it:'#1E293B', head:'#FFFFFF', sub:'#E0F4FF', foot:'#0F2942', mode:'stripes_v' },
  { nome:'Spézza', bg1:'#FFFFFF', bg2:'#141414', top:'#141414', band:'#FFFFFF', card:'rgba(255,255,255,0.96)', border:'#141414', lij:'#141414', it:'#333333', head:'#FFFFFF', sub:'#D1D5DB', foot:'#F3F4F6', mode:'split_v' },
  { nome:'Sann-a', bg1:'#C8102E', bg2:'#FFFFFF', top:'#C8102E', band:'#FFFFFF', card:'rgba(255,255,255,0.95)', border:'#C8102E', lij:'#C8102E', it:'#1E293B', head:'#FFFFFF', sub:'#FFE4E6', foot:'#7F1D1D', mode:'croce' },
  { nome:'Finâ', bg1:'#C8102E', bg2:'#F7C600', top:'#9E0B22', band:'#F7C600', card:'rgba(255,255,255,0.94)', border:'#C8102E', lij:'#A80820', it:'#1E293B', head:'#F7C600', sub:'#FFF3C4', foot:'#1E293B', mode:'split_h' },
  { nome:'5 Terre', bg1:'#2E6F40', bg2:'#4EA8DE', top:'#7F4F24', band:'#4EA8DE', card:'rgba(255,255,255,0.94)', border:'#7F4F24', lij:'#2E6F40', it:'#432818', head:'#FFFFFF', sub:'#E8F5E9', foot:'#FFFFFF', mode:'tricolor' },
  { nome:'Portofino', bg1:'#1B4332', bg2:'#0B3954', top:'#0B3954', band:'#D4AF37', card:'rgba(255,255,255,0.94)', border:'#D4AF37', lij:'#1B4332', it:'#0B3954', head:'#F5D76E', sub:'#D8F3DC', foot:'#F5D76E', mode:'std' },
  { nome:'Monaco', bg1:'#C0C7CE', bg2:'#16181D', top:'#16181D', band:'#D4AF37', card:'rgba(255,255,255,0.94)', border:'#D4AF37', lij:'#16181D', it:'#334155', head:'#D4AF37', sub:'#E2E8F0', foot:'#F8FAFC', mode:'std' },
  { nome:'Colìnn-e', bg1:'#A3D977', bg2:'#2D5A27', top:'#2D5A27', band:'#FAF3DD', card:'#FAF3DD', border:'#2D5A27', lij:'#2D5A27', it:'#3E2723', head:'#FAF3DD', sub:'#E9F5DB', foot:'#FAF3DD', mode:'std' },
  { nome:'Turchinétto', bg1:'#129490', bg2:'#2B303A', top:'#2B303A', band:'#129490', card:'rgba(255,255,255,0.95)', border:'#129490', lij:'#0E7370', it:'#2B303A', head:'#FFFFFF', sub:'#CCFBF1', foot:'#E2E8F0', mode:'std' },
  { nome:'Fugàssa', bg1:'#F7C948', bg2:'#E88D2A', top:'#B5651D', band:'#D49B27', card:'#FFFDF5', border:'#D49B27', lij:'#9C4A1A', it:'#4A2C11', head:'#FFF8E1', sub:'#FDE68A', foot:'#4A2C11', mode:'std' },

  // 5 altri colori inventati
  { nome:'Tramónto', bg1:'#FF6B35', bg2:'#F7931E', top:'#9A3412', band:'#FDE047', card:'#FFF8F0', border:'#EA580C', lij:'#C2410C', it:'#292524', head:'#FFFFFF', sub:'#FFEDD5', foot:'#FFFFFF', mode:'std' },
  { nome:'Rêuza', bg1:'#F4ACB7', bg2:'#D8839B', top:'#8C2F4D', band:'#FFD6E0', card:'#FFF8FA', border:'#C95D7E', lij:'#8C2F4D', it:'#3D2631', head:'#FFFFFF', sub:'#FFE4EC', foot:'#5C2338', mode:'std' },
  { nome:'Buganvìllea', bg1:'#C9184A', bg2:'#FF4D6D', top:'#800F2F', band:'#FFCCD5', card:'#FFF5F7', border:'#C9184A', lij:'#A4133C', it:'#2B1B22', head:'#FFFFFF', sub:'#FFE5EC', foot:'#FFFFFF', mode:'std' },
  { nome:'Petròlio', bg1:'#005F73', bg2:'#0A9396', top:'#003844', band:'#94D2BD', card:'#F8FAFC', border:'#0A9396', lij:'#005F73', it:'#1E293B', head:'#FFFFFF', sub:'#CAEEF0', foot:'#E2E8F0', mode:'std' },
  { nome:'Òcra', bg1:'#CC8B14', bg2:'#8C4A1C', top:'#5C2D0C', band:'#E9C46A', card:'#FDF6E3', border:'#B87314', lij:'#7C3E0B', it:'#3B2714', head:'#FDF6E3', sub:'#F5DFA8', foot:'#FDF6E3', mode:'std' },

  // 5 località liguri (Ponente & Levante)
  { nome:'Sànrémmo', bg1:'#0077B6', bg2:'#E63946', top:'#023E8A', band:'#F1FAEE', card:'rgba(255,255,255,0.95)', border:'#E63946', lij:'#023E8A', it:'#1D3557', head:'#FFFFFF', sub:'#CAF0F8', foot:'#FFFFFF', mode:'std' },
  { nome:'Arbénga', bg1:'#9B2226', bg2:'#386641', top:'#6B1D1D', band:'#DDA15E', card:'#FAF3E0', border:'#9B2226', lij:'#7F1D1D', it:'#283618', head:'#FAF3E0', sub:'#FDE8D7', foot:'#FAF3E0', mode:'std' },
  { nome:'Camóggi', bg1:'#023E8A', bg2:'#FB8500', top:'#03045E', band:'#FFB703', card:'rgba(255,255,255,0.94)', border:'#FFB703', lij:'#023E8A', it:'#1E293B', head:'#FFB703', sub:'#CAF0F8', foot:'#FFFFFF', mode:'std' },
  { nome:'Portovénere', bg1:'#1B1B1E', bg2:'#219EBC', top:'#111113', band:'#E09F3E', card:'#1D2228', border:'#E09F3E', lij:'#F4C95D', it:'#F1F5F9', head:'#F4C95D', sub:'#B8E4F0', foot:'#F1F5F9', mode:'std' },
  { nome:'Sèstri', bg1:'#48CAE4', bg2:'#03045E', top:'#023E8A', band:'#F4E4C1', card:'rgba(255,255,255,0.94)', border:'#0096C7', lij:'#023E8A', it:'#1E293B', head:'#FFFFFF', sub:'#E0FBFC', foot:'#F4E4C1', mode:'std' }
];

const FONTS = [
  { nome:'Moderno', lijStyle:'800', itStyle:'500', family:'system-ui, -apple-system, Segoe UI, Roboto, sans-serif' },
  { nome:'Classico', lijStyle:'700', itStyle:'italic 400', family:'Georgia, "Times New Roman", serif' },
  { nome:'Calligrafico', lijStyle:'italic 700', itStyle:'500', family:'Georgia, "Palatino Linotype", serif' },
  { nome:'Geometrico', lijStyle:'800', itStyle:'500', family:'"Trebuchet MS", Verdana, sans-serif' },
  { nome:'Editoriale', lijStyle:'700', itStyle:'400', family:'"Courier New", Courier, monospace' }
];
const LAYOUTS = ['box_round', 'box_double', 'pill_top', 'minimal_open'];
const DECOS = ['none', 'mare', 'foglie', 'cornice', 'stelle', 'virgolette'];
const SCALES = [1.0, 1.12, 0.90];

function esc(s){return (s||'').replace(/[&<>"']/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));}

function capFirst(s){
  s = (s || '').trim();
  if(!s) return '';
  return s.replace(/^([«"'(\s]*)([a-zàèéìòóùîâêôûæ])/, (_, p, c) => p + c.toUpperCase());
}

function apriTab(id, el){
  document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  document.querySelectorAll('.panel').forEach(p=>p.classList.remove('active'));
  el.classList.add('active');
  document.getElementById('p-'+id).classList.add('active');
  if(id==='audio' && !audioLoaded) { audioLoaded = true; }
  if(id==='quiz' && !quizLoaded) caricaQuiz();
}

function toggleColorDrawer(){
  document.getElementById('color-drawer').classList.toggle('open');
}

function renderColorButtons(){
  const bar = document.getElementById('stili-bar');
  bar.innerHTML = COLORI.map((c, i)=>`<button class="stile-chip ${i===colorIdx?'active':''}" onclick="selezionaColore(${i})"><span class="dot" style="background:linear-gradient(135deg,${c.bg1},${c.band})"></span>${esc(c.nome)}</button>`).join('');
}

function selezionaColore(i){
  colorIdx = i;
  renderColorButtons();
  disegnaCardCorrente();
}

function coloreCasuale(){
  if(COLORI.length > 1){
    let nxt = colorIdx;
    while(nxt === colorIdx) nxt = Math.floor(Math.random() * COLORI.length);
    colorIdx = nxt;
  }
  renderColorButtons();
  disegnaCardCorrente();
}

function cambiaStileRandom(){
  fontIdx = Math.floor(Math.random() * FONTS.length);
  layoutIdx = Math.floor(Math.random() * LAYOUTS.length);
  decoIdx = Math.floor(Math.random() * DECOS.length);
  scaleIdx = Math.floor(Math.random() * SCALES.length);
  disegnaCardCorrente();
}

function cercaFrasiConRitardo(){
  clearTimeout(timerFrasi);
  timerFrasi = setTimeout(()=>cercaFrasi(), 320);
}

async function caricaFraseIniziale(){
  colorIdx = Math.floor(Math.random() * COLORI.length);
  fontIdx = Math.floor(Math.random() * FONTS.length);
  decoIdx = Math.floor(Math.random() * DECOS.length);
  renderColorButtons();
  try{
    const r = await fetch('/api/scopri/metafore?offset=0&limit=1');
    const d = await r.json();
    fraseCorrente = d.giorno || (d.items && d.items[0]) || null;
    if(fraseCorrente) mostraFraseCorrente('Frase del giorno');
    else document.getElementById('frase-loading').textContent = 'Nessuna frase disponibile.';
  }catch(e){
    document.getElementById('frase-loading').textContent = 'Errore di connessione al server.';
  }
}

async function fraseCasuale(){
  const q = document.getElementById('q-cards').value.trim();
  try{
    const r = await fetch(`/api/scopri/metafore?q=${encodeURIComponent(q)}&rnd=1&limit=1`);
    const d = await r.json();
    if(d.items && d.items.length){
      fraseCorrente = d.items[0];
      mostraFraseCorrente(q ? 'Card casuale trovata' : 'Card casuale');
    }
  }catch(e){}
}

async function cercaFrasi(){
  const q = document.getElementById('q-cards').value.trim();
  const pager = document.getElementById('pager-cards');
  if(!q){
    pager.style.display = 'none';
    risultatiRicerca = [];
    caricaFraseIniziale();
    return;
  }
  try{
    const r = await fetch(`/api/scopri/metafore?q=${encodeURIComponent(q)}&offset=0&limit=60`);
    const d = await r.json();
    risultatiRicerca = d.items || [];
    idxRicerca = 0;
    if(!risultatiRicerca.length){
      pager.style.display = 'none';
      document.getElementById('img-frase').style.display = 'none';
      document.getElementById('tap-hint').style.display = 'none';
      document.getElementById('frase-loading').style.display = 'block';
      document.getElementById('frase-loading').textContent = 'Nessuna frase trovata.';
      document.getElementById('frase-meta').textContent = '';
      return;
    }
    pager.style.display = 'flex';
    document.getElementById('pager-lbl').textContent = `1 / ${risultatiRicerca.length}`;
    fraseCorrente = risultatiRicerca[0];
    mostraFraseCorrente('Risultato ricerca');
  }catch(e){}
}

function sfogliaFrase(delta){
  if(!risultatiRicerca.length) return;
  idxRicerca = (idxRicerca + delta + risultatiRicerca.length) % risultatiRicerca.length;
  document.getElementById('pager-lbl').textContent = `${idxRicerca + 1} / ${risultatiRicerca.length}`;
  fraseCorrente = risultatiRicerca[idxRicerca];
  mostraFraseCorrente('Risultato ricerca');
}

function mostraFraseCorrente(prefisso){
  if(!fraseCorrente) return;
  document.getElementById('frase-loading').style.display = 'none';
  document.getElementById('img-frase').style.display = 'block';
  document.getElementById('tap-hint').style.display = 'inline-block';
  const tit = fraseCorrente.titolo ? ` · ${fraseCorrente.titolo}` : '';
  const cNome = (COLORI[colorIdx] || COLORI[0]).nome;
  const fNome = (FONTS[fontIdx] || FONTS[0]).nome;
  document.getElementById('frase-meta').textContent = `${prefisso}${tit} · ${cNome} (${fNome})`;
  disegnaCardCorrente();
}

function wrapLines(ctx, text, maxW){
  const words = (text || '').split(/\s+/);
  const lines = [];
  let line = '';
  for(const w of words){
    const test = line ? line + ' ' + w : w;
    if(ctx.measureText(test).width > maxW && line){ lines.push(line); line = w; }
    else line = test;
  }
  if(line) lines.push(line);
  return lines;
}

function disegnaCardCorrente(){
  if(!fraseCorrente) return;
  const st = COLORI[colorIdx] || COLORI[0];
  const fn = FONTS[fontIdx] || FONTS[0];
  const lay = LAYOUTS[layoutIdx % LAYOUTS.length];
  const dec = DECOS[decoIdx % DECOS.length];
  const sc = SCALES[scaleIdx % SCALES.length];

  const lijClean = capFirst(fraseCorrente.lij);
  const itClean = capFirst(fraseCorrente.it);

  const cv = document.createElement('canvas');
  cv.width = 1080; cv.height = 1080;
  const ctx = cv.getContext('2d');

  // 1) Sfondo in base alla modalità del tema colore
  if(st.mode === 'split_v'){
    ctx.fillStyle = st.bg1; ctx.fillRect(0, 0, 540, 1080);
    ctx.fillStyle = st.bg2; ctx.fillRect(540, 0, 540, 1080);
  } else if(st.mode === 'split_h'){
    ctx.fillStyle = st.bg1; ctx.fillRect(0, 0, 1080, 540);
    ctx.fillStyle = st.bg2; ctx.fillRect(0, 540, 1080, 540);
  } else if(st.mode === 'stripes_v'){
    for(let x=0; x<1080; x+=135){
      ctx.fillStyle = ((x/135)%2===0) ? st.bg1 : st.bg2;
      ctx.fillRect(x, 0, 135, 1080);
    }
  } else if(st.mode === 'tricolor'){
    ctx.fillStyle = st.bg1; ctx.fillRect(0, 0, 360, 1080);
    ctx.fillStyle = st.bg2; ctx.fillRect(360, 0, 360, 1080);
    ctx.fillStyle = st.top; ctx.fillRect(720, 0, 360, 1080);
  } else if(st.mode === 'blucerchiato'){
    ctx.fillStyle = st.bg1; ctx.fillRect(0, 0, 1080, 1080);
    ctx.fillStyle = '#FFFFFF'; ctx.fillRect(0, 450, 1080, 180);
    ctx.fillStyle = '#CE1126'; ctx.fillRect(0, 485, 1080, 44);
    ctx.fillStyle = '#111111'; ctx.fillRect(0, 529, 1080, 26);
    ctx.fillStyle = '#CE1126'; ctx.fillRect(0, 555, 1080, 44);
  } else {
    const grad = ctx.createLinearGradient(0, 0, 1080, 1080);
    grad.addColorStop(0, st.bg1);
    grad.addColorStop(1, st.bg2);
    ctx.fillStyle = grad;
    ctx.fillRect(0, 0, 1080, 1080);
  }

  if(st.mode === 'croce'){
    ctx.save();
    ctx.fillStyle = 'rgba(200, 16, 46, 0.22)';
    ctx.fillRect(465, 0, 150, 1080);
    ctx.fillRect(0, 465, 1080, 150);
    ctx.restore();
  }

  // 2) Decorazioni extra random
  ctx.save();
  if(dec === 'mare'){
    ctx.strokeStyle = 'rgba(255,255,255,0.16)';
    ctx.lineWidth = 6;
    for(let y=830; y<=1030; y+=46){
      ctx.beginPath();
      for(let x=0; x<=1080; x+=60){
        const yy = y + Math.sin(x * 0.015 + y) * 14;
        if(x===0) ctx.moveTo(x, yy); else ctx.lineTo(x, yy);
      }
      ctx.stroke();
    }
    ctx.fillStyle = 'rgba(255,255,255,0.16)';
    ctx.fillRect(920, 770, 38, 170);
    ctx.fillRect(910, 755, 58, 18);
    ctx.fillRect(927, 715, 24, 42);
    ctx.beginPath(); ctx.moveTo(923, 715); ctx.lineTo(955, 715); ctx.lineTo(939, 690); ctx.closePath(); ctx.fill();
  } else if(dec === 'foglie'){
    ctx.fillStyle = 'rgba(255,255,255,0.10)';
    for(let i=0;i<7;i++){
      ctx.beginPath(); ctx.ellipse(120 + i*150, 995 - (i%2)*24, 48, 20, (i%2?0.4:-0.4), 0, Math.PI*2); ctx.fill();
    }
  } else if(dec === 'cornice'){
    ctx.strokeStyle = st.band;
    ctx.globalAlpha = 0.55;
    ctx.lineWidth = 5;
    ctx.strokeRect(26, 26, 1028, 1028);
  } else if(dec === 'stelle'){
    ctx.fillStyle = 'rgba(255,255,255,0.16)';
    const pts = [[120,220],[960,240],[140,860],[940,890],[540,185],[240,980],[840,980]];
    for(const [px,py] of pts){
      ctx.beginPath(); ctx.arc(px, py, 8, 0, Math.PI*2); ctx.fill();
    }
  } else if(dec === 'virgolette'){
    ctx.fillStyle = st.band;
    ctx.globalAlpha = 0.18;
    ctx.font = '800 220px Georgia, serif';
    ctx.textAlign = 'left';
    ctx.fillText('«', 84, 380);
    ctx.textAlign = 'right';
    ctx.fillText('»', 996, 930);
  }
  ctx.restore();

  // 3) Header (fascia intera o pillola in base al layout)
  ctx.textAlign = 'center';
  if(lay === 'pill_top'){
    ctx.fillStyle = st.top;
    ctx.beginPath();
    ctx.roundRect(240, 38, 600, 92, 46);
    ctx.fill();
    ctx.strokeStyle = st.band; ctx.lineWidth = 4; ctx.stroke();
    ctx.fillStyle = st.head;
    ctx.font = `800 40px ${fn.family}`;
    ctx.fillText('teIGa  ·  ZENÉIZE', 540, 98);
  } else {
    ctx.fillStyle = st.top;
    ctx.fillRect(0, 0, 1080, 146);
    ctx.fillStyle = st.band;
    ctx.fillRect(0, 146, 1080, 12);
    ctx.fillStyle = st.head;
    ctx.font = `800 50px ${fn.family}`;
    ctx.fillText('teIGa  ·  ZENÉIZE', 540, 80);
    ctx.fillStyle = st.sub;
    ctx.font = `600 22px ${fn.family}`;
    ctx.fillText('CARD IN GRAFÎA OFIÇIÂ', 540, 118);
  }

  // 4) Card interna (sempre leggibile, con stile variabile per lay)
  const rad = (lay === 'box_double') ? 10 : 32;
  ctx.fillStyle = st.card;
  ctx.strokeStyle = st.border;
  ctx.lineWidth = (lay === 'minimal_open') ? 3 : 6;
  ctx.beginPath();
  ctx.roundRect(66, 198, 948, 766, rad);
  ctx.fill();
  ctx.stroke();

  if(lay === 'box_double'){
    ctx.save();
    ctx.strokeStyle = st.band;
    ctx.lineWidth = 2.5;
    ctx.strokeRect(86, 218, 908, 726);
    ctx.restore();
  }

  // 5) Testi con font e dimensione variabili + iniziale maiuscola garantita
  let baseLij = lijClean.length > 95 ? 38 : (lijClean.length > 48 ? 46 : 54);
  let baseIt = itClean.length > 110 ? 31 : 37;
  const lijSize = Math.round(baseLij * sc);
  const itSize = Math.round(baseIt * sc);

  ctx.font = `${fn.lijStyle} ${lijSize}px ${fn.family}`;
  const lijLines = wrapLines(ctx, `«${lijClean}»`, 820);
  ctx.font = `${fn.itStyle} ${itSize}px ${fn.family}`;
  const itLines = wrapLines(ctx, itClean, 820);

  const hTot = lijLines.length * (lijSize * 1.28) + 60 + itLines.length * (itSize * 1.32);
  let y = 198 + Math.max(88, (766 - hTot) / 2) + lijSize * 0.7;

  ctx.fillStyle = st.lij;
  ctx.font = `${fn.lijStyle} ${lijSize}px ${fn.family}`;
  for(const ln of lijLines){
    ctx.fillText(ln, 540, y);
    y += lijSize * 1.28;
  }

  ctx.fillStyle = st.band;
  ctx.globalAlpha = 0.6;
  ctx.fillRect(420, y + 6, 240, 4);
  ctx.globalAlpha = 1.0;
  y += 56;

  ctx.fillStyle = st.it;
  ctx.font = `${fn.itStyle} ${itSize}px ${fn.family}`;
  for(const ln of itLines){
    ctx.fillText(ln, 540, y);
    y += itSize * 1.32;
  }

  // Footer elegante
  ctx.fillStyle = st.foot;
  ctx.font = `700 23px ${fn.family}`;
  ctx.fillText('teIGa - scarica l'app', 540, 1028);

  cartDataUrl = cv.toDataURL('image/png');
  cartText = `«${lijClean}» — ${itClean} (teIGa)`;
  document.getElementById('img-frase').src = cartDataUrl;
  const tit = fraseCorrente.titolo ? ` · ${fraseCorrente.titolo}` : '';
  document.getElementById('frase-meta').textContent = `${st.nome} · ${fn.nome}${tit}`;
}

function apriMenuAzioni(){
  if(!cartDataUrl) return;
  document.getElementById('modal-azioni').classList.add('open');
}
function chiudiMenuAzioni(){
  document.getElementById('modal-azioni').classList.remove('open');
}

async function creaUrlPngServer(){
  const r = await fetch('/api/scopri/cartolina_tmp', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({png_base64: cartDataUrl})
  });
  const d = await r.json();
  if(!r.ok || !d.url) throw new Error('Errore salvataggio');
  return window.location.origin + d.url;
}

async function scaricaCartolina(){
  if(!cartDataUrl) return;
  if(window.TigBridge && window.TigBridge.postMessage){
    try{
      const urlPng = await creaUrlPngServer();
      window.TigBridge.postMessage(JSON.stringify({azione:'scarica', url:urlPng, testo:cartText}));
      return;
    }catch(e){}
  }
  try{
    const blob = await (await fetch(cartDataUrl)).blob();
    const urlObj = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = urlObj;
    a.download = 'card_tigpiu.png';
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(()=>URL.revokeObjectURL(urlObj), 4000);
  }catch(e){
    try{
      const urlPng = await creaUrlPngServer();
      window.open(urlPng, '_blank');
    }catch(_){
      alert("Impossibile avviare il download su questo dispositivo.");
    }
  }
}

async function condividiSistema(){
  if(!cartDataUrl) return;
  if(window.TigBridge && window.TigBridge.postMessage){
    window.TigBridge.postMessage(JSON.stringify({azione:'condividi_png', b64:cartDataUrl, testo:cartText}));
    return;
  }
  try{
    if(navigator.share){
      const blob = await (await fetch(cartDataUrl)).blob();
      const file = new File([blob], 'card_tigpiu.png', {type: 'image/png'});
      if(navigator.canShare && navigator.canShare({files: [file]})){
        await navigator.share({files: [file], title: 'teIGa Zenéize', text: cartText});
        return;
      }
      await navigator.share({title: 'teIGa Zenéize', text: cartText});
      return;
    }
  }catch(e){}
  apriWhatsApp();
}

function apriUrlEsterno(u){
  if(window.TigBridge && window.TigBridge.postMessage){
    window.TigBridge.postMessage(JSON.stringify({azione:'apri_url', url:u}));
    return;
  }
  window.open(u, '_blank');
}

function apriWhatsApp(){
  apriUrlEsterno('https://wa.me/?text=' + encodeURIComponent(cartText));
}
function apriFacebook(){
  apriUrlEsterno('https://www.facebook.com/sharer/sharer.php?u=' + encodeURIComponent('https://teiga-srv.duckdns.org/scopri') + '&quote=' + encodeURIComponent(cartText));
}
function apriEmail(){
  apriUrlEsterno('mailto:?subject=' + encodeURIComponent('Frase in Zenéize da teIGa') + '&body=' + encodeURIComponent(cartText));
}

function copiaTestoSemplice(txt, btn){
  if(navigator.clipboard && navigator.clipboard.writeText){
    navigator.clipboard.writeText(txt).then(()=>{
      if(btn){ const old = btn.textContent; btn.textContent = "✓ Copiato!"; setTimeout(()=>btn.textContent=old, 1400); }
    }).catch(()=>prompt("Copia il testo:", txt));
  } else {
    prompt("Copia il testo:", txt);
  }
}

function copiaFraseCorrente(){
  if(!cartText) return;
  copiaTestoSemplice(cartText, null);
}

async function controllaGrafia(){
  const txt = document.getElementById('txt-grafia').value.trim();
  if(!txt){ alert("Inserisci prima un testo in genovese."); return; }
  const btn = document.getElementById('btn-ctrl');
  const resBox = document.getElementById('res-grafia');
  btn.disabled = true; btn.textContent = "Controllo in corso...";
  resBox.innerHTML = '<div class="muted">Analisi in Grafîa Ofiçiâ...</div>';
  try{
    const r = await fetch('/api/scopri/controlla_grafia', {
      method: 'POST',
      headers: {'Content-Type':'application/json'},
      body: JSON.stringify({testo: txt})
    });
    const d = await r.json();
    if(!r.ok) throw new Error(d.detail || "Errore controllo");
    let html = `<div class="card day">
      <span class="badge">Testo in Grafîa Ofiçiâ</span>
      <div class="lij" id="txt-ok-out" style="color:#1E293B;font-size:15.5px">${esc(d.testo_corretto).replace(/\n/g,'<br>')}</div>
      <div class="meta">${esc(d.giudizio)}</div>
      <div class="row-act" style="justify-content:flex-start"><button class="btn mini" onclick="copiaTestoSemplice(document.getElementById('txt-ok-out').innerText, this)">📋 Copia testo corretto</button></div>
    </div>`;
    if(d.correzioni && d.correzioni.length){
      html += `<div class="card"><b style="font-size:14px;color:var(--navy)">Dettaglio correzioni (${d.correzioni.length})</b>`
        + d.correzioni.map(c=>`<div class="corr-item"><span style="text-decoration:line-through;color:#888">${esc(c.errata)}</span> → <b style="color:var(--red)">${esc(c.corretta)}</b><div style="color:#555;font-size:12px;margin-top:2px">${esc(c.motivo)}</div></div>`).join('')
        + `</div>`;
    }
    resBox.innerHTML = html;
  }catch(e){
    resBox.innerHTML = `<div class="card" style="color:var(--red)">${esc(e.message || 'Errore durante il controllo.')}</div>`;
  }finally{
    btn.disabled = false; btn.textContent = "🔍 Controlla Grafîa";
  }
}

let ultimoAudioPath = "";
async function ascoltaACaso(){
  const btn = document.getElementById('btn-audio-rnd');
  const box = document.getElementById('box-audio-rnd');
  btn.disabled = true; btn.textContent = "Caricamento audio...";
  box.innerHTML = '<div class="muted">Preparazione audio e testo...</div>';
  try{
    const r = await fetch(`/api/scopri/audio_random?escludi=${encodeURIComponent(ultimoAudioPath)}`);
    const d = await r.json();
    if(!r.ok) throw new Error(d.detail || "Errore audio");
    ultimoAudioPath = d.path || "";
    box.innerHTML = `
      <div class="card">
        <span class="badge">${esc(d.categoria)}</span>
        <audio controls autoplay src="${esc(d.url)}"></audio>
      </div>
      <div class="card day">
        <span class="badge">Testo in Grafîa Ofiçiâ</span>
        <div class="lij" style="font-size:14.5px;line-height:1.5">${esc(d.lij).replace(/\n/g,'<br>')}</div>
      </div>
      <div class="card">
        <span class="badge" style="background:#EEF2F7;color:#0F2942">Traduzione in Italiano</span>
        <div class="it" style="font-size:14px;line-height:1.5">${esc(d.it).replace(/\n/g,'<br>')}</div>
      </div>`;
    btn.textContent = "🎲 Ascolta un altro audio a caso";
  }catch(e){
    box.innerHTML = `<div class="card" style="color:var(--red)">${esc(e.message || 'Errore caricamento audio.')}</div>`;
    btn.textContent = "🎲 Riprova audio a caso";
  }finally{
    btn.disabled = false;
  }
}

let qData = [], qScore = 0;
async function caricaQuiz(){
  quizLoaded = true; qScore = 0;
  document.getElementById('quiz-box').innerHTML = '<div class="muted">Caricamento nuove domande...</div>';
  try{
    const r = await fetch('/api/scopri/quiz');
    const d = await r.json();
    qData = d.domande || [];
    renderQuiz();
  }catch(e){
    document.getElementById('quiz-box').innerHTML = '<div class="muted">Errore caricamento quiz.</div>';
  }
}

function renderQuiz(){
  const box = document.getElementById('quiz-box');
  if(!qData.length){ box.innerHTML = '<div class="muted">Nessuna domanda disponibile.</div>'; return; }
  box.innerHTML = `<div class="card" style="display:flex;justify-content:space-between;align-items:center"><b>Punteggio: <span id="q-score">0</span> / ${qData.length}</b><button class="btn sec" onclick="caricaQuiz()">🔄 Nuovo quiz</button></div>`
    + qData.map((q, qi)=>`<div class="card" id="qc-${qi}"><div class="badge">Domanda ${qi+1}</div><div class="lij">${esc(q.domanda)}</div>${q.opzioni.map((op, oi)=>`<button class="opt" onclick="rispondi(${qi},${oi},this)">${esc(op)}</button>`).join('')}</div>`).join('');
}

function rispondi(qi, oi, btn){
  const card = document.getElementById('qc-'+qi);
  if(card.dataset.done) return;
  card.dataset.done = '1';
  const okIdx = qData[qi].corretta;
  const btns = card.querySelectorAll('.opt');
  btns[okIdx].classList.add('ok');
  if(oi === okIdx){ qScore++; } else { btn.classList.add('ko'); }
  document.getElementById('q-score').textContent = qScore;
}

caricaFraseIniziale();
</script>
</body>
</html>"""

# ==========================================================
# teIGa CHAT INTERNA (FASE 1: CODICE AMICO + TRADUZIONE LIVE)
# ==========================================================
_CHAT_CACHE_IT_LIJ = {
    "ciao": "ciâo",
    "buongiorno": "bongiórno",
    "buonasera": "bónn-a séia",
    "buonanotte": "bónn-a néutte",
    "grazie": "gràçie",
    "prego": "prêgo",
    "scusa": "scûza",
    "arrivederci": "a revéise",
    "a presto": "a fîto",
    "ok": "va bén",
    "va bene": "va bén",
    "sì": "scì",
    "si": "scì",
    "no": "no",
    "come stai": "comm'o ti stæ?",
    "come stai?": "comm'o ti stæ?",
    "tutto bene": "tùtto bén",
}
_CHAT_CACHE_LOCK = threading.Lock()


class RichiestaChatRegistra(BaseModel):
    nickname: str
    pin: str


class RichiestaChatLogin(BaseModel):
    codice_amico: str
    pin: str


class RichiestaChatContatto(BaseModel):
    codice_peer: str
    alias: str = ""


class RichiestaChatInvia(BaseModel):
    destinatario: str
    testo: str
    modo: str = "it_to_lij"


class RichiestaChatLetto(BaseModel):
    peer: str
    ultimo_id: int


class RichiestaChatBlocca(BaseModel):
    peer: str
    blocca: bool = True


class RichiestaChatSegnala(BaseModel):
    messaggio_id: int
    motivo: str = ""


class RichiestaChatCreaGruppo(BaseModel):
    nome: str
    membri: list[str] = []


class RichiestaChatGruppoMembro(BaseModel):
    gruppo: str
    codice_peer: str = ""
    azione: str = "aggiungi"


def _chat_secret() -> bytes:
    raw = "|".join([
        os.environ.get("CHAT_SECRET", ""),
        os.environ.get("SUPABASE_KEY", ""),
        os.environ.get("ADMIN_PIN", ""),
        os.environ.get("PROVA_PASS", ""),
    ])
    return hashlib.sha256(raw.encode("utf-8")).digest()


def _crea_chat_token(codice: str) -> str:
    exp = int(time.time()) + 30 * 86400
    payload = f"{codice}|{exp}"
    sig = hmac.new(_chat_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return base64.urlsafe_b64encode(f"{payload}|{sig}".encode("utf-8")).decode("ascii")


def _verifica_chat_token(request: Request) -> str:
    auth = (request.headers.get("Authorization") or "").strip()
    tok = auth[7:].strip() if auth.lower().startswith("bearer ") else (request.headers.get("X-Chat-Token") or "").strip()
    if not tok:
        raise HTTPException(status_code=401, detail="Accesso chat richiesto.")
    try:
        dec = base64.urlsafe_b64decode(tok.encode("ascii")).decode("utf-8")
        codice, exp_s, sig = dec.split("|", 2)
        if int(exp_s) < int(time.time()):
            raise HTTPException(status_code=401, detail="Sessione chat scaduta, accedi di nuovo.")
        att = hmac.new(_chat_secret(), f"{codice}|{exp_s}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]
        if not hmac.compare_digest(sig, att):
            raise HTTPException(status_code=401, detail="Token chat non valido.")
        return codice.strip().upper()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=401, detail="Token chat non valido.")


def _genera_codice_amico(nickname: str) -> str:
    pul = re.sub(r"[^A-Z0-9]", "", unicodedata.normalize("NFKD", nickname.upper()))
    pref = (pul[:6] if len(pul) >= 2 else "ZENA")
    for _ in range(8):
        cod = f"{pref}-{random.randint(1000, 9999)}"
        es = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(cod)}&select=id&limit=1", tabella="chat_utenti")
        if not es:
            return cod
    return f"{pref}-{secrets.token_hex(2).upper()}"


def _sembra_genovese_stentato(testo: str) -> bool:
    t = (testo or "").lower()
    if any(ch in t for ch in ("æ", "ç", "ê", "ô", "û", "ö", "î")):
        return True
    parole = re.findall(r"[a-zàèéìòóùâêîôûäöçæ]+", t)
    if not parole:
        return False
    it_hits = sum(1 for w in parole if w in _IT_SICURE)
    es_hits = sum(1 for w in parole if w in _STRANIERE_SICURE)
    zen_markers = {
        "zena", "zêna", "ancheu", "anchêu", "belin", "figgeu", "figgi", "figgio", "fìggio",
        "sun", "són", "gh'e", "l'e", "cose", "cöse", "andeto", "andæto", "steto", "stæto",
        "vegno", "vêgno", "vegni", "dixeiva", "scia", "sciâ", "bacin", "caruggi", "creuza",
        "crêuza", "fugassa", "mandilli", "ma", "mâ", "tutto", "tùtto", "bello", "bèllo",
        "ommo", "òmmo", "poeu", "peu", "sciorto", "sciòrto", "parla", "parlâ", "fâ", "dî",
    }
    zen_hits = sum(1 for w in parole if w in zen_markers or w in GLOSSARIO_ZEN_IDX)
    if any(w in ("¿", "¡", "ñ") for w in t) or es_hits >= 2:
        return False
    return zen_hits >= max(1, it_hits) and (zen_hits > it_hits or any(w in t for w in ("ancheu", "zêna", "zena", "belin", "figgeu", "andeto", "steto", "dixeiva", "gh'", "l'é", "l'e")))


def _traduci_veloce_chat(testo: str, modo: str) -> str:
    t = re.sub(r"\s+", " ", (testo or "")).strip()
    if not t:
        return ""
    low = t.lower().strip()
    k_cache = f"{modo}|{low}"
    with _CHAT_CACHE_LOCK:
        if k_cache in _CHAT_CACHE_IT_LIJ:
            return _CHAT_CACHE_IT_LIJ[k_cache]

    zen = ""
    is_zen_stent = _sembra_genovese_stentato(t) or (modo == "lij_to_lij")
    if os.environ.get("GEMINI_API_KEY"):
        try:
            if is_zen_stent:
                ris = _esegui_traduzione(t, "lij_to_it", "letterale")
                zen = (ris.get("grafia_corretta") or "").strip()
            if not zen:
                voci_g, verbi_c, ex_w = cerca_aiuti_it_to_lij(t)
                if not voci_g and not is_zen_stent:
                    t_it = _ponte_straniero_a_italiano(t)
                    if t_it and t_it.lower() != t.lower():
                        ris = _esegui_traduzione(t_it, "it_to_lij", "idiomatica")
                        zen = (ris.get("traduzione") or "").strip()
                if not zen:
                    ris = _esegui_traduzione(t, "it_to_lij", "idiomatica")
                    zen = (ris.get("traduzione") or "").strip()
                    if not zen and ris.get("per_senso"):
                        zen = (ris["per_senso"][0].get("testo") or "").strip()
        except Exception:
            zen = ""

    if not zen:
        if is_zen_stent:
            zen = _post_pulisci_genovese(t) or t
        else:
            t_ric = t
            if any(ch in low for ch in ("¿", "¡", "ñ")) or sum(1 for w in low.split() if w in _STRANIERE_SICURE) >= 1:
                fb_it = _traduci_fallback_web(t, "es", "it")
                if fb_it:
                    t_ric = fb_it
            if " " not in t_ric.lower() and len(t_ric) <= 25:
                voci = GLOSSARIO_IDX.get(re.sub(r"[^a-zàèéìòóù]", "", t_ric.lower()), [])
                if voci:
                    prima = re.sub(r"\([^)]*\)", "", str(voci[0][1])).split("|")[0].split(",")[0].strip()
                    if prima and len(prima.split()) <= 3:
                        zen = prima
            zen = zen or t

    if len(low) <= 80 and zen != t:
        with _CHAT_CACHE_LOCK:
            if len(_CHAT_CACHE_IT_LIJ) > 1500:
                _CHAT_CACHE_IT_LIJ.clear()
            _CHAT_CACHE_IT_LIJ[k_cache] = zen
    return zen


@app.post("/api/chat/registra")
def api_chat_registra(request: Request, req: RichiestaChatRegistra):
    _controlla_rate_limit(request, "chat_reg", 10, 3600)
    nick = re.sub(r"\s+", " ", (req.nickname or "")).strip()
    pin = (req.pin or "").strip()
    if len(nick) < 2 or len(nick) > 24:
        raise HTTPException(status_code=400, detail="Il nickname deve avere tra 2 e 24 caratteri.")
    if len(pin) < 4 or len(pin) > 20:
        raise HTTPException(status_code=400, detail="Il PIN deve avere tra 4 e 20 caratteri.")
    try:
        cod = _genera_codice_amico(nick)
        _supa_req(
            "POST",
            "",
            {"codice_amico": cod, "nickname": nick, "pin_hash": _hash_password(pin), "stato": "attivo"},
            tabella="chat_utenti",
        )
        return {"ok": True, "codice_amico": cod, "nickname": nick, "token": _crea_chat_token(cod)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=503, detail="Servizio chat momentaneamente non disponibile.")


@app.post("/api/chat/login")
def api_chat_login(request: Request, req: RichiestaChatLogin):
    _controlla_rate_limit(request, "chat_login", 15, 300)
    cod = (req.codice_amico or "").strip().upper()
    pin = (req.pin or "").strip()
    if not cod or not pin:
        raise HTTPException(status_code=400, detail="Inserisci Codice Amico e PIN.")
    rows = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(cod)}&limit=1", tabella="chat_utenti")
    if not rows:
        raise HTTPException(status_code=403, detail="Codice Amico o PIN errati.")
    u = rows[0]
    if (u.get("stato") or "attivo") != "attivo":
        raise HTTPException(status_code=403, detail="Account chat sospeso.")
    ok, _ = _verifica_password(pin, u.get("pin_hash") or "")
    if not ok:
        raise HTTPException(status_code=403, detail="Codice Amico o PIN errati.")
    return {"ok": True, "codice_amico": cod, "nickname": u.get("nickname", cod), "token": _crea_chat_token(cod)}


@app.post("/api/chat/aggiungi_contatto")
def api_chat_aggiungi_contatto(request: Request, req: RichiestaChatContatto):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_cont", 20, 600)
    peer = (req.codice_peer or "").strip().upper()
    if not peer or peer == me:
        raise HTTPException(status_code=400, detail="Inserisci un Codice Amico valido (diverso dal tuo).")
    rows_p = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(peer)}&select=codice_amico,nickname,stato&limit=1", tabella="chat_utenti")
    if not rows_p or (rows_p[0].get("stato") or "attivo") != "attivo":
        raise HTTPException(status_code=404, detail="Nessun utente trovato con questo Codice Amico.")
    nick_p = (req.alias or "").strip()[:24] or rows_p[0].get("nickname", peer)
    rows_me = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(me)}&select=nickname&limit=1", tabella="chat_utenti")
    nick_me = rows_me[0].get("nickname", me) if rows_me else me

    es_me = _supa_req("GET", f"?owner_codice=eq.{urllib.parse.quote(me)}&peer_codice=eq.{urllib.parse.quote(peer)}&limit=1", tabella="chat_contatti")
    if not es_me:
        _supa_req("POST", "", {"owner_codice": me, "peer_codice": peer, "alias": nick_p, "ultimo_letto_id": 0, "bloccato": False}, tabella="chat_contatti")
    es_peer = _supa_req("GET", f"?owner_codice=eq.{urllib.parse.quote(peer)}&peer_codice=eq.{urllib.parse.quote(me)}&limit=1", tabella="chat_contatti")
    if not es_peer:
        _supa_req("POST", "", {"owner_codice": peer, "peer_codice": me, "alias": nick_me, "ultimo_letto_id": 0, "bloccato": False}, tabella="chat_contatti")
    return {"ok": True, "peer": peer, "alias": nick_p}


@app.post("/api/chat/crea_gruppo")
def api_chat_crea_gruppo(request: Request, req: RichiestaChatCreaGruppo):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_grp", 10, 3600)
    nome = re.sub(r"\s+", " ", (req.nome or "")).strip()
    if len(nome) < 2 or len(nome) > 30:
        raise HTTPException(status_code=400, detail="Il nome del gruppo deve avere tra 2 e 30 caratteri.")
    membri_clean = []
    for x in (req.membri or []):
        cx = (x or "").strip().upper()
        if cx and cx != me and not cx.startswith("GRP-") and cx not in membri_clean:
            membri_clean.append(cx)
    if not membri_clean:
        raise HTTPException(status_code=400, detail="Seleziona almeno un contatto per creare il gruppo.")
    membri_validi = [me]
    for cx in membri_clean[:25]:
        ru = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(cx)}&select=codice_amico,stato&limit=1", tabella="chat_utenti")
        if ru and (ru[0].get("stato") or "attivo") == "attivo":
            membri_validi.append(cx)
    if len(membri_validi) < 2:
        raise HTTPException(status_code=404, detail="Nessun contatto valido trovato tra i membri selezionati.")
    base_slug = re.sub(r"[^A-Z0-9]", "", nome.upper())[:4] or "GRUP"
    grp_cod = ""
    for _ in range(15):
        cand = f"GRP-{base_slug}-{random.randint(1000, 9999)}"
        es = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(cand)}&select=id&limit=1", tabella="chat_utenti")
        if not es:
            grp_cod = cand
            break
    if not grp_cod:
        grp_cod = f"GRP-{random.randint(100000, 999999)}"
    _supa_req(
        "POST",
        "",
        {"codice_amico": grp_cod, "nickname": nome, "pin_hash": f"GROUP:{me}", "stato": "gruppo"},
        tabella="chat_utenti",
    )
    for m_cod in membri_validi:
        _supa_req(
            "POST",
            "",
            {"owner_codice": m_cod, "peer_codice": grp_cod, "alias": nome, "ultimo_letto_id": 0, "bloccato": False},
            tabella="chat_contatti",
        )
    return {"ok": True, "gruppo": {"peer": grp_cod, "alias": nome, "is_gruppo": True, "membri": membri_validi}}


@app.get("/api/chat/gruppo_info")
def api_chat_gruppo_info(request: Request, gruppo: str = ""):
    me = _verifica_chat_token(request)
    grp = (gruppo or "").strip().upper()
    if not grp.startswith("GRP-"):
        raise HTTPException(status_code=400, detail="Gruppo non valido.")
    q_grp = urllib.parse.quote(grp)
    sono_membro = _supa_req("GET", f"?owner_codice=eq.{urllib.parse.quote(me)}&peer_codice=eq.{q_grp}&limit=1", tabella="chat_contatti")
    if not sono_membro:
        raise HTTPException(status_code=403, detail="Non sei membro di questo gruppo.")
    rows_m = _supa_req("GET", f"?peer_codice=eq.{q_grp}&select=owner_codice", tabella="chat_contatti")
    codici = [r.get("owner_codice") for r in rows_m if r.get("owner_codice")]
    nick_map = {}
    if codici:
        in_list = ",".join(urllib.parse.quote(c) for c in codici[:40])
        us = _supa_req("GET", f"?codice_amico=in.({in_list})&select=codice_amico,nickname", tabella="chat_utenti")
        for u in us:
            nick_map[u.get("codice_amico", "")] = u.get("nickname", "")
    membri = [{"codice": c, "nickname": nick_map.get(c, c)} for c in codici]
    return {"ok": True, "gruppo": grp, "membri": membri}


@app.post("/api/chat/gruppo_membro")
def api_chat_gruppo_membro(request: Request, req: RichiestaChatGruppoMembro):
    me = _verifica_chat_token(request)
    grp = (req.gruppo or "").strip().upper()
    az = (req.azione or "aggiungi").strip().lower()
    if not grp.startswith("GRP-"):
        raise HTTPException(status_code=400, detail="Gruppo non valido.")
    q_me, q_grp = urllib.parse.quote(me), urllib.parse.quote(grp)
    mio_rec = _supa_req("GET", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_grp}&limit=1", tabella="chat_contatti")
    if not mio_rec:
        raise HTTPException(status_code=403, detail="Non fai parte di questo gruppo.")
    if az == "esci":
        _supa_req("DELETE", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_grp}", tabella="chat_contatti")
        return {"ok": True, "uscito": True}
    peer = (req.codice_peer or "").strip().upper()
    if not peer or peer.startswith("GRP-"):
        raise HTTPException(status_code=400, detail="Codice Amico non valido.")
    ru = _supa_req("GET", f"?codice_amico=eq.{urllib.parse.quote(peer)}&select=codice_amico,stato&limit=1", tabella="chat_utenti")
    if not ru or (ru[0].get("stato") or "attivo") != "attivo":
        raise HTTPException(status_code=404, detail="Utente non trovato.")
    es = _supa_req("GET", f"?owner_codice=eq.{urllib.parse.quote(peer)}&peer_codice=eq.{q_grp}&limit=1", tabella="chat_contatti")
    if not es:
        nome_grp = mio_rec[0].get("alias") or grp
        _supa_req("POST", "", {"owner_codice": peer, "peer_codice": grp, "alias": nome_grp, "ultimo_letto_id": 0, "bloccato": False}, tabella="chat_contatti")
    return {"ok": True}


@app.get("/api/chat/stato")
def api_chat_stato(request: Request):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_stato", 40, 60)
    contatti = _supa_req("GET", f"?owner_codice=eq.{urllib.parse.quote(me)}&order=id.desc", tabella="chat_contatti")
    q_me = urllib.parse.quote(me)
    msgs = _supa_req(
        "GET",
        f"?or=(mittente_codice.eq.{q_me},destinatario_codice.eq.{q_me})&order=id.desc&limit=250",
        tabella="chat_messaggi",
    )
    grp_peers = []
    for c in contatti:
        p = c.get("peer_codice") or ""
        if p.startswith("GRP-") and p not in grp_peers:
            grp_peers.append(p)
    grp_msgs = []
    if grp_peers:
        in_grp = ",".join(urllib.parse.quote(g) for g in grp_peers[:30])
        try:
            grp_msgs = _supa_req("GET", f"?destinatario_codice=in.({in_grp})&order=id.desc&limit=250", tabella="chat_messaggi")
        except Exception:
            grp_msgs = []

    by_peer = {}
    for m in msgs:
        mitt, dest = m.get("mittente_codice"), m.get("destinatario_codice")
        if dest and str(dest).startswith("GRP-"):
            continue
        peer = dest if mitt == me else mitt
        if peer:
            by_peer.setdefault(peer, []).append(m)
    for m in grp_msgs:
        dest = m.get("destinatario_codice")
        if dest:
            by_peer.setdefault(dest, []).append(m)
    for k_p in by_peer:
        by_peer[k_p].sort(key=lambda x: int(x.get("id") or 0), reverse=True)

    chat_list = []
    contatti_salvati = []
    tot_non_letti = 0
    seen_peers = set()
    for c in contatti:
        peer = c.get("peer_codice") or ""
        if not peer or peer in seen_peers:
            continue
        seen_peers.add(peer)
        is_grp = peer.startswith("GRP-")
        ult_letto = int(c.get("ultimo_letto_id") or 0)
        bloccato = bool(c.get("bloccato"))
        p_msgs = by_peer.get(peer, [])
        if is_grp:
            non_letti = 0 if bloccato else sum(1 for m in p_msgs if m.get("mittente_codice") != me and int(m.get("id") or 0) > ult_letto)
        else:
            non_letti = 0 if bloccato else sum(1 for m in p_msgs if m.get("mittente_codice") == peer and int(m.get("id") or 0) > ult_letto)
            contatti_salvati.append({"peer": peer, "alias": c.get("alias") or peer, "bloccato": bloccato})
        tot_non_letti += non_letti
        last_m = p_msgs[0] if p_msgs else None
        chat_list.append({
            "peer": peer,
            "alias": c.get("alias") or peer,
            "is_gruppo": is_grp,
            "bloccato": bloccato,
            "non_letti": non_letti,
            "ultimo_lij": (last_m.get("testo_lij") or "") if last_m else "",
            "ultimo_data": (last_m.get("created_at") or "") if last_m else "",
            "ultimo_id": int(last_m.get("id") or 0) if last_m else 0,
        })
    chat_list.sort(key=lambda x: x["ultimo_id"], reverse=True)
    return {"ok": True, "codice_amico": me, "totale_non_letti": tot_non_letti, "chats": chat_list, "contatti": contatti_salvati}


@app.get("/api/chat/messaggi")
def api_chat_messaggi(request: Request, peer: str = ""):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_read", 60, 60)
    peer_c = (peer or "").strip().upper()
    if not peer_c:
        raise HTTPException(status_code=400, detail="Contatto mancante.")
    q_me, q_peer = urllib.parse.quote(me), urllib.parse.quote(peer_c)
    if peer_c.startswith("GRP-"):
        mem = _supa_req("GET", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_peer}&limit=1", tabella="chat_contatti")
        if not mem:
            raise HTTPException(status_code=403, detail="Non fai parte di questo gruppo.")
        rows = _supa_req("GET", f"?destinatario_codice=eq.{q_peer}&order=id.desc&limit=80", tabella="chat_messaggi")
        rows.reverse()
        mittenti = list({r.get("mittente_codice") for r in rows if r.get("mittente_codice")})
        nick_map = {}
        if mittenti:
            in_m = ",".join(urllib.parse.quote(x) for x in mittenti[:40])
            try:
                us = _supa_req("GET", f"?codice_amico=in.({in_m})&select=codice_amico,nickname", tabella="chat_utenti")
                for u in us:
                    nick_map[u.get("codice_amico", "")] = u.get("nickname", "")
            except Exception:
                pass
        for r in rows:
            mc = r.get("mittente_codice") or ""
            r["mittente_nick"] = nick_map.get(mc, mc)
    else:
        rows = _supa_req(
            "GET",
            f"?or=(and(mittente_codice.eq.{q_me},destinatario_codice.eq.{q_peer}),and(mittente_codice.eq.{q_peer},destinatario_codice.eq.{q_me}))&order=id.desc&limit=80",
            tabella="chat_messaggi",
        )
        rows.reverse()
    if rows:
        max_id = max(int(r.get("id") or 0) for r in rows)
        try:
            _supa_req("PATCH", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_peer}", {"ultimo_letto_id": max_id}, tabella="chat_contatti")
        except Exception:
            pass
    return {"ok": True, "messaggi": rows}


@app.post("/api/chat/invia")
def api_chat_invia(request: Request, req: RichiestaChatInvia):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_send_min", 30, 60)
    _controlla_rate_limit(request, "chat_send_ora", 250, 3600)
    dest = (req.destinatario or "").strip().upper()
    testo = re.sub(r"\s+", " ", (req.testo or "")).strip()
    if not dest or dest == me:
        raise HTTPException(status_code=400, detail="Destinatario non valido.")
    if not testo:
        raise HTTPException(status_code=400, detail="Scrivi prima un messaggio.")
    if len(testo) > 500:
        raise HTTPException(status_code=400, detail="Messaggio troppo lungo (massimo 500 caratteri).")

    q_me, q_dest = urllib.parse.quote(me), urllib.parse.quote(dest)
    is_grp = dest.startswith("GRP-")
    c_dest = []
    if is_grp:
        c_mem = _supa_req("GET", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_dest}&limit=1", tabella="chat_contatti")
        if not c_mem:
            raise HTTPException(status_code=403, detail="Non fai parte di questo gruppo.")
        if c_mem[0].get("bloccato"):
            raise HTTPException(status_code=403, detail="Hai silenziato/bloccato questo gruppo.")
    else:
        c_dest = _supa_req("GET", f"?owner_codice=eq.{q_dest}&peer_codice=eq.{q_me}&limit=1", tabella="chat_contatti")
        if c_dest and c_dest[0].get("bloccato"):
            raise HTTPException(status_code=403, detail="Non puoi inviare messaggi a questo contatto.")

    modo = (req.modo or "it_to_lij").strip().lower()
    testo_lij = _traduci_veloce_chat(testo, modo)

    if not is_grp and not c_dest:
        u_me = _supa_req("GET", f"?codice_amico=eq.{q_me}&select=nickname&limit=1", tabella="chat_utenti")
        nick_me = u_me[0].get("nickname", me) if u_me else me
        try:
            _supa_req("POST", "", {"owner_codice": dest, "peer_codice": me, "alias": nick_me, "ultimo_letto_id": 0, "bloccato": False}, tabella="chat_contatti")
        except Exception:
            pass

    ins = _supa_req(
        "POST",
        "",
        {"mittente_codice": me, "destinatario_codice": dest, "testo_orig": testo, "testo_lij": testo_lij, "stato": "inviato"},
        extra_headers={"Prefer": "return=representation"},
        tabella="chat_messaggi",
    )
    msg_obj = ins[0] if ins else {"mittente_codice": me, "destinatario_codice": dest, "testo_orig": testo, "testo_lij": testo_lij}
    if msg_obj.get("id"):
        try:
            _supa_req("PATCH", f"?owner_codice=eq.{q_me}&peer_codice=eq.{q_dest}", {"ultimo_letto_id": int(msg_obj["id"])}, tabella="chat_contatti")
        except Exception:
            pass
    return {"ok": True, "messaggio": msg_obj}


@app.post("/api/chat/blocca")
def api_chat_blocca(request: Request, req: RichiestaChatBlocca):
    me = _verifica_chat_token(request)
    peer = (req.peer or "").strip().upper()
    if not peer:
        raise HTTPException(status_code=400, detail="Contatto mancante.")
    _supa_req(
        "PATCH",
        f"?owner_codice=eq.{urllib.parse.quote(me)}&peer_codice=eq.{urllib.parse.quote(peer)}",
        {"bloccato": bool(req.blocca)},
        tabella="chat_contatti",
    )
    return {"ok": True, "bloccato": bool(req.blocca)}


@app.post("/api/chat/segnala")
def api_chat_segnala(request: Request, req: RichiestaChatSegnala):
    me = _verifica_chat_token(request)
    _controlla_rate_limit(request, "chat_rep", 10, 3600)
    _supa_req(
        "POST",
        "",
        {"segnalante_codice": me, "messaggio_id": int(req.messaggio_id), "motivo": (req.motivo or "").strip()[:120]},
        tabella="chat_segnalazioni",
    )
    return {"ok": True}



class RichiestaAdminScopriScheda(BaseModel):
    username: str = ""
    pin: str
    categoria: str
    titolo: str
    zen: str = ""
    dettagli: str = ""


@app.post("/admin/scopri/invia_scheda")
def admin_scopri_invia_scheda(req: RichiestaAdminScopriScheda):
    u = _verifica_utente(req.username, req.pin, ruoli_permessi=("admin", "god"))
    tit = re.sub(r"\s+", " ", (req.titolo or "")).strip()
    cat = re.sub(r"\s+", " ", (req.categoria or "")).strip() or "SCOPRI"
    if len(tit) < 2:
        raise HTTPException(status_code=400, detail="Inserisci un titolo valido.")
    nota_chiara = (req.dettagli or "").strip()
    pref = f"[SCOPRI: {cat}] {tit}"[:240]
    nota_tot = f"[COMM] {_solo_nome_admin(u)}: caricato da Console PC\n{nota_chiara}".strip()
    _supa_req("POST", "", {
        "parola_it": pref,
        "proposta_lij": (req.zen or "").strip()[:240],
        "nota": nota_tot[:950],
        "stato": "ok_admin",
    }, tabella="proposte_parole")
    return {"ok": True}


@app.get("/gestione-manifest.json")
def gestione_manifest():
    return {
        "name": "teIGa Admin PC",
        "short_name": "teIGa Admin",
        "start_url": "/gestione",
        "display": "standalone",
        "background_color": "#F4F1EA",
        "theme_color": "#BA0A30",
        "icons": [{"src": "/prova/icons/Icon-192.png", "sizes": "192x192", "type": "image/png"}],
    }


@app.get("/gestione", response_class=HTMLResponse)
def pagina_gestione_pc():
    p = os.path.join(os.path.dirname(__file__), "gestione_admin.html")
    if os.path.exists(p):
        with open(p, "r", encoding="utf-8") as f:
            return HTMLResponse(f.read())
    raise HTTPException(status_code=404, detail="Console PC non trovata.")


@app.get("/privacy", response_class=HTMLResponse)
def get_privacy_policy():
    p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "privacy_policy.html")
    if os.path.exists(p):
        return HTMLResponse(open(p, encoding="utf-8").read())
    return HTMLResponse("<h1>Privacy Policy teIGa</h1><p>Contatto: tigpiu@outlook.com</p>")


_WEB_PROVA_DIR = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "web_prova"))
_MIME_WEB_PROVA = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".wasm": "application/wasm",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".ttf": "font/ttf",
    ".otf": "font/otf",
    ".woff": "font/woff",
    ".woff2": "font/woff2",
}


class RichiestaSbloccaProva(BaseModel):
    password: str


def _prova_secret() -> str:
    return (os.environ.get("PROVA_PASS") or "").strip()


def _prova_firma(exp_ts: int, pwd: str) -> str:
    key = ("tig_prova_2026:" + pwd).encode("utf-8")
    return hmac.new(key, str(exp_ts).encode("utf-8"), hashlib.sha256).hexdigest()


def _prova_autorizzato(request: Request) -> bool:
    pwd = _prova_secret()
    if not pwd:
        return False
    tok = (request.cookies.get("tig_prova") or "").strip()
    if "." not in tok:
        return False
    exp_s, sig = tok.split(".", 1)
    try:
        exp_ts = int(exp_s)
    except ValueError:
        return False
    if exp_ts < int(time.time()):
        return False
    return hmac.compare_digest(sig, _prova_firma(exp_ts, pwd))


_PAGINA_BIANCA_HTML = """<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width,initial-scale=1.0,maximum-scale=1.0,user-scalable=no">
<meta name="robots" content="noindex,nofollow">
<title>&nbsp;</title>
<style>
  html,body{margin:0;padding:0;width:100%;height:100%;background:#ffffff;overflow:hidden;touch-action:manipulation;-webkit-tap-highlight-color:transparent;user-select:none;font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif}
  #gate{position:fixed;inset:0;background:#ffffff}
  #box{display:none;position:fixed;inset:0;background:rgba(255,255,255,0.96);align-items:center;justify-content:center;padding:20px}
  #box.open{display:flex}
  .card{width:100%;max-width:300px;background:#fff;border:1px solid #e5e7eb;border-radius:14px;padding:18px;box-shadow:0 8px 28px rgba(0,0,0,0.08)}
  input{width:100%;box-sizing:border-box;padding:11px 12px;border:1px solid #cbd5e1;border-radius:9px;font-size:16px;outline:none}
  button{width:100%;margin-top:10px;padding:11px;border:none;border-radius:9px;background:#BA0A30;color:#fff;font-size:15px;font-weight:700;cursor:pointer}
  #err{margin-top:8px;font-size:13px;color:#BA0A30;min-height:18px;text-align:center}
</style>
</head>
<body>
<div id="gate"></div>
<div id="box">
  <form class="card" id="frm">
    <input type="password" id="pwd" placeholder="Password" autocomplete="off" autocapitalize="off">
    <button type="submit" id="btn">Entra</button>
    <div id="err"></div>
  </form>
</div>
<script>
(function(){
  var taps = 0, lastT = 0, unlocked = false;
  var gate = document.getElementById("gate");
  var box = document.getElementById("box");
  var pwd = document.getElementById("pwd");
  var err = document.getElementById("err");
  var btn = document.getElementById("btn");

  function apriBox(){
    if(unlocked) return;
    unlocked = true;
    box.classList.add("open");
    setTimeout(function(){ pwd.focus(); }, 60);
  }

  function registraTocco(){
    if(unlocked) return;
    var now = Date.now();
    if(now - lastT > 1800) taps = 0;
    lastT = now;
    taps++;
    if(taps >= 3){ taps = 0; apriBox(); }
  }

  gate.addEventListener("pointerup", function(e){
    if(e.button !== undefined && e.button !== 0) return;
    registraTocco();
  });
  document.addEventListener("keydown", function(e){
    if(unlocked) return;
    if(["Shift","Control","Alt","Meta"].indexOf(e.key) >= 0) return;
    registraTocco();
  });

  document.getElementById("frm").addEventListener("submit", async function(e){
    e.preventDefault();
    err.textContent = "";
    btn.disabled = true;
    try{
      var r = await fetch("/api/prova/sblocca", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({password: pwd.value})
      });
      var d = await r.json();
      if(r.ok && d.ok){
        window.location.replace("/prova/");
      }else{
        err.textContent = d.errore || "Accesso negato";
      }
    }catch(_){
      err.textContent = "Errore di rete, riprova";
    }finally{
      btn.disabled = false;
    }
  });
})();
</script>
</body>
</html>"""


@app.post("/api/prova/sblocca")
def api_prova_sblocca(request: Request, req: RichiestaSbloccaProva):
    _controlla_rate_limit(request, "prova_sblocca", 10, 60)
    pwd_conf = _prova_secret()
    if not pwd_conf:
        return JSONResponse({"ok": False, "errore": "Accesso non ancora configurato sul server."}, status_code=503)
    if not hmac.compare_digest((req.password or "").strip(), pwd_conf):
        return JSONResponse({"ok": False, "errore": "Password errata."}, status_code=403)
    exp_ts = int(time.time()) + 7 * 86400
    tok = f"{exp_ts}.{_prova_firma(exp_ts, pwd_conf)}"
    is_https = (request.headers.get("x-forwarded-proto", "").lower() == "https" or request.url.scheme == "https")
    resp = JSONResponse({"ok": True})
    resp.set_cookie(
        key="tig_prova",
        value=tok,
        max_age=7 * 86400,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return resp


@app.get("/prova")
def prova_root_redirect(request: Request):
    if not _prova_autorizzato(request):
        return HTMLResponse(_PAGINA_BIANCA_HTML, headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"})
    return RedirectResponse("/prova/", status_code=302)


@app.get("/prova/")
@app.get("/prova/{file_path:path}")
def servi_web_prova(request: Request, file_path: str = ""):
    rel = (file_path or "").lstrip("/")
    if not _prova_autorizzato(request):
        if rel in ("", "index.html"):
            return HTMLResponse(_PAGINA_BIANCA_HTML, headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store"})
        raise HTTPException(status_code=404, detail="Not found")
    if rel == "flutter_service_worker.js":
        sw_kill = (
            "self.addEventListener('install', function(){ self.skipWaiting(); });\n"
            "self.addEventListener('activate', function(e){\n"
            "  e.waitUntil(caches.keys().then(function(ks){ return Promise.all(ks.map(function(k){ return caches.delete(k); })); })"
            ".then(function(){ return self.registration.unregister(); }));\n"
            "});\n"
        )
        return Response(
            content=sw_kill,
            media_type="application/javascript; charset=utf-8",
            headers={"X-Robots-Tag": "noindex, nofollow", "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
        )
    if not os.path.isdir(_WEB_PROVA_DIR):
        raise HTTPException(status_code=404, detail="Anteprima non disponibile")
    target = rel or "index.html"
    full = os.path.realpath(os.path.join(_WEB_PROVA_DIR, target))
    if not (full == _WEB_PROVA_DIR or full.startswith(_WEB_PROVA_DIR + os.sep)):
        raise HTTPException(status_code=404, detail="Not found")
    if os.path.isdir(full):
        full = os.path.join(full, "index.html")
    if not os.path.isfile(full):
        if "." in os.path.basename(target):
            raise HTTPException(status_code=404, detail="Not found")
        full = os.path.join(_WEB_PROVA_DIR, "index.html")
    ext = os.path.splitext(full)[1].lower()
    mime = _MIME_WEB_PROVA.get(ext)
    hdrs = {
        "X-Robots-Tag": "noindex, nofollow",
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }
    return FileResponse(full, media_type=mime, headers=hdrs)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)