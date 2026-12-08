from datetime import datetime
import json
import os
import re
import time
import unicodedata
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from google import genai
from google.genai import types

os.chdir(os.path.dirname(os.path.abspath(__file__)))

app = FastAPI(title="tIG+ API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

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
            item["peso"] = 1 if item.get("titolo") == "Nuovo Dizionario (.docx)" else 4
        ESEMPI_WIKI.extend(MIEI_ESEMPI)
        print(f">>> Caricati {len(MIEI_ESEMPI)} esempi extra da miei_esempi.json.", flush=True)
    except Exception as e:
        print(f">>> Avviso miei_esempi.json: {e}", flush=True)

if os.path.exists("correzioni.json"):
    try:
        with open("correzioni.json", "r", encoding="utf-8") as f:
            CORREZIONI_SALVATE = json.load(f)
        for c in CORREZIONI_SALVATE:
            if c.get("direzione") == "it_to_lij":
                it_c, lij_c = c.get("originale", ""), c.get("correzione_utente", "")
            else:
                it_c, lij_c = c.get("correzione_utente", ""), c.get("originale", "")
            if it_c and lij_c:
                ESEMPI_WIKI.append({
                    "titolo": "Correzione utente",
                    "it": it_c,
                    "lij": lij_c,
                    "peso": 6,
                })
        print(f">>> Caricate {len(CORREZIONI_SALVATE)} correzioni reali da correzioni.json.", flush=True)
    except Exception as e:
        print(f">>> Avviso correzioni.json: {e}", flush=True)

VERBI_CONIUGATI = {}
if os.path.exists("verbi_coniugati.json"):
    try:
        with open("verbi_coniugati.json", "r", encoding="utf-8") as f:
            VERBI_CONIUGATI = json.load(f)
        print(f">>> Caricati {len(VERBI_CONIUGATI)} verbi coniugati da verbi_coniugati.json.", flush=True)
    except Exception as e:
        print(f">>> Avviso verbi_coniugati.json: {e}", flush=True)

with open("glossario.json", "r", encoding="utf-8") as f:
    GLOSSARIO_TIG = json.load(f)

GLOSSARIO_EXTRA = {}
if os.path.exists("mio_glossario.json"):
    try:
        with open("mio_glossario.json", "r", encoding="utf-8") as f:
            GLOSSARIO_EXTRA = json.load(f)
        print(f">>> Caricati {len(GLOSSARIO_EXTRA)} lemmi extra da mio_glossario.json.", flush=True)
    except Exception as e:
        print(f">>> Avviso mio_glossario.json: {e}", flush=True)

print(f"\n>>> Pronti {len(GLOSSARIO_TIG)} lemmi TIG + {len(GLOSSARIO_EXTRA)} lemmi extra + {len(ESEMPI_WIKI)} esempi.", flush=True)

STOPWORDS_IT = {
    "il", "lo", "la", "i", "gli", "le", "un", "uno", "una",
    "di", "a", "da", "in", "con", "su", "per", "tra", "fra",
    "e", "o", "ma", "che", "è", "sono", "ha", "hanno", "si",
    "del", "della", "dei", "delle", "al", "alla", "nel", "nella",
    "dal", "dalla", "col", "sul", "sulla", "non", "più", "come", "dove"
}

STOPWORDS_LIJ = {
    "o", "a", "i", "e", "un", "n", "na", "de", "da", "in", "con",
    "pe", "into", "inta", "inte", "do", "di", "che", "l", "gh", "no", "ma"
}

IRREGOLARI_IT = {
    "sono": ["essere"], "sei": ["essere"], "e": ["essere"], "siamo": ["essere"], "siete": ["essere"],
    "ero": ["essere"], "eri": ["essere"], "era": ["essere"], "eravamo": ["essere"], "erano": ["essere"],
    "saro": ["essere"], "sarai": ["essere"], "sara": ["essere"], "saremo": ["essere"], "saranno": ["essere"],
    "sarei": ["essere"], "sarebbe": ["essere"],
    "stato": ["essere", "stare"], "stata": ["essere", "stare"], "stati": ["essere", "stare"], "state": ["essere", "stare"],
    "sto": ["stare"], "stai": ["stare"], "sta": ["stare"], "stiamo": ["stare"], "stanno": ["stare"],
    "sia": ["essere"], "siano": ["essere"], "fosse": ["essere"],
    "ho": ["avere"], "hai": ["avere"], "ha": ["avere"], "abbiamo": ["avere"], "avete": ["avere"], "hanno": ["avere"],
    "avevo": ["avere"], "avevi": ["avere"], "aveva": ["avere"], "avevamo": ["avere"], "avevano": ["avere"], "avuto": ["avere"],
    "avro": ["avere"], "avrai": ["avere"], "avra": ["avere"], "avremo": ["avere"], "avranno": ["avere"],
    "so": ["sapere"], "sai": ["sapere"], "sa": ["sapere"], "sappiamo": ["sapere"], "sapete": ["sapere"], "sanno": ["sapere"],
    "sapevo": ["sapere"], "sapevi": ["sapere"], "sapeva": ["sapere"], "sapevamo": ["sapere"], "sapevano": ["sapere"], "saputo": ["sapere"],
    "vado": ["andare"], "vai": ["andare"], "va": ["andare"], "andiamo": ["andare"], "andate": ["andare"], "vanno": ["andare"],
    "andro": ["andare"], "andrai": ["andare"], "andra": ["andare"], "andremo": ["andare"], "andranno": ["andare"], "andrei": ["andare"], "andrebbe": ["andare"],
    "faccio": ["fare"], "fai": ["fare"], "fa": ["fare"], "facciamo": ["fare"], "fanno": ["fare"], "fatto": ["fare"], "fatta": ["fare"], "faceva": ["fare"], "faro": ["fare"], "farei": ["fare"],
    "voglio": ["volere"], "vuoi": ["volere"], "vuole": ["volere"], "vogliamo": ["volere"], "vogliono": ["volere"], "voluto": ["volere"], "vorrei": ["volere"],
    "posso": ["potere"], "puoi": ["potere"], "puo": ["potere"], "possiamo": ["potere"], "possono": ["potere"], "potuto": ["potere"], "potrei": ["potere"],
    "devo": ["dovere"], "devi": ["dovere"], "deve": ["dovere"], "dobbiamo": ["dovere"], "devono": ["dovere"], "dovuto": ["dovere"], "dovrei": ["dovere"],
    "dico": ["dire"], "dici": ["dire"], "dice": ["dire"], "diciamo": ["dire"], "dicono": ["dire"], "detto": ["dire"], "diceva": ["dire"],
    "vengo": ["venire"], "vieni": ["venire"], "viene": ["venire"], "veniamo": ["venire"], "vengono": ["venire"], "venuto": ["venire"], "venuta": ["venire"],
    "vedo": ["vedere"], "vedi": ["vedere"], "vede": ["vedere"], "vediamo": ["vedere"], "vedono": ["vedere"], "visto": ["vedere"], "veduto": ["vedere"],
    "do": ["dare"], "dai": ["dare"], "da": ["dare"], "danno": ["dare"], "dato": ["dare"],
    "bevo": ["bere"], "bevi": ["bere"], "beve": ["bere"], "beviamo": ["bere"], "bevono": ["bere"], "bevuto": ["bere"],
    "piace": ["piacere"], "piacciono": ["piacere"], "piaceva": ["piacere"], "piaciuto": ["piacere"], "piaciute": ["piacere"], "piaciuti": ["piacere"],
    "preso": ["prendere"], "prendo": ["prendere"], "prendi": ["prendere"], "prende": ["prendere"], "prendiamo": ["prendere"],
    "scritto": ["scrivere"], "scritta": ["scrivere"], "scrivo": ["scrivere"], "scrivi": ["scrivere"], "scrive": ["scrivere"],
    "letto": ["leggere"], "letta": ["leggere"], "leggo": ["leggere"], "leggi": ["leggere"], "legge": ["leggere"],
    "sembrano": ["sembrare"], "sembra": ["sembrare"],
    "tradotto": ["tradurre", "tradotto"], "tradotta": ["tradurre"], "tradotti": ["tradurre"], "tradotte": ["tradurre"],
    "usato": ["usare", "adoperare"], "usata": ["usare", "adoperare"], "usati": ["usare", "adoperare"], "usate": ["usare", "adoperare"],
    "ottengo": ["ottenere"], "ottieni": ["ottenere"], "ottiene": ["ottenere"], "ottenuto": ["ottenere"],
    "rimetto": ["rimettere"], "rimetti": ["rimettere"], "rimette": ["rimettere"], "rimesso": ["rimettere"],
    "incontrato": ["incontrare"], "incontrata": ["incontrare"], "mangiato": ["mangiare"], "mangiata": ["mangiare"],
    "messo": ["mettere"], "messa": ["mettere"], "messi": ["mettere"], "messe": ["mettere"],
    "cambiare": ["cangiâ", "cambiare"], "cambiato": ["cambiare"],
    "comprato": ["comprare"], "comprata": ["comprare"], "capito": ["capire"], "sentito": ["sentire"], "parlato": ["parlare"],
    "tengo": ["tenere"], "tieni": ["tenere"], "tiene": ["tenere"], "teniamo": ["tenere"], "tengono": ["tenere"], "tenuto": ["tenere"],
    "rimango": ["rimanere"], "rimani": ["rimanere"], "rimane": ["rimanere"], "rimaniamo": ["rimanere"], "rimangono": ["rimanere"], "rimasto": ["rimanere"], "rimasta": ["rimanere"],
    "esco": ["uscire"], "esci": ["uscire"], "esce": ["uscire"], "usciamo": ["uscire"], "escono": ["uscire"], "uscito": ["uscire"], "uscita": ["uscire"],
    "cado": ["cadere"], "cadi": ["cadere"], "cade": ["cadere"], "cadiamo": ["cadere"], "cadono": ["cadere"], "caduto": ["cadere"], "caduta": ["cadere"],
    "muoio": ["morire"], "muori": ["morire"], "muore": ["morire"], "moriamo": ["morire"], "muoiono": ["morire"], "morto": ["morire"], "morta": ["morire"],
    "nasco": ["nascere"], "nasci": ["nascere"], "nasce": ["nascere"], "nato": ["nascere"], "nata": ["nascere"], "nati": ["nascere"], "nate": ["nascere"],
    "apro": ["aprire"], "apri": ["aprire"], "apre": ["aprire"], "aperto": ["aprire"], "aperta": ["aprire"],
    "chiudo": ["chiudere"], "chiudi": ["chiudere"], "chiude": ["chiudere"], "chiuso": ["chiudere"], "chiusa": ["chiudere"],
    "corro": ["correre"], "corri": ["correre"], "corre": ["correre"], "corso": ["correre"], "corsa": ["correre"],
    "rido": ["ridere"], "ridi": ["ridere"], "ride": ["ridere"], "riso": ["ridere"],
    "conosco": ["conoscere"], "conosci": ["conoscere"], "conosce": ["conoscere"], "conosciuto": ["conoscere"],
    "rispondo": ["rispondere"], "rispondi": ["rispondere"], "risponde": ["rispondere"], "risposto": ["rispondere"],
    "chiesto": ["chiedere"], "chiedo": ["chiedere"], "chiedi": ["chiedere"], "chiede": ["chiedere"],
    "vivo": ["vivere"], "vivi": ["vivere"], "vive": ["vivere"], "viviamo": ["vivere"], "vivono": ["vivere"], "vissuto": ["vivere"], "vissuta": ["vivere"],
    "divertito": ["divertirsi"], "divertita": ["divertirsi"], "diverto": ["divertirsi"],
    "ricordo": ["ricordarsi"], "ricordi": ["ricordarsi"], "ricorda": ["ricordarsi"], "ricordato": ["ricordarsi"],
    "dimentico": ["dimenticarsi"], "dimentichi": ["dimenticarsi"], "dimentica": ["dimenticarsi"], "dimenticato": ["dimenticarsi"],
    "finito": ["finire"], "finita": ["finire"], "finisco": ["finire"], "finisci": ["finire"], "finisce": ["finire"],
    "inizio": ["cominciare"], "iniziato": ["cominciare"], "comincio": ["cominciare"], "cominciato": ["cominciare"],
    "piango": ["piangere"], "piangi": ["piangere"], "piange": ["piangere"], "pianto": ["piangere"],
    "rompo": ["rompere"], "rompi": ["rompere"], "rompe": ["rompere"], "rotto": ["rompere"], "rotta": ["rompere"], "rotti": ["rompere"], "rotte": ["rompere"],
    "cuocio": ["cuocere"], "cuoci": ["cuocere"], "cuoce": ["cuocere"], "cotto": ["cuocere"], "cotta": ["cuocere"], "cotti": ["cuocere"], "cotte": ["cuocere"],
    "credo": ["credere"], "credi": ["credere"], "crede": ["credere"], "creduto": ["credere"],
    "cresco": ["crescere"], "cresci": ["crescere"], "cresce": ["crescere"], "cresciuto": ["crescere"], "cresciuta": ["crescere"],
    "valgo": ["valere"], "vale": ["valere"], "valgono": ["valere"], "valso": ["valere"],
    "piove": ["piovere"], "pioveva": ["piovere"], "piovera": ["piovere"], "piovuto": ["piovere"],
    "raccolgo": ["raccogliere"], "raccogli": ["raccogliere"], "raccoglie": ["raccogliere"], "raccolto": ["raccogliere"], "raccolta": ["raccogliere"],
    "nascondo": ["nascondere"], "nascondi": ["nascondere"], "nasconde": ["nascondere"], "nascosto": ["nascondere"], "nascosta": ["nascondere"],
    "vinco": ["vincere"], "vinci": ["vincere"], "vince": ["vincere"], "vinto": ["vincere"], "vinta": ["vincere"],
    "succede": ["succedere"], "successo": ["succedere"], "successa": ["succedere"], "succeduto": ["succedere"],
    "perdo": ["perdere"], "perdi": ["perdere"], "perde": ["perdere"], "perso": ["perdere"], "persa": ["perdere"], "perduto": ["perdere"],
    "prometto": ["promettere"], "prometti": ["promettere"], "promette": ["promettere"], "promesso": ["promettere"], "promessa": ["promettere"],
    "scendo": ["scendere"], "scendi": ["scendere"], "scende": ["scendere"], "sceso": ["scendere"], "scesa": ["scendere"],
    "salgo": ["salire"], "sali": ["salire"], "sale": ["salire"], "salito": ["salire"], "salita": ["salire"],
    "muovo": ["muovere"], "muovi": ["muovere"], "muove": ["muovere"], "mosso": ["muovere"], "mossa": ["muovere"],
    "scopro": ["scoprire"], "scopri": ["scoprire"], "scopre": ["scoprire"], "scoperto": ["scoprire"], "scoperta": ["scoprire"],
    "dipingo": ["dipingere"], "dipingi": ["dipingere"], "dipinge": ["dipingere"], "dipinto": ["dipingere"], "dipinta": ["dipingere"],
    "addormentato": ["addormentarsi"], "addormentata": ["addormentarsi"],
    "siedo": ["sedersi"], "siedi": ["sedersi"], "siede": ["sedersi"], "seduto": ["sedersi"], "seduta": ["sedersi"], "seduti": ["sedersi"],
    "tolgo": ["togliere"], "togli": ["togliere"], "toglie": ["togliere"], "tolto": ["togliere"], "tolta": ["togliere"],
    # Nuovi 50 verbi: forme irregolari e frequenti
    "scelgo": ["scegliere"], "scegli": ["scegliere"], "sceglie": ["scegliere"], "scelto": ["scegliere"], "scelta": ["scegliere"], "scelti": ["scegliere"], "scelte": ["scegliere"],
    "decido": ["decidere"], "decidi": ["decidere"], "decide": ["decidere"], "deciso": ["decidere"], "decisa": ["decidere"],
    "spingo": ["spingere"], "spingi": ["spingere"], "spinge": ["spingere"], "spinto": ["spingere"], "spinta": ["spingere"],
    "accendo": ["accendere"], "accendi": ["accendere"], "accende": ["accendere"], "acceso": ["accendere"], "accesa": ["accendere"],
    "spengo": ["spegnere"], "spegni": ["spegnere"], "spegne": ["spegnere"], "spento": ["spegnere"], "spenta": ["spegnere"],
    "copro": ["coprire"], "copri": ["coprire"], "copre": ["coprire"], "coperto": ["coprire"], "coperta": ["coprire"],
    "riempio": ["riempire"], "riempi": ["riempire"], "riempie": ["riempire"], "riempito": ["riempire"], "riempita": ["riempire"],
    "svuoto": ["svuotare"], "svuoti": ["svuotare"], "svuota": ["svuotare"], "svuotato": ["svuotare"],
    "smetto": ["smettere"], "smetti": ["smettere"], "smette": ["smettere"], "smesso": ["smettere"], "smessa": ["smettere"],
    "spendo": ["spendere"], "spendi": ["spendere"], "spende": ["spendere"], "speso": ["spendere"], "spesa": ["spendere"],
    "aggiungo": ["aggiungere"], "aggiungi": ["aggiungere"], "aggiunge": ["aggiungere"], "aggiunto": ["aggiungere"], "aggiunta": ["aggiungere"],
    "riesco": ["riuscire"], "riesci": ["riuscire"], "riesce": ["riuscire"], "riusciamo": ["riuscire"], "riescono": ["riuscire"], "riuscito": ["riuscire"], "riuscita": ["riuscire"],
    "offendo": ["offendere"], "offendi": ["offendere"], "offende": ["offendere"], "offeso": ["offendere"], "offesa": ["offendere"],
    "vesto": ["vestirsi"], "vesti": ["vestirsi"], "veste": ["vestirsi"], "vestito": ["vestirsi"], "vestita": ["vestirsi"],
    "pulisco": ["pulire"], "pulisci": ["pulire"], "pulisce": ["pulire"], "pulito": ["pulire"], "pulita": ["pulire"],
    "soffio": ["soffiare"], "soffi": ["soffiare"], "soffia": ["soffiare"], "soffiato": ["soffiare"],
    "temo": ["temere"], "temi": ["temere"], "teme": ["temere"], "temuto": ["temere"],
    "arrabbio": ["arrabbiarsi"], "arrabbi": ["arrabbiarsi"], "arrabbia": ["arrabbiarsi"], "arrabbiato": ["arrabbiarsi"], "arrabbiata": ["arrabbiarsi"],
    "preoccupo": ["preoccuparsi"], "preoccupi": ["preoccuparsi"], "preoccupa": ["preoccuparsi"], "preoccupato": ["preoccuparsi"], "preoccupata": ["preoccuparsi"],
    "fido": ["fidarsi"], "fidi": ["fidarsi"], "fida": ["fidarsi"], "fidato": ["fidarsi"],
}


def normalizza_it(testo: str) -> str:
    t = testo.lower()
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^\w\s']", " ", t)


def normalizza_zen(testo: str) -> str:
    t = testo.lower().replace("æ", "ae").replace("ç", "c")
    t = unicodedata.normalize("NFKD", t)
    t = "".join(c for c in t if not unicodedata.combining(c))
    return re.sub(r"[^\w\s']", " ", t)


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


def espandi_candidati(tok: str):
    cands = [tok]
    if tok in IRREGOLARI_IT:
        cands.extend(IRREGOLARI_IT[tok])
    if len(tok) >= 4:
        if tok.endswith(("a", "e", "i")):
            cands.extend([tok[:-1] + "o", tok[:-1] + "a", tok[:-1] + "e"])
        if tok.endswith("chi"):
            cands.append(tok[:-3] + "co")
        if tok.endswith("che"):
            cands.append(tok[:-3] + "ca")
        if tok.endswith("ghi"):
            cands.append(tok[:-3] + "go")
        if tok.endswith("ghe"):
            cands.append(tok[:-3] + "ga")
        for suf, rep in [
            ("ato", ["are", "arsi"]), ("ata", ["are", "arsi"]), ("ati", ["are", "arsi"]), ("ate", ["are", "arsi"]),
            ("ito", ["ire", "irsi"]), ("ita", ["ire", "irsi"]), ("iti", ["ire", "irsi"]), ("ite", ["ire", "irsi"]),
            ("uto", ["ere", "ersi"]), ("uta", ["ere", "ersi"]), ("uti", ["ere", "ersi"]), ("ute", ["ere", "ersi"]),
            ("ando", ["are", "arsi"]), ("endo", ["ere", "ire", "ersi", "irsi"]),
            ("avo", ["are", "arsi"]), ("avi", ["are", "arsi"]), ("ava", ["are", "arsi"]), ("avano", ["are", "arsi"]),
            ("evo", ["ere", "ersi"]), ("evi", ["ere", "ersi"]), ("eva", ["ere", "ersi"]), ("evano", ["ere", "ersi"]),
            ("ivo", ["ire", "irsi"]), ("ivi", ["ire", "irsi"]), ("iva", ["ire", "irsi"]), ("ivano", ["ire", "irsi"]),
            ("ano", ["are", "arsi"]), ("ono", ["ere", "ire", "ersi", "irsi"]),
            ("iamo", ["are", "ere", "ire"]), ("isco", ["ire"]), ("isci", ["ire"]), ("isce", ["ire"]), ("iscono", ["ire"]),
        ]:
            if tok.endswith(suf) and len(tok) > len(suf) + 1:
                rad = tok[:-len(suf)]
                for r in rep:
                    cands.append(rad + r)
        if tok.endswith(("o", "i", "a", "e")) and len(tok) >= 5:
            rad = tok[:-1]
            cands.extend([rad + "are", rad + "ere", rad + "ire", rad + "arsi", rad + "ersi", rad + "irsi"])
    return list(dict.fromkeys(cands))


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
    for it_key, zen_val in dizionario.items():
        it_senza_num = re.sub(r"/\d+\b", "", it_key).strip()
        for variante in {it_key, it_senza_num}:
            it_norm = re.sub(r"\s+", " ", normalizza_it(variante)).strip()
            if it_norm:
                GLOSSARIO_IDX.setdefault(it_norm, []).append((it_key, zen_val, fonte))

        TIG_IT_LISTA.append((re.sub(r"\s+", " ", normalizza_it(it_key)).strip(), it_key, zen_val))

        zen_pulito = re.sub(r"\([^)]*\)", "", zen_val)
        zen_norm_full = re.sub(r"\s+", " ", normalizza_zen(zen_pulito)).strip()
        if zen_norm_full:
            TIG_ZEN_LISTA.append((zen_norm_full, it_key, zen_val))
        for parte in re.split(r"[|,;/]", zen_pulito):
            p_norm = re.sub(r"\s+", " ", normalizza_zen(parte)).strip()
            if " " in p_norm:
                TIG_ZEN_FRASI_IDX.setdefault(p_norm, []).append((parte.strip(), it_key))
            for w in p_norm.split():
                if len(w) >= 2:
                    TIG_ZEN_SINGOLI.setdefault(w, []).append((zen_val, it_key))


_indicizza_dizionario(GLOSSARIO_TIG, "TIG")
_indicizza_dizionario(GLOSSARIO_EXTRA, "Extra")

for item in ESEMPI_WIKI:
    item["parole_it_norm"] = set(normalizza_it(item["it"]).split()) - STOPWORDS_IT
    item["parole_lij_norm"] = set(normalizza_zen(item["lij"]).split()) - STOPWORDS_LIJ


SYSTEM_INSTRUCTION_IT_TO_LIJ = """Sei un traduttore esperto di lingua genovese dell'Académia Ligùstica do Brénno (zeneize.net/index.html, TIG e Gramatica zeneize).
Scrivi ESCLUSIVAMENTE in Grafîa Ofiçiâ autentica. NON inventare parole né italianismi falsi (es. 'fâto', 'piaciûe', 'douçòu', 'int-rêgo', 'gelaîto' sono inesistenti!). NON usare mai la "grafia in U" (ziardua) né il piemontese/lombardo.

REGOLE RIGOROSE DI GRAFÎA E GRAMMATICA:
1. Ortografia e consonanti:
   - /u/ -> 'o'/'ó'/'ò'; /y/ -> 'u'; /ø/ -> 'eu' (ancheu, cheu, figgeu); /wa/ -> 'oa' (ægoa, léngoa, sêuxoa).
   - NESSUNA parola genovese finisce in '-u'! La finale si scrive '-o' (es. 'òmmo', MAI 'òmmu'!).
   - La 'n' sostituisce SEMPRE la 'm' prima di 'p' e 'b': scrivi sempre NP / NB (es. 'scinpàtico/a', 'ténpo', 'canpàgna', 'gànba', 'sànpa', 'conbinâ', 'inportànte' — MAI 'mp' o 'mb'!).
   - 'z' = s sonora intervocalica (câza, câze, zenéize); 'æ' = e aperta lunga (mai accentata); 'ç' = s sorda davanti a e/i o in çia/çio/-çión; 'x' = j francese (piâxéi, piâxûo); 'nn-' = n velare intervocalica (carìnn-a, lùnn-a).
   - Articoli determinativi: o/a/i/e. Indeterminativi: 'n / 'na (MAI "'nà" con l'accento!).
2. Modelli dei 4 verbi regolari (da seguire per TUTTI i verbi regolari):
   - I (-â, es. parlâ): Pres -o, -i, -a, -émmo, -æ, -an | Impf -âva | Fut -iö, -iæ, -iâ, -iêmo | Part -òu (m), -â (f), -æ (pl).
   - II (-éi, es. taxéi): Pres -o, -i, -e, -émmo, -éi, -an | Impf -éiva | Fut -iö | Part -ûo/ûa/ûi/ûe.
   - III (-e, es. vénde): Pres -o, -i, -e, -émmo, -éi, -an | Impf -éiva | Fut -iö | Part -ûo/ûa/ûi/ûe.
   - IV (-î, es. sentî / -isc- capî): Pres -o/-ìscio, -i/-ìsci, -e/-ìsce, -ìmmo, -î, -an/-ìscian | Impf -îva | Fut -iö | Part -îo/îa/îi/îe.
3. Regole verbali critiche e pronomi:
   - Se sotto compaiono "Coniugazioni ufficiali", seguile alla lettera!
   - Participio passato di "fâ" (fare) = "fæto / fæta / fæti / fæte" (MAI "fâto"!).
   - "suocera" = "sêuxoa" (con ê circonflessa), "suocero" = "sêuxo". "caratello" = "caratèllo".
   - Nel genovese parlato moderno si usa il passato prossimo (o l'imperfetto) al posto del passato remoto.
   - Con i pronomi oggetto davanti al verbo si usa SEMPRE avéi (MAI êse!): "me l'ò acatòu", "a se l'à mìsse" (concordato per 'e scàrpe'!), "se l'àn portâ vîa".
   - Con i verbi modali/servili (dovêi, poéi, voéi) + infinito si usa SEMPRE avéi: "ò dovûo corî", "no ò posciûo anâghe".
   - Quando il verbo PRECEDE il soggetto resta al maschile singolare: "gh'é di figêu", "l'é arivòu l'ôa", "dôve gh'é nasciûo mæ moæ".
   - 1ª pers. passato prossimo di avéi = "Ò + participio" ("Ò incontròu", SENZA "o l'"!). "O l'à" è SOLO 3ª persona!
   - Imperativo negativo = "no stâ a + infinito" ("no stâ a fâlo!"). Pronomi atoni attaccati: "parlâghe", "dîme", "béivitene" (da béive!).
   - "andâ" al passato usa êse NON riflessivo ("a l'é andæta", "són andæto").
   - "piâxe": part. "piâxûo/a/i/e" (MAI "piaciûe"). "abitare": "stâ"/"vîve". "salire": "montâ". "bussare": "picâ a-a pòrta". "caldarroste": "rostîe".
   - "sto/stai/sta + gerundio": "són/t'ê/o l'é aprêuvo a + infinito". "adesso": "òua". "qui": "chì". "al contrario": "a-a revèrsa".
   - Preposizioni: into/inta/inti/inte, do/da/di/de, da-o/da-a, a-o/a-a, co-o/co-a, pe-o/pe-a; davanti a partitivi "con de/da", MAI "co-a de".
"""

SYSTEM_INSTRUCTION_LIJ_TO_IT = """Sei un traduttore esperto dal genovese (Grafîa Ofiçiâ dell'Académia Ligùstica do Brénno, zeneize.net e TIG) all'italiano.
L'utente potrebbe scrivere in genovese con errori ortografici, senza accenti, scrivendo 'u' al posto di 'o', 'mp'/'mb' al posto di 'np'/'nb', ecc.
Traduci fedelmente in italiano naturale, corretto e scorrevole (es. caratello, non carratello) il senso della frase genovese, senza commenti e senza inventare nulla."""

_GENAI_CLIENT = None


def get_client():
    global _GENAI_CLIENT
    if _GENAI_CLIENT is None:
        _GENAI_CLIENT = genai.Client(http_options=types.HttpOptions(timeout=20000))
    return _GENAI_CLIENT


class RichiestaTraduzione(BaseModel):
    testo: str
    direzione: str = "it_to_lij"


class RichiestaCorrezione(BaseModel):
    direzione: str
    originale: str
    traduzione_app: str
    correzione_utente: str


def cerca_aiuti_it_to_lij(frase_it: str):
    frase_norm = re.sub(r"\s+", " ", normalizza_it(frase_it)).strip()
    tokens = frase_norm.split()
    voci_trovate = []
    viste = set()
    verbi_trovati = []
    verbi_visti = set()

    for n in (4, 3, 2):
        for i in range(len(tokens) - n + 1):
            sub = " ".join(tokens[i:i + n])
            if sub in GLOSSARIO_IDX:
                for orig, trad, fonte in GLOSSARIO_IDX[sub][:2]:
                    chiave = f"{orig}->{trad}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {orig} -> {trad} [{fonte}]")
                        viste.add(chiave)

    tokens_ordinati = [t for t in tokens if t not in STOPWORDS_IT] + [t for t in tokens if t in STOPWORDS_IT]
    for tok in tokens_ordinati:
        cands = espandi_candidati(tok)
        for cand in cands:
            if cand in VERBI_CONIUGATI and cand not in verbi_visti:
                verbi_trovati.append(f"- {cand.upper()}: {VERBI_CONIUGATI[cand]}")
                verbi_visti.add(cand)
        for cand in cands:
            if cand in GLOSSARIO_IDX:
                for orig, trad, fonte in GLOSSARIO_IDX[cand][:2]:
                    chiave = f"{orig}->{trad}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {orig} -> {trad} [{fonte}]")
                        viste.add(chiave)
                break

    parole_chiave = set(tokens) - STOPWORDS_IT
    if not parole_chiave:
        parole_chiave = set(tokens)

    punteggi = []
    for ex in ESEMPI_WIKI:
        comuni = parole_chiave & ex["parole_it_norm"]
        if comuni:
            score = sum(len(w) for w in comuni) * ex.get("peso", 1)
            punteggi.append((score, ex))
    punteggi.sort(key=lambda x: x[0], reverse=True)
    return voci_trovate[:25], verbi_trovati[:6], [x[1] for x in punteggi[:5]]


def cerca_aiuti_lij_to_it(frase_lij: str):
    tokens = normalizza_zen(frase_lij).split()
    voci_trovate = []
    viste = set()
    verbi_trovati = []
    verbi_visti = set()

    for n in (4, 3, 2):
        for i in range(len(tokens) - n + 1):
            sub = " ".join(tokens[i:i + n])
            if sub in TIG_ZEN_FRASI_IDX:
                for zen_v, it_k in TIG_ZEN_FRASI_IDX[sub][:2]:
                    chiave = f"{zen_v}->{it_k}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {zen_v} = {it_k}")
                        viste.add(chiave)

    tokens_ordinati = sorted(
        [t for t in tokens if len(t) >= 2 and t not in STOPWORDS_LIJ],
        key=len,
        reverse=True,
    )
    for tok in tokens_ordinati:
        for var in espandi_zen_fuzzy(tok):
            if var in VERBI_LIJ_IDX:
                for it_v in VERBI_LIJ_IDX[var]:
                    if it_v not in verbi_visti:
                        verbi_trovati.append(f"- {it_v.upper()}: {VERBI_CONIUGATI[it_v]}")
                        verbi_visti.add(it_v)
            if var in TIG_ZEN_SINGOLI:
                for zen_v, it_k in TIG_ZEN_SINGOLI[var][:2]:
                    chiave = f"{zen_v}->{it_k}"
                    if chiave not in viste:
                        voci_trovate.append(f"- {zen_v} = {it_k}")
                        viste.add(chiave)
                break

    parole_chiave = set(tokens) - STOPWORDS_LIJ
    if not parole_chiave:
        parole_chiave = set(tokens)

    punteggi = []
    for ex in ESEMPI_WIKI:
        comuni = parole_chiave & ex["parole_lij_norm"]
        if comuni:
            score = sum(len(w) for w in comuni) * ex.get("peso", 1)
            punteggi.append((score, ex))
    punteggi.sort(key=lambda x: x[0], reverse=True)
    return voci_trovate[:25], verbi_trovati[:5], [x[1] for x in punteggi[:4]]


def traduci_it_to_lij_interno(client, testo_it: str) -> str:
    voci_glossario, verbi_info, esempi_wiki = cerca_aiuti_it_to_lij(testo_it)
    blocco_glossario = "\n".join(voci_glossario) if voci_glossario else "Nessuno."
    blocco_verbi = "\n".join(verbi_info) if verbi_info else "Nessuno."
    blocco_esempi = "\n".join(
        [f"- ITA: {e['it'][:260]}\n  ZENÉIZE: {e['lij'][:260]}" for e in esempi_wiki]
    ) if esempi_wiki else "Nessuno."

    prompt = f"""Coniugazioni ufficiali in Grafîa Ofiçiâ (SEGUILE ALLA LETTERA):
{blocco_verbi}

Lemmi dai dizionari (preferisci sempre la forma [TIG] se presente; coniuga i verbi e declina genere/plurale!):
{blocco_glossario}

Esempi paralleli in Grafîa Ofiçiâ:
{blocco_esempi}

Traduci dall'italiano al genovese (grafîa ofiçiâ) questa frase. Rispondi SOLO con la traduzione, senza commenti:
\"\"\"{testo_it}\"\"\""""

    try:
        risposta = client.models.generate_content(
            model="gemini-3.6-flash",
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION_IT_TO_LIJ,
                thinking_config=types.ThinkingConfig(thinking_level="low"),
            ),
        )
        return (risposta.text or "").strip()
    except Exception as e_flash:
        print(f"[3b] Fallback su gemini-3.5-flash-lite ({e_flash})", flush=True)
        risposta = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_INSTRUCTION_IT_TO_LIJ,
            ),
        )
        return (risposta.text or "").strip()


@app.post("/traduci")
def traduci(req: RichiestaTraduzione):
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=500, detail="Manca la chiave GEMINI_API_KEY")

    testo = req.testo.strip()
    if not testo:
        raise HTTPException(status_code=400, detail="Testo vuoto")

    t0 = time.time()
    print(f"\n[1] ({req.direzione}) Richiesta: {testo}", flush=True)
    client = get_client()

    if req.direzione == "lij_to_it":
        voci_glossario, verbi_info, esempi_wiki = cerca_aiuti_lij_to_it(testo)
        blocco_glossario = "\n".join(voci_glossario) if voci_glossario else "Nessuno."
        blocco_verbi = "\n".join(verbi_info) if verbi_info else "Nessuno."
        blocco_esempi = "\n".join(
            [f"- ZENÉIZE: {e['lij'][:260]}\n  ITA: {e['it'][:260]}" for e in esempi_wiki]
        ) if esempi_wiki else "Nessuno."
        prompt_it = f"""Coniugazioni in Grafîa Ofiçiâ:
{blocco_verbi}

Lemmi dal TIG/Dizionari:
{blocco_glossario}

Esempi:
{blocco_esempi}

Traduci in italiano naturale questa frase genovese. Rispondi SOLO con la traduzione in italiano:
\"\"\"{testo}\"\"\""""

        try:
            try:
                risposta_it = client.models.generate_content(
                    model="gemini-3.6-flash",
                    contents=prompt_it,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION_LIJ_TO_IT,
                        thinking_config=types.ThinkingConfig(thinking_level="minimal"),
                    ),
                )
            except Exception as e_flash:
                print(f"[3b] Fallback su gemini-3.5-flash-lite ({e_flash})", flush=True)
                risposta_it = client.models.generate_content(
                    model="gemini-3.5-flash-lite",
                    contents=prompt_it,
                    config=types.GenerateContentConfig(
                        system_instruction=SYSTEM_INSTRUCTION_LIJ_TO_IT,
                    ),
                )
            traduzione_it = (risposta_it.text or "").strip()

            grafia_corretta = traduci_it_to_lij_interno(client, traduzione_it) if traduzione_it else ""

            sec = round(time.time() - t0, 2)
            print(f"[2] Tradotto in {sec}s: {traduzione_it} | Grafia da ITA: {grafia_corretta}", flush=True)
            return {"traduzione": traduzione_it, "grafia_corretta": grafia_corretta}
        except Exception as e:
            print(f"[ERRORE] {e}", flush=True)
            raise HTTPException(status_code=500, detail=f"Errore Gemini: {e}")

    else:
        try:
            traduzione = traduci_it_to_lij_interno(client, testo)
            sec = round(time.time() - t0, 2)
            print(f"[2] Tradotto in {sec}s: {traduzione}", flush=True)
            return {"traduzione": traduzione, "grafia_corretta": ""}
        except Exception as e:
            print(f"[ERRORE] {e}", flush=True)
            raise HTTPException(status_code=500, detail=f"Errore Gemini: {e}")


@app.get("/cerca_tig")
def cerca_tig(q: str = "", verso: str = "it"):
    query = q.strip()
    if not query:
        return {"risultati": []}

    if verso == "lij":
        q_norm = re.sub(r"\s+", " ", normalizza_zen(query)).strip()
        lista = TIG_ZEN_LISTA
    else:
        q_norm = re.sub(r"\s+", " ", normalizza_it(query)).strip()
        lista = TIG_IT_LISTA

    esatti, prefissi, parziali = [], [], []
    for norm_str, it_k, zen_v in lista:
        voce = {"ita": it_k, "zen": zen_v}
        if norm_str == q_norm:
            esatti.append(voce)
        elif norm_str.startswith(q_norm):
            prefissi.append(voce)
        elif q_norm in norm_str:
            parziali.append(voce)

    risultati = (esatti + prefissi + parziali)[:35]
    return {"risultati": risultati}


@app.post("/correggi")
def salva_correzione(req: RichiestaCorrezione):
    file_corr = "correzioni.json"
    lista = []
    if os.path.exists(file_corr):
        try:
            with open(file_corr, "r", encoding="utf-8") as f:
                lista = json.load(f)
        except Exception:
            lista = []

    lista.append({
        "data": datetime.now().isoformat(timespec="seconds"),
        "direzione": req.direzione,
        "originale": req.originale,
        "traduzione_app": req.traduzione_app,
        "correzione_utente": req.correzione_utente,
    })

    with open(file_corr, "w", encoding="utf-8") as f:
        json.dump(lista, f, ensure_ascii=False, indent=2)

    if req.direzione == "it_to_lij":
        it_txt, lij_txt = req.originale, req.correzione_utente
    else:
        it_txt, lij_txt = req.correzione_utente, req.originale

    ESEMPI_WIKI.append({
        "titolo": "Correzione utente",
        "it": it_txt,
        "lij": lij_txt,
        "peso": 6,
        "parole_it_norm": set(normalizza_it(it_txt).split()) - STOPWORDS_IT,
        "parole_lij_norm": set(normalizza_zen(lij_txt).split()) - STOPWORDS_LIJ,
    })

    print(f"[CORREZIONE SALVATA E IMPARATA] {req.originale} -> {req.correzione_utente}", flush=True)
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)