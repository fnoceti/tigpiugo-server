import json
import os
import re
import time
from docx import Document
from pydantic import BaseModel
from google import genai
from google.genai import types

os.chdir(os.path.dirname(os.path.abspath(__file__)))

CARTELLA_MATERIALE = r"Q:\Programmi\App\Materiale"
FILE_GLOSSARIO = "mio_glossario.json"
FILE_ESEMPI = "miei_esempi.json"
FILE_PROCESSATI = "materiale_processati.json"
FILE_RIEPILOGO = "materiale_estratto_riepilogo.txt"

ESTENSIONI_IMG = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}

if not os.environ.get("GEMINI_API_KEY"):
    print("ERRORE: Manca la chiave GEMINI_API_KEY! Impostala prima nel terminale.")
    raise SystemExit(1)

if not os.path.exists(CARTELLA_MATERIALE):
    print(f"ERRORE: Non trovo la cartella '{CARTELLA_MATERIALE}'!")
    raise SystemExit(1)


class CoppiaEstratta(BaseModel):
    it: str
    lij: str


class RisultatoEstrazione(BaseModel):
    vocaboli: list[CoppiaEstratta]
    frasi: list[CoppiaEstratta]


SYSTEM_ESTRAZIONE = """Sei un linguista esperto di lingua genovese dell'Académia Ligùstica do Brénno (Grafîa Ofiçiâ, zeneize.net).
Devi estrarre materiale pulito per un dizionario/traduttore bilingue (Italiano <-> Zenéize in Grafîa Ofiçiâ).

Regole rigorose per il genovese ('lij'):
- Usa esclusivamente Grafîa Ofiçiâ: /u/ -> 'o'/'ó'/'ò'; /y/ -> 'u'; /ø/ -> 'eu'; /wa/ -> 'oa' (ægoa, léngoa, sêuxoa).
- Nessuna parola finisce in '-u' (si usa '-o', es. òmmo).
- Prima di 'p' e 'b' si scrive sempre 'n' (np/nb: scinpàtico, ténpo, canpàgna, gànba).
- 'æ' = e aperta lunga; 'ç' = s sorda davanti a e/i o in -çión; 'x' = j francese; 'z' = s sonora (câza, zenéize); 'nn-' = n velare intervocalica (lùnn-a, mænn-a).
- Se il testo genovese di partenza è già in Grafîa Ofiçiâ corretta, rispettane il lessico originale senza stravolgerlo.
- Non inventare frasi non presenti nel testo/immagine."""

client = genai.Client(http_options=types.HttpOptions(timeout=60000))


def carica_stato():
    gloss = {}
    if os.path.exists(FILE_GLOSSARIO):
        with open(FILE_GLOSSARIO, "r", encoding="utf-8") as f:
            gloss = json.load(f)

    esempi = []
    esempi_visti = set()
    if os.path.exists(FILE_ESEMPI):
        with open(FILE_ESEMPI, "r", encoding="utf-8") as f:
            esempi = json.load(f)
        for e in esempi:
            esempi_visti.add((e.get("it", "").strip().lower(), e.get("lij", "").strip().lower()))

    proc = set()
    if os.path.exists(FILE_PROCESSATI):
        with open(FILE_PROCESSATI, "r", encoding="utf-8") as f:
            proc = set(json.load(f))

    return gloss, esempi, esempi_visti, proc


def salva_stato(gloss, esempi, proc, nuovi_riepilogo):
    with open(FILE_GLOSSARIO, "w", encoding="utf-8") as f:
        json.dump(gloss, f, ensure_ascii=False, indent=2)
    with open(FILE_ESEMPI, "w", encoding="utf-8") as f:
        json.dump(esempi, f, ensure_ascii=False, indent=2)
    with open(FILE_PROCESSATI, "w", encoding="utf-8") as f:
        json.dump(sorted(proc), f, ensure_ascii=False, indent=2)
    if nuovi_riepilogo:
        with open(FILE_RIEPILOGO, "a", encoding="utf-8") as f:
            f.write("\n".join(nuovi_riepilogo) + "\n")


def chiama_gemini_con_riprova(contents, is_immagine=False):
    # Sui testi lunghi parte subito dal modello lampo; sulle immagini parte da 3.6-flash minimal
    modelli = ["gemini-3.6-flash", "gemini-3.5-flash-lite"] if is_immagine else ["gemini-3.5-flash-lite", "gemini-3.6-flash"]
    for tentativo in range(4):
        for mod in modelli:
            try:
                cfg_args = {
                    "system_instruction": SYSTEM_ESTRAZIONE,
                    "response_mime_type": "application/json",
                    "response_schema": RisultatoEstrazione,
                }
                if mod == "gemini-3.6-flash":
                    cfg_args["thinking_config"] = types.ThinkingConfig(thinking_level="minimal")

                risp = client.models.generate_content(
                    model=mod,
                    contents=contents,
                    config=types.GenerateContentConfig(**cfg_args),
                )
                return json.loads((risp.text or "{}").strip())
            except Exception as e:
                err_str = str(e)
                if "429" in err_str or "503" in err_str or "RESOURCE_EXHAUSTED" in err_str:
                    print(f"    Pausa 15s per limite traffico ({mod})...", flush=True)
                    time.sleep(15)
                else:
                    print(f"    Avviso con {mod}: {e}", flush=True)
                    time.sleep(2)
        time.sleep(4)
    raise RuntimeError("Impossibile ottenere risposta da Gemini dopo vari tentativi.")


def leggi_docx(percorso):
    doc = Document(percorso)
    blocchi = []
    for p in doc.paragraphs:
        t = re.sub(r"\s+", " ", p.text).strip()
        if t:
            blocchi.append(t)
    for tab in doc.tables:
        for riga in tab.rows:
            celle = [re.sub(r"\s+", " ", c.text).strip() for c in riga.cells if c.text.strip()]
            if celle:
                blocchi.append(" | ".join(celle))

    chunks = []
    corrente = []
    lun = 0
    for b in blocchi:
        if lun + len(b) > 1100 and corrente:
            chunks.append("\n".join(corrente))
            corrente = [b]
            lun = len(b)
        else:
            corrente.append(b)
            lun += len(b) + 1
    if corrente:
        chunks.append("\n".join(corrente))
    return chunks


def integra_risultato(dati, nome_fonte, gloss, esempi, esempi_visti):
    nuovi_v = 0
    nuovi_f = 0
    righe_log = []

    for v in dati.get("vocaboli", []):
        it = re.sub(r"\s+", " ", v.get("it", "")).strip().lower()
        lij = re.sub(r"\s+", " ", v.get("lij", "")).strip()
        if not it or not lij or len(it) < 2 or len(it.split()) > 5:
            continue
        if it in gloss:
            if lij not in gloss[it] and gloss[it].count(" | ") < 3:
                gloss[it] += f" | {lij}"
                nuovi_v += 1
                righe_log.append(f"[VOCABOLO] {it} -> {lij}")
        else:
            gloss[it] = lij
            nuovi_v += 1
            righe_log.append(f"[VOCABOLO] {it} -> {lij}")

    for fr in dati.get("frasi", []):
        it = re.sub(r"\s+", " ", fr.get("it", "")).strip()
        lij = re.sub(r"\s+", " ", fr.get("lij", "")).strip()
        if len(it) < 4 or len(lij) < 4:
            continue
        chiave = (it.lower(), lij.lower())
        if chiave not in esempi_visti:
            esempi.append({
                "titolo": f"Materiale ({nome_fonte})",
                "it": it[:260],
                "lij": lij[:260],
            })
            esempi_visti.add(chiave)
            nuovi_f += 1
            righe_log.append(f"[FRASE] ITA: {it} || ZEN: {lij}")

    return nuovi_v, nuovi_f, righe_log


if __name__ == "__main__":
    gloss, esempi, esempi_visti, proc = carica_stato()
    tot_v, tot_f = 0, 0

    tutti_file = []
    for root, _, files in os.walk(CARTELLA_MATERIALE):
        for fn in sorted(files):
            if fn.startswith("~$"):
                continue
            tutti_file.append(os.path.join(root, fn))

    print(f"Trovati {len(tutti_file)} file in '{CARTELLA_MATERIALE}'.", flush=True)

    for idx, full_path in enumerate(tutti_file, 1):
        rel = os.path.relpath(full_path, CARTELLA_MATERIALE)
        ext = os.path.splitext(full_path)[1].lower()

        if ext == ".doc":
            print(f"[{idx}/{len(tutti_file)}] SALTO {rel}: formato vecchio .doc (aprilo in Word -> Salva con nome .docx).", flush=True)
            continue

        if ext in ESTENSIONI_IMG:
            chiave_proc = f"IMG::{rel}"
            if chiave_proc in proc:
                print(f"[{idx}/{len(tutti_file)}] Già elaborata immagine {rel}, salto.", flush=True)
                continue

            print(f"[{idx}/{len(tutti_file)}] Leggo immagine {rel}...", flush=True)
            with open(full_path, "rb") as f:
                img_bytes = f.read()

            prompt_img = (
                "Leggi tutto il lessico e le eventuali frasi presenti in questa immagine "
                "(es. lessico della famiglia, vocaboli, modi di dire). "
                "Metti parole singole e brevi espressioni (1-4 parole italiane) in 'vocaboli' "
                "e eventuali frasi complete in 'frasi', con genovese in Grafîa Ofiçiâ."
            )
            dati = chiama_gemini_con_riprova(
                [types.Part.from_bytes(data=img_bytes, mime_type=ESTENSIONI_IMG[ext]), prompt_img],
                is_immagine=True,
            )
            nv, nf, log_r = integra_risultato(dati, rel, gloss, esempi, esempi_visti)
            proc.add(chiave_proc)
            salva_stato(gloss, esempi, proc, [f"=== {rel} ==="] + log_r)
            tot_v += nv
            tot_f += nf
            print(f"    -> +{nv} vocaboli, +{nf} frasi", flush=True)
            time.sleep(1.5)

        elif ext == ".docx":
            print(f"[{idx}/{len(tutti_file)}] Leggo documento {rel}...", flush=True)
            try:
                chunks = leggi_docx(full_path)
            except Exception as e:
                print(f"    ERRORE lettura {rel}: {e}", flush=True)
                continue

            for c_idx, chunk in enumerate(chunks, 1):
                chiave_proc = f"DOCX::{rel}::chunk_{c_idx}"
                if chiave_proc in proc:
                    continue

                print(f"    Elaboro parte {c_idx}/{len(chunks)} di {rel}...", flush=True)
                prompt_doc = (
                    "Analizza questo testo genovese (articolo o traduzione). "
                    "1) Dividilo in frasi/periodi brevi e naturali (circa 40-220 caratteri ciascuno) "
                    "in 'frasi' abbinando il testo genovese ('lij', in Grafîa Ofiçiâ) alla sua traduzione fedele in italiano ('it'). "
                    "2) Estrai eventuali vocaboli o locuzioni interessanti (1-4 parole) in 'vocaboli'.\n\n"
                    f"TESTO:\n{chunk}"
                )
                dati = chiama_gemini_con_riprova(prompt_doc, is_immagine=False)
                nv, nf, log_r = integra_risultato(dati, rel, gloss, esempi, esempi_visti)
                proc.add(chiave_proc)
                salva_stato(gloss, esempi, proc, [f"=== {rel} (parte {c_idx}) ==="] + log_r)
                tot_v += nv
                tot_f += nf
                print(f"    -> +{nv} vocaboli, +{nf} frasi", flush=True)
                time.sleep(1.5)

    print(f"\nFINITO! Aggiunti in tutto {tot_v} vocaboli e {tot_f} frasi.", flush=True)
    print(f"Puoi controllare tutto il materiale estratto aprendo '{FILE_RIEPILOGO}'.", flush=True)