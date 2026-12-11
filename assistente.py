"""Assistente delle prenotazioni: capisce una frase in italiano (scritta o dettata a voce) e ne ricava i dati
di una prenotazione. Gratis e senza servizi esterni (scelta di Ed, 9/12/2026): solo regole fisse, quindi
prima di salvare il cruscotto mostra sempre cosa ha capito e chiede quello che manca.

Esempi che capisce:
  "Mario Rossi, Panorama dal 24 al 27 dicembre, 4 persone, telefono 333 123 4567"
  "prenota Isotta per la signora Bianchi dal 30 dicembre al 2 gennaio, 2 adulti e 1 bambino"
  "domani per 3 notti al Bucaneve a nome di Luca Verdi, da confermare"
Nessuna interfaccia qui: la chat è in cruscotto.py (pagina_assistente).
"""
from __future__ import annotations

import datetime as dt
import difflib
import re
import unicodedata

MESI = {"gennaio": 1, "febbraio": 2, "marzo": 3, "aprile": 4, "maggio": 5, "giugno": 6, "luglio": 7,
        "agosto": 8, "settembre": 9, "ottobre": 10, "novembre": 11, "dicembre": 12,
        "gen": 1, "feb": 2, "mar": 3, "apr": 4, "mag": 5, "giu": 6, "lug": 7, "ago": 8, "set": 9, "sett": 9,
        "ott": 10, "nov": 11, "dic": 12}
_MESE = r"(gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|novembre|dicembre" \
        r"|gen|feb|mar|apr|mag|giu|lug|ago|sett|set|ott|nov|dic)\.?"
GIORNI_SETTIMANA = {"lunedi": 0, "martedi": 1, "mercoledi": 2, "giovedi": 3, "venerdi": 4, "sabato": 5,
                    "domenica": 6}
NUMERI = {"un": 1, "uno": 1, "una": 1, "primo": 1, "due": 2, "tre": 3, "quattro": 4, "cinque": 5, "sei": 6,
          "sette": 7, "otto": 8, "nove": 9, "dieci": 10, "undici": 11, "dodici": 12, "tredici": 13,
          "quattordici": 14, "quindici": 15, "sedici": 16, "diciassette": 17, "diciotto": 18, "diciannove": 19,
          "venti": 20, "ventuno": 21, "ventidue": 22, "ventitre": 23, "ventiquattro": 24, "venticinque": 25,
          "ventisei": 26, "ventisette": 27, "ventotto": 28, "ventinove": 29, "trenta": 30, "trentuno": 31}
# Parole che non possono far parte del nome dell'ospite
NON_NOME = set(MESI) | set(GIORNI_SETTIMANA) | {
    "dal", "dall", "da", "al", "all", "alla", "allo", "a", "il", "lo", "la", "le", "i", "gli", "per", "con", "e",
    "di", "del", "della", "in", "nel", "nella", "fino", "telefono", "tel", "cellulare", "cell", "numero",
    "email", "mail", "persone", "persona", "ospiti", "ospite", "adulti", "bambini", "notte", "notti",
    "confermata", "confermato", "conferma", "confermare", "attesa", "prenota", "prenotazione", "blocca",
    "appartamento", "camera", "oggi", "domani", "dopodomani", "prezzo", "euro", "note", "nota", "arrivo",
    "partenza", "signor", "signora", "sig", "sigra", "nome", "cliente", "prossimo", "prossima", "caparra",
    "inserisci", "metti", "segna", "crea", "nuova", "richiesta", "chiamato", "chiamata", "telefonata",
    "whatsapp", "persona", "ha", "hanno", "vorrebbe", "vuole", "vogliono", "sono", "siamo", "che", "un", "una"}
CONTATTI = (("whatsapp", "WhatsApp"), ("di persona", "Di persona"), ("passat", "Di persona"),
            ("telefon", "Telefono"), ("chiamat", "Telefono"), ("email", "Email"), ("mail", "Email"))
SI = {"si", "ok", "okay", "va bene", "salva", "conferma", "confermo", "procedi", "esatto", "giusto", "perfetto",
      "si salva", "si confermo", "certo"}
RICOMINCIA = {"ricomincia", "annulla", "cancella tutto", "da capo", "nuova", "ricominciamo", "reset"}


def senza_accenti(testo: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", testo) if unicodedata.category(c) != "Mn")


def normalizza(testo: str) -> str:
    """Minuscole, senza accenti, numeri scritti in lettere → cifre ("tre notti" → "3 notti")."""
    t = senza_accenti(testo.lower()).replace("°", " ").replace("º", " ")
    t = re.sub(r"[,;!?]", " ", t)
    t = re.sub(r"\b(" + "|".join(sorted(NUMERI, key=len, reverse=True)) + r")\b",
               lambda m: str(NUMERI[m.group(1)]), t)
    return re.sub(r"\s+", " ", t).strip()


def risposta_si(testo: str) -> bool:
    t = re.sub(r"[^a-z ]", "", senza_accenti(testo.lower())).strip()
    return t in SI


def risposta_ricomincia(testo: str) -> bool:
    t = re.sub(r"[^a-z ]", "", senza_accenti(testo.lower())).strip()
    return t in RICOMINCIA


# --------------------------------------------------------------------------- #
# Alloggi
# --------------------------------------------------------------------------- #
def nome_corto(alloggio: str) -> str:
    return re.sub(r"^(appartamento|camera)\s+", "", alloggio, flags=re.IGNORECASE)


def trova_alloggio(testo: str, alloggi: list[str]) -> str:
    """Alloggio nominato nella frase ("Panorama", "la Regina", "Rododendro"…), anche se il riconoscimento
    vocale lo ha scritto un po' storto. "" se nessuno."""
    t = normalizza(testo)
    for nome in sorted(alloggi, key=len, reverse=True):          # prima i nomi lunghi ("Regina delle Alpi")
        corto = senza_accenti(nome_corto(nome).lower())
        if re.search(rf"\b{re.escape(corto)}\b", t) or re.search(rf"\b{re.escape(corto.split()[0])}\b", t):
            return nome
    chiavi = {senza_accenti(nome_corto(n).lower()).split()[0]: n for n in alloggi}
    for parola in t.split():
        if len(parola) >= 5:
            simili = difflib.get_close_matches(parola, list(chiavi), n=1, cutoff=0.82)
            if simili:
                return chiavi[simili[0]]
    return ""


# --------------------------------------------------------------------------- #
# Date
# --------------------------------------------------------------------------- #
def _data(giorno: int, mese: int, anno: int | None, oggi: dt.date) -> dt.date | None:
    try:
        d = dt.date(anno or oggi.year, mese, giorno)
    except ValueError:
        return None
    if anno is None and d < oggi:                                   # "24 marzo" già passato → l'anno prossimo
        d = d.replace(year=d.year + 1)
    return d


def _anno(testo: str | None) -> int | None:
    if not testo:
        return None
    n = int(testo)
    return n + 2000 if n < 100 else n


def trova_date(testo: str, oggi: dt.date) -> tuple[dt.date | None, dt.date | None, int | None]:
    """(arrivo, partenza, notti) trovati nella frase; None dove non c'è."""
    t = normalizza(testo)
    arrivo = partenza = None
    notti = None

    m = re.search(r"\b(\d{1,2})\s+nott[ei]\b", t)
    if m:
        notti = int(m.group(1))
    elif re.search(r"\bnotte\b", t) and not re.search(r"\d+\s+notte", t):
        notti = 1 if re.search(r"\b(per )?1 notte\b|\buna notte\b", t) else None

    # "dal 24 al 27 dicembre", "dal 24 dicembre al 2 gennaio", "24-27 dicembre", "dal 30/12 al 2/1"
    intervallo = re.search(
        rf"(?:\b(?:dal|dall'|dall|da|arrivo(?: il)?|arriva(?: il)?)\s+)?\b(\d{{1,2}})(?:\s+{_MESE})?(?:\s+(\d{{4}}))?"
        rf"\s*(?:\b(?:al|all'|all|fino al|fino all'|a)\b|-|–)\s*(\d{{1,2}})\s+{_MESE}(?:\s+(\d{{4}}))?", t)
    if intervallo:
        g1, m1, a1, g2, m2, a2 = intervallo.groups()
        mese2 = MESI[m2]
        mese1 = MESI[m1] if m1 else mese2
        anno2 = _anno(a2)
        arrivo = _data(int(g1), mese1, _anno(a1) or anno2, oggi)
        if arrivo:
            partenza = _data(int(g2), mese2, anno2 or arrivo.year, arrivo)
            if partenza and partenza <= arrivo:
                partenza = _data(int(g2), mese2, arrivo.year + 1, arrivo)
    if arrivo is None:
        numeriche = re.findall(r"\b(\d{1,2})[/.\-](\d{1,2})(?:[/.\-](\d{2,4}))?\b", t)
        date = [d for d in (_data(int(g), int(m), _anno(a), oggi) for g, m, a in numeriche) if d]
        if date:
            arrivo = date[0]
            if len(date) > 1:
                partenza = date[1] if date[1] > arrivo else date[1].replace(year=date[1].year + 1)
    if arrivo is None:
        singole = [(_data(int(g), MESI[m], _anno(a), oggi), pos) for g, m, a, pos in
                   ((x.group(1), x.group(2), x.group(3), x.start()) for x in
                    re.finditer(rf"\b(\d{{1,2}})\s+{_MESE}(?:\s+(\d{{4}}))?", t))]
        singole = [(d, pos) for d, pos in singole if d]
        if singole:
            arrivo = singole[0][0]
            if len(singole) > 1 and singole[1][0] > arrivo:
                partenza = singole[1][0]
    if arrivo is None:
        if re.search(r"\bdopodomani\b", t):
            arrivo = oggi + dt.timedelta(days=2)
        elif re.search(r"\bdomani\b", t):
            arrivo = oggi + dt.timedelta(days=1)
        elif re.search(r"\b(oggi|stasera)\b", t):
            arrivo = oggi
        else:
            for nome, numero in GIORNI_SETTIMANA.items():
                if re.search(rf"\b{nome}\b", t):
                    arrivo = oggi + dt.timedelta(days=(numero - oggi.weekday()) % 7 or 7)
                    break
    if arrivo and partenza is None and notti:
        partenza = arrivo + dt.timedelta(days=notti)
    if arrivo and partenza and notti is None:
        notti = (partenza - arrivo).days
    return arrivo, partenza, notti


# --------------------------------------------------------------------------- #
# Ospite e contatti
# --------------------------------------------------------------------------- #
def trova_email(testo: str) -> str:
    t = senza_accenti(testo.lower())
    t = re.sub(r"\s+chiocciola\s+", "@", t)                       # dettato a voce
    if "@" in t:                                                    # "punto" solo vicino all'email
        t = re.sub(r"(\S+@\S+?)((?:\s+punto\s+\S+)+)",
                   lambda m: m.group(1) + m.group(2).replace(" punto ", ".").replace(" ", ""), t)
        t = re.sub(r"((?:\S+\s+punto\s+)+)(\S+@)", lambda m: m.group(1).replace(" punto ", ".").replace(" ", "")
                   + m.group(2), t)
    m = re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", t)
    return m.group(0).strip(".") if m else ""


def trova_telefono(testo: str) -> str:
    """Numero di telefono (9-13 cifre, anche dettato a gruppi: "333 123 4567"). Le date non contano."""
    senza_date = re.sub(r"\b\d{1,2}[/.\-]\d{1,2}(?:[/.\-]\d{2,4})?\b", " ", testo)
    for m in re.finditer(r"(\+?\d[\d \.]{7,18}\d)", senza_date):
        cifre = re.sub(r"\D", "", m.group(1))
        if 9 <= len(cifre) <= 13:
            return re.sub(r"\s+", " ", m.group(1)).strip()
    return ""


def trova_persone(testo: str) -> tuple[int | None, str]:
    """(persone in tutto, dettaglio "2 adulti, 1 bambino" se detto)."""
    t = normalizza(testo)
    adulti = re.search(r"\b(\d{1,2})\s+adult[io]\b", t)
    bambini = re.search(r"\b(\d{1,2})\s+(?:bambin[io]|ragazz[io]|neonat[io]|figli)\b", t)
    if adulti or bambini:
        a = int(adulti.group(1)) if adulti else 0
        b = int(bambini.group(1)) if bambini else 0
        dettaglio = ", ".join(x for x in (f"{a} adult{'o' if a == 1 else 'i'}" if a else "",
                                          f"{b} bambin{'o' if b == 1 else 'i'}" if b else "") if x)
        return (a + b) or None, dettaglio
    m = re.search(r"\b(\d{1,2})\s+(?:persone|persona|ospiti|ospite|pax)\b", t) or \
        re.search(r"\b(?:siamo|sono|saranno|in)\s+(\d{1,2})\b(?!\s+(?:nott|" + _MESE[1:-4] + r"))", t)
    if m:
        return int(m.group(1)), ""
    if re.search(r"\b(una )?coppia\b", t):
        return 2, ""
    return None, ""


def trova_prezzo(testo: str) -> str:
    t = normalizza(testo)
    m = re.search(r"\b(\d+(?:[.,]\d{1,2})?)\s*(?:euro|eur|€)", t) or re.search(r"\bprezzo\s+(?:di\s+)?(\d+(?:[.,]\d{1,2})?)", t)
    return f"{m.group(1)} €" if m else ""


def trova_stato(testo: str) -> bool | None:
    t = normalizza(testo)
    if re.search(r"\b(da confermare|in attesa|opzione|non confermat[ao]|provvisori[ao]|in sospeso)\b", t):
        return False
    if re.search(r"\b(confermat[ao]|confermo|caparra (ricevuta|arrivata|pagata|versata))\b", t):
        return True
    return None


def trova_contatto(testo: str) -> str:
    t = re.sub(r"[\w.+-]+@[\w.-]+", " ", testo)
    t = re.sub(r"\b(?:e-?mail|mail|indirizzo)\b\s*:?\s*\S+(?:\s+(?:punto|chiocciola)\s+\S+)*", " ", t,
               flags=re.IGNORECASE)                                       # "email anna punto neri…" è l'indirizzo
    t = normalizza(t)
    t = re.sub(r"\b(telefono|tel|cellulare|cell)\s*[:.]?\s*\+?\d", " ", t)      # "telefono 333…" è il numero
    return next((nome for parola, nome in CONTATTI if parola in t), "")


def trova_note(testo: str) -> str:
    m = re.search(r"\bnot[ae]\s*[:\-]?\s+(.+)$", testo, re.IGNORECASE)
    return m.group(1).strip() if m else ""


def _pulisci_nome(parole: list[str]) -> str:
    nome = []
    for p in parole:
        pulita = senza_accenti(p.lower()).strip(".,:;'")
        if not pulita or pulita in NON_NOME or any(ch.isdigit() for ch in p) or "@" in p:
            break
        nome.append(p.strip(".,:;"))
        if len(nome) == 3:
            break
    return " ".join(x[:1].upper() + x[1:] for x in nome)


def trova_nome(testo: str, alloggi: list[str]) -> str:
    """Nome dell'ospite: dopo "a nome di", "signor/a", "per" + Maiuscola, oppure all'inizio della frase."""
    vietate = {senza_accenti(w.lower()) for a in alloggi for w in nome_corto(a).split()}
    testo_pulito = re.sub(r"\(.*?\)", " ", testo)

    def valido(nome: str) -> str:
        return "" if not nome or any(senza_accenti(w.lower()) in vietate for w in nome.split()) else nome

    m = re.search(r"\b(?:a nome (?:di |del |della )?|intestat[ao] a |nome:?\s+|si chiama |per conto (?:di |del )?"
                  r"|(?:mi )?ha (?:chiamato|telefonato|scritto)(?: anche)? |(?:è |e )?passat[ao] "
                  r"|(?:il |la )?sig(?:nor|nora|\.ra|\.|ra)?\.?\s+|cliente:?\s+|ospite:?\s+)(.+)",
                  testo_pulito, re.IGNORECASE)
    if m and (nome := valido(_pulisci_nome(m.group(1).split()))):
        return nome
    m = re.search(r"\bper\s+((?:[A-ZÀ-Ý][\wÀ-ÿ']+\s*){1,3})", testo_pulito)   # "per Mario Rossi" (maiuscole)
    if m and (nome := valido(_pulisci_nome(m.group(1).split()))):
        return nome
    inizio = re.split(r"[,;]", testo_pulito, maxsplit=1)[0].split()
    while inizio and senza_accenti(inizio[0].lower()) in {"prenota", "prenotazione", "blocca", "inserisci",
                                                          "metti", "segna", "crea", "nuova", "richiesta", "ciao"}:
        inizio = inizio[1:]
    if inizio and inizio[0][:1].isupper():
        return valido(_pulisci_nome(inizio))
    return ""


# --------------------------------------------------------------------------- #
# Frase → dati, e la bozza che si completa messaggio dopo messaggio
# --------------------------------------------------------------------------- #
CAMPI_NECESSARI = ("alloggio", "arrivo", "partenza", "nome")


def interpreta(testo: str, alloggi: list[str], oggi: dt.date, attesa: str = "") -> dict:
    """Dati trovati in un messaggio (solo quelli presenti). `attesa` = cosa l'assistente aveva appena chiesto:
    una risposta breve ("Mario Rossi", "Isotta", "3 notti") vale per quel campo."""
    dati: dict = {}
    if alloggio := trova_alloggio(testo, alloggi):
        dati["alloggio"] = alloggio
    arrivo, partenza, notti = trova_date(testo, oggi)
    if arrivo:
        dati["arrivo"] = arrivo
    if partenza:
        dati["partenza"] = partenza
    if notti:
        dati["notti"] = notti
    if email := trova_email(testo):
        dati["email"] = email
    if telefono := trova_telefono(testo):
        dati["telefono"] = telefono
    persone, dettaglio = trova_persone(testo)
    if persone:
        dati["persone"] = persone
    if dettaglio:
        dati["dettaglio_persone"] = dettaglio
    if prezzo := trova_prezzo(testo):
        dati["prezzo"] = prezzo
    if (stato := trova_stato(testo)) is not None:
        dati["confermata"] = stato
    if contatto := trova_contatto(testo):
        dati["contatto"] = contatto
    if note := trova_note(testo):
        dati["note"] = note
    nome = trova_nome(testo, alloggi)
    if not nome and attesa == "nome" and not (set(dati) - {"contatto"}):
        parole = re.sub(r"[^\wÀ-ÿ' ]", " ", testo).split()
        if 1 <= len(parole) <= 4 and not any(ch.isdigit() for ch in testo):
            nome = " ".join(p[:1].upper() + p[1:] for p in parole)
    if nome:
        dati["nome"] = nome
    return dati


def unisci(bozza: dict, nuovi: dict) -> dict:
    """La bozza con i dati nuovi (che sostituiscono i vecchi). Ricalcola partenza o notti."""
    b = {**bozza, **nuovi}
    if "notti" in nuovi and "partenza" not in nuovi and b.get("arrivo"):
        b["partenza"] = b["arrivo"] + dt.timedelta(days=nuovi["notti"])
    elif "arrivo" in nuovi and "partenza" not in nuovi and b.get("notti"):
        b["partenza"] = b["arrivo"] + dt.timedelta(days=b["notti"])
    if b.get("arrivo") and b.get("partenza"):
        if b["partenza"] <= b["arrivo"]:
            b.pop("partenza")
        else:
            b["notti"] = (b["partenza"] - b["arrivo"]).days
    return b


def mancanti(bozza: dict) -> list[str]:
    return [c for c in CAMPI_NECESSARI if not bozza.get(c)]


DOMANDE = {
    "date": "Per quali date? (es. «dal 24 al 27 dicembre» oppure «il 24 dicembre per 3 notti»)",
    "partenza": "Fino a quando? (es. «al 27 dicembre» oppure «per 3 notti»)",
    "alloggio": "In quale alloggio?",
    "nome": "Come si chiama l'ospite?",
}


def prossima_domanda(bozza: dict) -> tuple[str, str]:
    """(campo atteso, domanda) per il primo dato che manca; ("", "") se c'è tutto."""
    manca = mancanti(bozza)
    if "arrivo" in manca:
        return "date", DOMANDE["date"]
    if "partenza" in manca:
        return "date", DOMANDE["partenza"]
    if "alloggio" in manca:
        return "alloggio", DOMANDE["alloggio"]
    if "nome" in manca:
        return "nome", DOMANDE["nome"]
    return "", ""
