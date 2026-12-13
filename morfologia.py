import re
import unicodedata


def norm_zen(s: str) -> str:
    t = unicodedata.normalize("NFKD", (s or "").lower().replace("æ", "ae").replace("ç", "c"))
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


def norm_it(s: str) -> str:
    t = unicodedata.normalize("NFKD", (s or "").lower())
    return "".join(c for c in t if not unicodedata.combining(c)).strip()


IRREG_MORFO = {
    "ommo": [("m.s.", "òmmo"), ("m.pl.", "òmmi")],
    "anno": [("m.s.", "ànno"), ("m.pl.", "ànni")],
    "ca": [("f.s.", "cà"), ("f.pl.", "cæ")],
    "caza": [("f.s.", "câza"), ("f.pl.", "câze")],
    "frae": [("m.s.", "fræ"), ("m.pl.", "fræ")],
    "seu": [("f.s.", "seu"), ("f.pl.", "seu")],
    "moae": [("f.s.", "moæ"), ("f.pl.", "moæ")],
    "poae": [("m.s.", "poæ"), ("m.pl.", "poæ")],
    "mae": [("m.s.", "mæ"), ("f.s.", "mæ"), ("m.pl.", "mæ"), ("f.pl.", "mæ")],
    "to": [("m.s.", "tò"), ("f.s.", "tò"), ("m.pl.", "tò"), ("f.pl.", "tò")],
    "so": [("m.s.", "sò"), ("f.s.", "sò"), ("m.pl.", "sò"), ("f.pl.", "sò")],
    "mei": [("m.s.", "méi"), ("f.pl.", "méie")],
    "pei": [("m.s.", "péi"), ("f.pl.", "péie")],
    "erbo": [("m.s.", "èrbo"), ("m.pl.", "èrboi")],
    "voxe": [("f.s.", "vôxe"), ("f.pl.", "vôxe")],
    "ciave": [("f.s.", "ciâve"), ("f.pl.", "ciâve")],
    "re": [("f.s.", "rê"), ("f.pl.", "rê")],
    "fi": [("m.s.", "fî"), ("m.pl.", "fî")],
    "di": [("m.s.", "dî"), ("m.pl.", "dî")],
    "man": [("f.s.", "màn"), ("f.pl.", "màn")],
    "neutte": [("f.s.", "néutte"), ("f.pl.", "néutte")],
    "donna": [("f.s.", "dònna"), ("f.pl.", "dònne")],
    "can": [("m.s.", "càn"), ("m.pl.", "chén")],
    "pan": [("m.s.", "pàn"), ("m.pl.", "pàn")],
    "cheu": [("m.s.", "cheu"), ("m.pl.", "cheu")],
    "fraze": [("f.s.", "frâze"), ("f.pl.", "frâxi")],
    "euvo": [("m.s.", "êuvo"), ("f.pl.", "êuve")],
    "dio": [("m.s.", "dîo"), ("f.pl.", "dîe")],
    "lerfo": [("m.s.", "lèrfo"), ("f.pl.", "lèrfe")],
    "zenoggio": [("m.s.", "zenóggio"), ("f.pl.", "zenógge")],
    "carcagno": [("m.s.", "carcàgno"), ("f.pl.", "carcàgne")],
    "brasso": [("m.s.", "bràsso"), ("f.pl.", "bràsse")],
    "osso": [("m.s.", "òsso"), ("f.pl.", "òsse")],
    "pa": [("m.s.", "pâ"), ("f.pl.", "poæa")],
    "centana": [("m.s.", "çentanâ"), ("f.pl.", "çentanæa")],
    "miggia": [("m.s.", "miggiâ"), ("f.pl.", "miggiæa")],
    "figgeu": [("m.s.", "figgeu"), ("f.s.", "figgêua"), ("m.pl.", "figgeu"), ("f.pl.", "figgêue")],
    "figeu": [("m.s.", "figeu"), ("f.s.", "figêua"), ("m.pl.", "figeu"), ("f.pl.", "figêue")],
    "amigo": [("m.s.", "amîgo"), ("f.s.", "amîga"), ("m.pl.", "amîxi"), ("f.pl.", "amîghe")],
    "amiga": [("m.s.", "amîgo"), ("f.s.", "amîga"), ("m.pl.", "amîxi"), ("f.pl.", "amîghe")],
    "nemigo": [("m.s.", "nemîgo"), ("f.s.", "nemîga"), ("m.pl.", "nemîxi"), ("f.pl.", "nemîghe")],
    "bon": [("m.s.", "bòn"), ("f.s.", "bónn-a"), ("m.pl.", "boìn"), ("f.pl.", "bónn-e")],
    "bello": [("m.s.", "bèllo"), ("f.s.", "bèlla"), ("m.pl.", "bèlli"), ("f.pl.", "bèlle")],
    "grande": [("m.s.", "grànde"), ("f.s.", "grànde"), ("m.pl.", "gràndi"), ("f.pl.", "gràndi")],
    "picin": [("m.s.", "picìn"), ("f.s.", "picìnn-a"), ("m.pl.", "picìn"), ("f.pl.", "picìnn-e")],
}

NON_NOMI_IT = {
    "anche", "sempre", "oggi", "ieri", "domani", "adesso", "ora", "qui", "qua", "la", "li", "dove",
    "come", "quando", "perche", "molto", "poco", "tanto", "troppo", "piu", "meno", "bene", "male",
    "subito", "presto", "tardi", "forse", "quasi", "gia", "ancora", "mai", "niente", "nulla", "tutto",
    "con", "senza", "sopra", "sotto", "dentro", "fuori", "prima", "dopo", "contro", "verso", "tra", "fra",
    "su", "per", "di", "da", "in", "a", "che", "chi", "cui", "se", "ma", "o", "e", "ne", "non", "si", "no",
    "ciao", "grazie", "prego", "buongiorno", "buonasera", "buonanotte", "almeno", "allora", "ormai",
    "dunque", "infatti", "invece", "piuttosto", "magari", "davvero", "ecco", "pure", "pero", "solo",
    "uno", "due", "tre", "quattro", "cinque", "sei", "sette", "otto", "nove", "dieci", "cento", "mille",
}

SINGOLARE_SOLO_IT = {
    "acqua", "aria", "fame", "sete", "sonno", "caldo", "freddo", "salute", "pace", "giustizia",
    "liberta", "verita", "bonta", "cattiveria", "felicita", "tristezza", "rabbia", "paura", "coraggio",
    "speranza", "fiducia", "pazienza", "noia", "stanchezza", "oro", "argento", "ferro", "rame",
    "piombo", "stagno", "bronzo", "vetro", "legno", "carta", "sangue", "latte", "burro", "olio",
    "aceto", "sale", "pepe", "zucchero", "caffe", "te", "miele", "farina", "riso", "grano", "mais",
    "fieno", "neve", "pioggia", "grandine", "nebbia", "vento", "ghiaccio", "fuoco", "fumo", "polvere",
    "fango", "sabbia", "musica", "storia", "geografia", "matematica", "chimica", "fisica", "biologia",
    "filosofia", "religione", "poverta", "ricchezza", "gioventu", "vecchiaia", "infanzia", "morte",
    "nascita", "buio", "silenzio", "roba", "gente", "folla", "umanita", "prossimo", "nord", "sud",
    "est", "ovest", "ponente", "levante", "equatore", "oriente", "fogliame",
    "vaiolo", "malaria", "morbillo", "tosse", "tifo",
    "gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre", "novembre", "dicembre",
}

MASCHILI_IN_A_IT = {
    "problema", "sistema", "tema", "poeta", "papa", "programma", "clima", "panorama", "cinema",
    "dramma", "teorema", "schema", "lemma", "pilota", "artista", "turista", "giornalista", "pianeta",
    "telegramma", "diadema", "dilemma", "enigma", "fantasma", "pigiama", "stemma", "trauma", "aroma",
    "collega", "geometra", "monarca", "gorilla",
}
FEMMINILI_IN_O_IT = {"mano", "radio", "foto", "moto", "auto", "eco"}
PLURALI_SOLO_F_IT = {"forbici", "nozze", "stoviglie", "mutande", "feci"}
PLURALI_SOLO_M_IT = {"pantaloni", "occhiali", "baffi", "calzoni", "dintorni", "visceri", "soldi", "denari"}
NOUNS_IN_OSO_IT = {"riposo", "sposo", "colosso", "maroso"}

AGGETTIVI_COMUNI_IT = {
    "alto", "basso", "bello", "brutto", "buono", "cattivo", "grande", "piccolo", "lungo", "corto",
    "largo", "stretto", "nuovo", "vecchio", "giovane", "anziano", "ricco", "povero", "caro", "chiaro",
    "scuro", "bianco", "nero", "rosso", "verde", "giallo", "azzurro", "blu", "grigio", "marrone",
    "pulito", "sporco", "caldo", "freddo", "tiepido", "vero", "falso", "giusto", "sbagliato",
    "contento", "felice", "triste", "stanco", "malato", "sano", "vivo", "morto", "forte", "debole",
    "duro", "morbido", "tenero", "dolce", "amaro", "salato", "pieno", "vuoto", "aperto", "chiuso",
    "vicino", "lontano", "facile", "difficile", "leggero", "pesante", "veloce", "lento", "svelto",
    "primo", "secondo", "terzo", "ultimo", "stesso", "altro", "tutto", "certo", "sicuro", "pronto",
    "libero", "solo", "intero", "pazzo", "matto", "furbo", "sciocco", "bravo", "gentile", "simpatico",
    "antipatico", "genovese", "italiano", "ligure", "antico", "moderno", "strano", "normale",
}


def _applica_idem(coppie: list, gruppo: int = 0):
    visti, out = set(), []
    for label, val in coppie:
        v_clean = (val or "").strip()
        if not v_clean:
            continue
        chiave = v_clean.lower()
        if chiave in visti:
            out.append({"label": label, "val": "idem", "idem": True, "gruppo": gruppo})
        else:
            visti.add(chiave)
            out.append({"label": label, "val": v_clean, "idem": False, "gruppo": gruppo})
    return out


def _plurale_m(w: str, is_part_o_agg: bool = False) -> str:
    if norm_zen(w) == "ommo":
        return "òmmi"
    # Invarianti per regola Bampi
    if w.endswith(("æ", "æn", "ê", "è", "éi", "én", "eu", "i", "î", "ìn", "in", "ò", "ù", "û")):
        return w
    if w.endswith(("à", "â")):
        return w[:-1] + "æ"
    if w.endswith(("àn", "an")):
        return w[:-2] + "én"
    if w.endswith(("aize", "eize")):
        return w[:-2] + "xi"
    if w.endswith("òu"):
        return (w[:-2] + "æ") if is_part_o_agg else (w[:-2] + "oéi")
    if w.endswith("ou"):
        return w[:-2] + "ai"
    if w.endswith("îo"):
        return w[:-1] + "i"
    if w.endswith("io") and len(w) > 3:
        rad = w[:-2]
        if rad[-1] in "bcdfglmnpqrstvz":
            return rad + rad[-1] + "i"
        return rad + "i"
    if w.endswith("co"):
        return w[:-2] + "chi"
    if w.endswith("go"):
        return w[:-2] + "ghi"
    if re.search(r"[aeiouàèéìòóùâêîôû]zo$", w):
        return w[:-2] + "xi"
    if w.endswith("o"):
        return w[:-1] + "i"
    if w.endswith("ô"):
        return w[:-1] + "oî"
    if w.endswith(("ón", "òn")):
        return w[:-2] + "oìn"
    if w.endswith(("ùn", "un")):
        return w[:-2] + "uìn"
    if w.endswith("e"):
        return w[:-1] + "i"
    return w


def _femminile_da_m(w: str, it_norm: str = "") -> str:
    if w.endswith("â"):
        return w[:-1] + "æa"
    if w.endswith("ê"):
        return w + "a"
    if w.endswith("eu"):
        return w[:-2] + "êua"
    if w.endswith("ô"):
        return w + "a"
    if w.endswith("òu"):
        return (w[:-2] + "éuia") if it_norm.endswith("tore") else (w[:-2] + "â")
    if w.endswith("ìn"):
        return w[:-2] + "ìnn-a"
    if w.endswith("àn"):
        return w[:-2] + "ànn-a"
    if w.endswith("ón"):
        return w[:-2] + "ónn-a"
    if w.endswith("òn"):
        return w[:-2] + "ònn-a"
    if w.endswith("o"):
        return w[:-1] + "a"
    return w


def _plurale_f(w: str) -> str:
    if w.endswith("ca"):
        return w[:-2] + "che"
    if w.endswith("ga"):
        return w[:-2] + "ghe"
    if w.endswith(("cia", "gia")):
        return w[:-2] + "e"
    if w.endswith("a"):
        return w[:-1] + "e"
    if w.endswith(("â", "à")):
        return w[:-1] + "æ"
    if w.endswith("eize"):
        return w[:-2] + "xi"
    if w.endswith("ón"):
        return w[:-2] + "oìn"
    # Femminili in -e, -æ, -i, -î, -ù, -û, -eu restano invariati (frâze -> frâxi già in IRREG_MORFO)
    return w


def _forme_per_singola_parola(parola: str, it_base: str, it_norm: str, tag_str: str, gruppo: int = 0):
    n_prim = norm_zen(parola)
    if n_prim in IRREG_MORFO:
        return _applica_idem(IRREG_MORFO[n_prim], gruppo=gruppo)

    inv = "inv" in tag_str
    solo_pl = bool(re.search(r"\bpl\b", tag_str))
    is_agg = "smf" in tag_str or "agg" in tag_str or (
        not tag_str
        and (
            it_norm in AGGETTIVI_COMUNI_IT
            or (it_norm.endswith(("oso", "abile", "ibile", "evole", "esco", "ivo", "issimo")) and it_norm not in NOUNS_IN_OSO_IT)
        )
    )

    coppie = []
    if is_agg:
        ms = parola
        fs = ms if inv else _femminile_da_m(ms, it_norm)
        mpl = ms if inv else _plurale_m(ms, is_part_o_agg=True)
        fpl = fs if inv else _plurale_f(fs)
        coppie = [("m.s.", ms), ("f.s.", fs), ("m.pl.", mpl), ("f.pl.", fpl)]
    elif it_norm in SINGOLARE_SOLO_IT:
        if re.search(r"\b(?:sf|f)\b", tag_str) or (not tag_str and ((it_base.endswith(("a", "à")) and it_norm not in MASCHILI_IN_A_IT) or parola.endswith(("a", "â", "æ")))):
            coppie = [("f.s.", parola)]
        else:
            coppie = [("m.s.", parola)]
    elif re.search(r"\b(?:sm|m)\b", tag_str):
        coppie = [("m.pl.", parola)] if solo_pl else [("m.s.", parola), ("m.pl.", parola if inv else _plurale_m(parola))]
    elif re.search(r"\b(?:sf|f)\b", tag_str):
        coppie = [("f.pl.", parola)] if solo_pl else [("f.s.", parola), ("f.pl.", parola if inv else _plurale_f(parola))]
    elif not tag_str:
        if it_norm in PLURALI_SOLO_F_IT:
            coppie = [("f.pl.", parola)]
        elif it_norm in PLURALI_SOLO_M_IT:
            coppie = [("m.pl.", parola)]
        elif (it_base.endswith(("a", "à")) and it_norm not in MASCHILI_IN_A_IT) or it_norm.endswith(
            ("zione", "sione", "gione", "trice", "ta", "tu", "forte", "notte", "parte", "arte", "morte", "sorte", "pelle", "luce", "voce", "chiave", "nave", "neve", "febbre", "fame", "sete", "gente")
        ) or parola.endswith(("a", "â", "æ")):
            coppie = [("f.s.", parola), ("f.pl.", _plurale_f(parola))]
        elif it_norm in FEMMINILI_IN_O_IT:
            coppie = [("f.s.", parola), ("f.pl.", _plurale_f(parola))]
        elif it_base.endswith(("o", "e")) or parola.endswith(("o", "ô", "òu", "ón", "òn", "ìn", "àn", "ê", "é")):
            coppie = [("m.s.", parola), ("m.pl.", _plurale_m(parola))]

    return _applica_idem(coppie, gruppo=gruppo)


def analizza_voce(it_key: str, zen_val: str, tabelle_verbi: dict, verbi_coniugati: dict):
    it_raw_clean = re.sub(r"/\d+\b", "", it_key).strip()
    it_base = it_raw_clean.lower()
    it_norm = norm_it(it_base)
    zen_low = zen_val.lower()

    varianti = [re.sub(r"\([^)]*\)", "", p).strip() for p in re.split(r"[|,;/]", zen_val)]
    varianti = [v for v in varianti if v]
    if not varianti:
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": []}

    prima_zen = varianti[0]
    parole_prima = prima_zen.split()

    if len(parole_prima) == 1:
        parola_v = parole_prima[0].strip()
        tag_verbo = bool(re.search(r"\(\s*(?:v|va|vn|vr|vt|vi|vtr|vintr|vrif|imp)\b", zen_low))
        it_verbo = it_base in verbi_coniugati or bool(re.search(r"(?:are|ere|ire|arsi|ersi|irsi|rre)$", it_base))
        tabelle_norm = {norm_zen(k) for k in tabelle_verbi}
        ha_desinenza_v = bool(re.search(r"(?:â|éi|î|e|âse|êise|îse|ése|ese)$", parola_v.lower()))
        if tag_verbo or (it_verbo and (norm_zen(parola_v) in tabelle_norm or ha_desinenza_v)):
            return {"is_verbo": True, "verbo_zen": parola_v, "verbo_it": it_base, "forme": []}

    if it_raw_clean[:1].isupper() or any(v[:1].isupper() for v in varianti):
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": []}
    if " " in it_norm or it_norm in NON_NOMI_IT or it_norm.endswith(("mente", "ando", "endo")):
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": []}
    if any(len(v.split()) > 2 for v in varianti) or any(ch in zen_val for ch in (":", "?", "!")):
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": []}

    m_espl = re.search(r"([A-Za-zÀ-ÿ'’\-]+)\s*\(\s*m\s*\)", zen_val, re.IGNORECASE)
    f_espl = re.search(r"([A-Za-zÀ-ÿ'’\-]+)\s*\(\s*f\s*\)", zen_val, re.IGNORECASE)
    if m_espl and f_espl:
        ms, fs = m_espl.group(1).strip(), f_espl.group(1).strip()
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": _applica_idem([("m.s.", ms), ("f.s.", fs), ("m.pl.", _plurale_m(ms)), ("f.pl.", _plurale_f(fs))], gruppo=0)}

    tags = [t.strip().lower() for t in re.findall(r"\(([^)]+)\)", zen_val)]
    tag_str = " ".join(tags)
    if any(x in tag_str for x in ("avv", "prep", "cong", "inter", "pron", "escl", "num", "loc")):
        return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": []}

    forme_tutte = []
    viste_var = set()
    gruppo_idx = 0
    for v in varianti[:3]:
        if len(v.split()) != 1:
            continue
        vn = v.lower()
        if vn in viste_var:
            continue
        viste_var.add(vn)
        forme_v = _forme_per_singola_parola(v, it_base, it_norm, tag_str, gruppo=gruppo_idx)
        if forme_v:
            gruppo_idx += 1
        forme_tutte.extend(forme_v)

    return {"is_verbo": False, "verbo_zen": "", "verbo_it": "", "forme": forme_tutte}


def _formatta_righe_tempo(raw: str, is_imperativo: bool = False):
    t = re.sub(r"\s+", " ", (raw or "").strip())
    if not t:
        return []
    if is_imperativo:
        t_clean = t.replace("......", "").strip(" ,")
        if "," in t_clean:
            return [{"p": "•", "v": x.strip()} for x in t_clean.split(",") if x.strip()]
        t_clean = re.sub(r"(\b(?:ti|noî|niâtri|voî|viâtri|lô)\b)\s+(?=\S)", r"\1|", t_clean, flags=re.IGNORECASE)
        return [{"p": "•", "v": p.strip()} for p in t_clean.split("|") if p.strip()]

    prot = re.sub(r"\bti\s+ti\b", "ti__ti", t, flags=re.IGNORECASE)
    prot = re.sub(
        r"(?:^|,\s*|\s+)((?:che\s+)?(?:mi|ti__ti|ti|lê|noî|niâtri|voî|viâtri|lô)\b)",
        r"|\1",
        prot,
        flags=re.IGNORECASE,
    )
    pezzi = [p.strip(" ,|") for p in prot.split("|") if p.strip(" ,|")]
    righe = []
    for pz in pezzi:
        pz = pz.replace("ti__ti", "ti ti")
        che_pref = "Che " if pz.lower().startswith("che ") else ""
        corpo = pz[4:].strip() if che_pref else pz

        m_mi = re.match(r"^mi\s+(.+)$", corpo, re.IGNORECASE)
        m_ti2 = re.match(r"^ti\s+ti\s+(.+)$", corpo, re.IGNORECASE)
        m_ti1 = re.match(r"^ti\s+(.+)$", corpo, re.IGNORECASE)
        m_le = re.match(r"^lê\s+(?:(o/a|o|a)\s+)?(.+)$", corpo, re.IGNORECASE)
        m_noi = re.match(r"^(?:noî|niâtri)\s+(.+)$", corpo, re.IGNORECASE)
        m_voi = re.match(r"^(?:voî|viâtri)\s+(.+)$", corpo, re.IGNORECASE)
        m_lo = re.match(r"^lô\s+(.+)$", corpo, re.IGNORECASE)

        if m_mi:
            righe.append({"p": f"{che_pref}Mi –", "v": m_mi.group(1).strip()})
        elif m_ti2:
            righe.append({"p": f"{che_pref}Ti – ti", "v": m_ti2.group(1).strip()})
        elif m_ti1:
            righe.append({"p": f"{che_pref}Ti –", "v": m_ti1.group(1).strip()})
        elif m_le:
            cl = (m_le.group(1) or "").strip()
            p_str = f"{che_pref}Lê – {cl}".strip() if cl else f"{che_pref}Lê –"
            righe.append({"p": p_str, "v": m_le.group(2).strip()})
        elif m_noi:
            righe.append({"p": f"{che_pref}Niâtri –", "v": m_noi.group(1).strip()})
        elif m_voi:
            righe.append({"p": f"{che_pref}Viâtri –", "v": m_voi.group(1).strip()})
        elif m_lo:
            righe.append({"p": f"{che_pref}Lô –", "v": m_lo.group(1).strip()})
        else:
            righe.append({"p": "", "v": pz})
    return righe


def _arricchisci_tabella(tab: dict):
    out = dict(tab)
    part = re.split(r"\*{3,}", (tab.get("participio") or ""))[0].strip()
    out["participio"] = part
    out["indicativo_righe"] = {k: _formatta_righe_tempo(v) for k, v in (tab.get("indicativo") or {}).items()}
    out["congiuntivo_righe"] = {k: _formatta_righe_tempo(v) for k, v in (tab.get("congiuntivo") or {}).items()}
    out["condizionale_righe"] = {k: _formatta_righe_tempo(v) for k, v in (tab.get("condizionale") or {}).items()}
    imp = (tab.get("imperativo") or "").strip()
    out["imperativo_righe"] = _formatta_righe_tempo(imp, is_imperativo=True) if imp else []
    return out


def coniuga_verbo(verbo_zen: str, verbo_it: str, tabelle_verbi: dict, verbi_coniugati: dict):
    z_clean = (verbo_zen or "").strip().lower()
    z_norm = norm_zen(z_clean)
    it_clean = (verbo_it or "").strip().lower()

    for k, tab in tabelle_verbi.items():
        if norm_zen(k) == z_norm or (" - " in k and z_norm in [norm_zen(x) for x in k.split(" - ")]):
            return _arricchisci_tabella(tab)

    rad_ton, is_isc = None, False
    par = verbi_coniugati.get(it_clean, "")
    m_p = re.search(r"mi\s+([A-Za-zÀ-ÿ'’\-]+)", par)
    if m_p:
        p1 = m_p.group(1).strip()
        if p1.endswith("ìscio"):
            is_isc = True
        elif p1.endswith("o") and len(p1) > 2:
            rad_ton = p1[:-1]
    if "-isc-" in par or "iscio" in par:
        is_isc = True

    if not z_clean:
        return None

    tab = None
    if z_clean.endswith("â"):
        rad, rt = z_clean[:-1], rad_ton or z_clean[:-1]
        rad_ei = (rad + "h") if rad.endswith(("c", "g")) else rad
        rt_ei = (rt + "h") if rt.endswith(("c", "g")) else rt
        if rad.endswith("i"):
            rad_ei, rt_ei = rad[:-1], rt[:-1]
        tab = {
            "zen": z_clean,
            "indicativo": {
                "Presente": f"mi {rt}o, ti ti {rt_ei}i, lê o/a {rt}a, noî {rad_ei}émmo, voî {rad}æ, lô {rt}an",
                "Imperfetto": f"mi {rad}âva, ti ti {rad}âvi, lê o/a {rad}âva, noî {rad}âvimo, voî {rad}âvi, lô {rad}âvan",
                "Futuro": f"mi {rad_ei}iö, ti ti {rad_ei}iæ, lê o/a {rad_ei}iâ, noî {rad_ei}iêmo, voî {rad_ei}iéi, lô {rad_ei}iàn",
            },
            "congiuntivo": {
                "Presente": f"che mi {rt_ei}e, che ti ti {rt_ei}i, che lê o/a {rt_ei}e, che noî {rad_ei}émmo, che voî {rad}æ, che lô {rt}an",
                "Imperfetto": f"che mi {rad}ésse, che ti ti {rad}ésci, che lê o/a {rad}ésse, che noî {rad}éscimo, che voî {rad}ésci, che lô {rad}ésan",
            },
            "condizionale": {"Presente": f"mi {rad_ei}iéiva / {rad_ei}iæ, ti ti {rad_ei}iêsci, lê o/a {rad_ei}iéiva / {rad_ei}iæ, noî {rad_ei}iêscimo, voî {rad_ei}iêsci, lô {rad_ei}iéivan"},
            "imperativo": f"{rt}a ti, ch'o/a {rt_ei}e lê, {rad_ei}émmo noî, {rad}æ voî, che {rt}an lô",
            "infinito": z_clean, "gerundio": f"{rad}àndo", "participio": f"Passato: {rad}òu / {rad}â / {rad}æ",
        }
    elif z_clean.endswith("î"):
        rad, rt = z_clean[:-1], rad_ton or z_clean[:-1]
        if is_isc:
            tab = {
                "zen": z_clean,
                "indicativo": {
                    "Presente": f"mi {rad}ìscio, ti ti {rad}ìsci, lê o/a {rad}ìsce, noî {rad}ìmmo, voî {rad}î, lô {rad}ìscian",
                    "Imperfetto": f"mi {rad}îva, ti ti {rad}îvi, lê o/a {rad}îva, noî {rad}îvimo, voî {rad}îvi, lô {rad}îvan",
                    "Futuro": f"mi {rad}iö, ti ti {rad}iæ, lê o/a {rad}iâ, noî {rad}iêmo, voî {rad}iéi, lô {rad}iàn",
                },
                "congiuntivo": {
                    "Presente": f"che mi {rad}ìsce, che ti ti {rad}ìsci, che lê o/a {rad}ìsce, che noî {rad}ìmmo, che voî {rad}î, che lô {rad}ìscian",
                    "Imperfetto": f"che mi {rad}ìsse, che ti ti {rad}ìsci, che lê o/a {rad}ìsse, che noî {rad}ìscimo, che voî {rad}ìsci, che lô {rad}ìsan",
                },
                "condizionale": {"Presente": f"mi {rad}iéiva / {rad}iæ, ti ti {rad}iêsci, lê o/a {rad}iéiva, noî {rad}iêscimo, voî {rad}iêsci, lô {rad}iéivan"},
                "imperativo": f"{rad}ìsci ti, ch'o/a {rad}ìsce lê, {rad}ìmmo noî, {rad}î voî, che {rad}ìscian lô",
                "infinito": z_clean, "gerundio": f"{rad}ìndo", "participio": f"Passato: {rad}îo / {rad}îa / {rad}îi / {rad}îe",
            }
        else:
            tab = {
                "zen": z_clean,
                "indicativo": {
                    "Presente": f"mi {rt}o, ti ti {rt}i, lê o/a {rt}e, noî {rad}ìmmo, voî {rad}î, lô {rt}an",
                    "Imperfetto": f"mi {rad}îva, ti ti {rad}îvi, lê o/a {rad}îva, noî {rad}îvimo, voî {rad}îvi, lô {rad}îvan",
                    "Futuro": f"mi {rad}iö, ti ti {rad}iæ, lê o/a {rad}iâ, noî {rad}iêmo, voî {rad}iéi, lô {rad}iàn",
                },
                "congiuntivo": {
                    "Presente": f"che mi {rt}e, che ti ti {rt}i, che lê o/a {rt}e, che noî {rad}ìmmo, che voî {rad}î, che lô {rt}an",
                    "Imperfetto": f"che mi {rad}ìsse, che ti ti {rad}ìsci, che lê o/a {rad}ìsse, che noî {rad}ìscimo, che voî {rad}ìsci, che lô {rad}ìsan",
                },
                "condizionale": {"Presente": f"mi {rad}iéiva / {rad}iæ, ti ti {rad}iêsci, lê o/a {rad}iéiva, noî {rad}iêscimo, voî {rad}iêsci, lô {rad}iéivan"},
                "imperativo": f"{rt}i ti, ch'o/a {rt}e lê, {rad}ìmmo noî, {rad}î voî, che {rt}an lô",
                "infinito": z_clean, "gerundio": f"{rad}ìndo", "participio": f"Passato: {rad}îo / {rad}îa / {rad}îi / {rad}îe",
            }
    elif z_clean.endswith(("éi", "e")):
        rad = z_clean[:-2] if z_clean.endswith("éi") else z_clean[:-1]
        rt = rad_ton or rad
        tab = {
            "zen": z_clean,
            "indicativo": {
                "Presente": f"mi {rt}o, ti ti {rt}i, lê o/a {rt}e, noî {rad}émmo, voî {rad}éi, lô {rt}an",
                "Imperfetto": f"mi {rad}éiva, ti ti {rad}éivi, lê o/a {rad}éiva, noî {rad}éivimo, voî {rad}éivi, lô {rad}éivan",
                "Futuro": f"mi {rad}iö, ti ti {rad}iæ, lê o/a {rad}iâ, noî {rad}iêmo, voî {rad}iéi, lô {rad}iàn",
            },
            "congiuntivo": {
                "Presente": f"che mi {rt}e, che ti ti {rt}i, che lê o/a {rt}e, che noî {rad}émmo, che voî {rad}éi, che lô {rt}an",
                "Imperfetto": f"che mi {rad}ésse, che ti ti {rad}ésci, che lê o/a {rad}ésse, che noî {rad}éscimo, che voî {rad}ésci, che lô {rad}ésan",
            },
            "condizionale": {"Presente": f"mi {rad}iéiva / {rad}iæ, ti ti {rad}iêsci, lê o/a {rad}iéiva, noî {rad}iêscimo, voî {rad}iêsci, lô {rad}iéivan"},
            "imperativo": f"{rt}i ti, ch'o/a {rt}e lê, {rad}émmo noî, {rad}éi voî, che {rt}an lô",
            "infinito": z_clean, "gerundio": f"{rad}éndo", "participio": f"Passato: {rad}ûo / {rad}ûa / {rad}ûi / {rad}ûe",
        }

    return _arricchisci_tabella(tab) if tab else None