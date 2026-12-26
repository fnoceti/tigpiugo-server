import json
import re
import time
from google import genai
from pydantic import BaseModel

client = genai.Client()

class VoceCompleta(BaseModel):
    id: int
    grafia_oficia: str
    traduzione_letterale: str
    traduzione_senso: str

file_path = r"Q:\Programmi\App\server_zeneize\modi_di_dire_finale.json"

with open(file_path, "r", encoding="utf-8") as f:
    dati = json.load(f)

def pulisci_template(testo):
    if not testo:
        return ""
    testo = re.sub(r"\{\{(?:spiegazione|NDR)\|([^}]+)\}\}", r" (\1)", testo, flags=re.IGNORECASE)
    testo = re.sub(r"\{\{sic\|([^}]+)\}\}", r"\1", testo, flags=re.IGNORECASE)
    return re.sub(r"\s+", " ", testo).strip()

prompt_sistema = """
Sei un linguista specializzato in lingua genovese e nella Grafîa Ofiçiâ dell'Académia Ligùstica do Brénno (zeneize.net).
Per ciascun elemento della lista fornita, restituisci:
- 'id': lo stesso id ricevuto in ingresso.
- 'grafia_oficia': trascrizione rigorosa in Grafîa Ofiçiâ (usando correttamente æ, ç, eu, ou, -nn-, accenti ò/ó, è/é, î, û). Se l'originale è in italiano regionale, convertilo nella forma autentica genovese.
- 'traduzione_letterale': traduzione fedele parola per parola in italiano.
- 'traduzione_senso': significato figurato o equivalente idiomatico in italiano chiaro.
"""

da_elaborare = [item for item in dati if item["id"] != 6 and not (item.get("grafia_oficia") and item.get("traduzione_letterale"))]
print(f"Rimangono {len(da_elaborare)} voci da elaborare...")

batch_size = 10
for i in range(0, len(da_elaborare), batch_size):
    blocco = da_elaborare[i:i + batch_size]
    payload = [
        {
            "id": x["id"],
            "genovese_originale": pulisci_template(x["genovese_originale"]),
            "note_esistenti": pulisci_template(x["traduzione_senso"])
        }
        for x in blocco
    ]

    while True:
        try:
            response = client.models.generate_content(
                model="gemini-3.5-flash-lite",
                contents=json.dumps(payload, ensure_ascii=False),
                config={
                    "system_instruction": prompt_sistema,
                    "response_mime_type": "application/json",
                    "response_schema": list[VoceCompleta],
                },
            )
            risultati = json.loads(response.text)
            mappa_ris = {r["id"]: r for r in risultati}

            for item in blocco:
                if item["id"] in mappa_ris:
                    r = mappa_ris[item["id"]]
                    item["genovese_originale"] = pulisci_template(item["genovese_originale"])
                    item["grafia_oficia"] = r["grafia_oficia"]
                    item["traduzione_letterale"] = r["traduzione_letterale"]
                    item["traduzione_senso"] = r["traduzione_senso"]
                    item["licenza"] = "CC BY-SA 4.0"
                    item["stato_verifica"] = "elaborato_ai"
                    print(f"[{item['id']}] {item['grafia_oficia']}")

            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(dati, f, ensure_ascii=False, indent=2)

            time.sleep(5)
            break
        except Exception as e:
            if "429" in str(e):
                print("Limite raggiunto, attendo 30 secondi...")
                time.sleep(30)
            else:
                raise e

print("Elaborazione completata con successo!")
