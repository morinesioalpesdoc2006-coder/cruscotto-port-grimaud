"""
Registri per l'ottenimento dei contrassegni – Alpes d'OC
========================================================

Logica (senza interfaccia) dei sei registri collegati tra loro:

  ALCOL               rimanenza iniziale + acquisti − alcol scaricato nelle lavorazioni = rimanenza
  BOTTIGLIE           per formato: rimanenza + acquisti + ristoro/riutilizzo − bottiglie scaricate = rimanenza
  CONTRASSEGNI        per formato (Ed, 11/12/2026: non per gradazione): rimanenza + acquisti − bottiglie scaricate = rimanenza
  SEMILAVORATO        per lavorazione: alcol scaricato → litri di alcolato ottenuti e loro % di alcol
                      (processo produttivo, nessuna rimanenza; la % si tiene sotto controllo nel tempo)
  PRODOTTO FINITO     per gradazione: rimanenza + litri prodotti − litri scaricati = rimanenza
  SCARICO             bottiglie scaricate per gradazione e formato; i litri = bottiglie × capacità
  RETTIFICA           correzione di una giacenza (alcol, bottiglie, contrassegni, prodotto finito) con la sua
                      causale: rotture, contrassegni deteriorati o smarriti, cali, conteggio di inventario

Ogni dato entra come "movimento" con una data: il riepilogo di un periodo si ricava sempre da lì,
quindi i registri quadrano per costruzione e i controlli segnalano solo giacenze che andrebbero sotto zero
o dati mancanti.

I dati stanno in un file JSON: su Google Drive (ArchivioDrive, usato dal cruscotto quando in configurazione c'è
[contrassegni].drive_id, così il PC e la versione online vedono gli stessi dati) oppure su disco (Archivio,
predefinito dati/contrassegni.json o la variabile CONTRASSEGNI_FILE).
"""
from __future__ import annotations

import copy
import datetime as dt
import io
import json
import os
import tempfile
import threading
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

FORMATI_PREDEFINITI = [0.02, 0.03, 0.5, 0.7, 1.0]   # capacità delle bottiglie in litri
FORMATI_NUOVI = [0.02, 0.7]   # Ed (10/12/2026): bottiglie da 0,02 e 0,7 L con i loro contrassegni (versione 2)
VERSIONE = 2
GRADAZIONI_PREDEFINITE = [21.0, 36.0]       # % vol del prodotto finito (Ed: sempre 21%, mai 23%)
TOLLERANZA = 1e-6

ACQUISTO_ALCOL = "acquisto_alcol"
CARICO_BOTTIGLIE = "carico_bottiglie"
CARICO_CONTRASSEGNI = "carico_contrassegni"
LAVORAZIONE = "lavorazione"
PRODUZIONE = "produzione"
SCARICO = "scarico"
RETTIFICA = "rettifica"

NOMI_TIPI = {
    ACQUISTO_ALCOL: "Acquisto alcol",
    CARICO_BOTTIGLIE: "Carico bottiglie",
    CARICO_CONTRASSEGNI: "Acquisto contrassegni",
    LAVORAZIONE: "Lavorazione (alcolato)",
    PRODUZIONE: "Produzione prodotto finito",
    SCARICO: "Scarico prodotto in bottiglie",
    RETTIFICA: "Rettifica",
}
# Nello stesso giorno prima i carichi, poi le lavorazioni, poi la produzione, infine gli scarichi.
# Le rettifiche (conteggi, rotture, cali) chiudono la giornata.
ORDINE_TIPI = {ACQUISTO_ALCOL: 0, CARICO_BOTTIGLIE: 0, CARICO_CONTRASSEGNI: 0, LAVORAZIONE: 1, PRODUZIONE: 2,
               SCARICO: 3, RETTIFICA: 4}
CAUSALE_ACQUISTO = "acquisto"
CAUSALE_RIUTILIZZO = "ristoro/riutilizzo"

# Rettifiche: quali giacenze si possono correggere e con quali causali
REGISTRI_RETTIFICA = {"alcol": "Alcol", "bottiglie": "Bottiglie", "contrassegni": "Contrassegni",
                      "prodotto": "Prodotto finito"}
CAUSALI_RETTIFICA = {
    "alcol": ["calo", "conteggio di inventario", "altro"],
    "bottiglie": ["rottura", "smarrimento", "conteggio di inventario", "altro"],
    "contrassegni": ["deterioramento", "smarrimento", "conteggio di inventario", "altro"],
    "prodotto": ["calo", "rottura", "conteggio di inventario", "altro"],
}


# Ed (10/12/2026): l'alcol si registra in litri idrati con il suo grado (di solito 96); i litri anidri (alcol puro)
# sono idrati × grado / 100, come nel registro ufficiale "Materie prime – carico".
GRADO_ALCOL = 96.0
TIPOLOGIA_ALCOL = "Alcol etilico"
TIPI_DOCUMENTO = ["Fatt.", "DDT", "Altro"]
# Ed (10/12/2026): documento dello scarico, come nei moduli ufficiali ("Nota di consegna" nel registro Contrassegni)
TIPI_DOCUMENTO_SCARICO = ["Nota di consegna", "DDT", "Fatt.", "Scontrino", "Altro"]


def ultimo_numero(numero_da, quantita) -> int | None:
    """Numero dell'ultimo contrassegno di un lotto: da + quantità − 1 (None se il primo numero manca)."""
    try:
        return int(numero_da) + int(quantita) - 1 if numero_da not in (None, "") and int(quantita) > 0 else None
    except (TypeError, ValueError):
        return None


def serie_contrassegno(dati: dict, chiave_c: str) -> str:
    """Serie di un tipo di contrassegno (formato): quella dell'ultimo acquisto di quel tipo che la
    indica, se no quella dei lotti in rimanenza. Ed (10/12/2026): la serie si scrive solo in «Acquisto
    contrassegni» (o nella Rimanenza iniziale) e si corregge con Modifica; nel registro si legge soltanto."""
    for m in reversed(ordina(dati["movimenti"])):
        if m["tipo"] == CARICO_CONTRASSEGNI and kc(m["formato"]) == chiave_c \
                and m.get("serie"):
            return m["serie"]
    for x in dati["iniziali"]["contrassegni"].get("lotti", []):
        if kc(x["formato"]) == chiave_c and x.get("serie"):
            return x["serie"]
    return ""


def testo_lotto(lotto: dict | None) -> str:
    """"serie AAH n. 320091–320880" (vuoto se non indicato)."""
    if not lotto or not (lotto.get("serie") or lotto.get("numero_da")):
        return ""
    numeri = (f" n. {lotto['numero_da']}–{lotto['numero_a']}" if lotto.get("numero_a") is not None
              else (f" dal n. {lotto['numero_da']}" if lotto.get("numero_da") else ""))
    return (f"serie {lotto['serie']}" if lotto.get("serie") else "contrassegni") + numeri


def documento_scarico(mov: dict) -> str:
    parti = [mov.get("doc_tipo") or "", f"n. {mov['doc_numero']}" if mov.get("doc_numero") else "",
             f"del {data_it(mov['doc_data'])}" if mov.get("doc_data") else ""]
    return " ".join(p for p in parti if p) if mov.get("doc_numero") else ""
COLONNE_CARICO_ALCOL = ["Data", "Tipo", "Numero", "Data documento", "Mittente", "Tipologia del prodotto",
                        "Litri idrati", "Grado", "Litri anidri", "Note"]


def grado_alcol(voce: dict) -> float:
    """Grado dell'alcol di un acquisto, di una lavorazione o della rimanenza iniziale (se manca, 96)."""
    return float(voce.get("grado") or GRADO_ALCOL)


def anidri(litri, grado) -> float:
    """Litri anidri = litri idrati × grado / 100."""
    return float(litri or 0) * float(grado) / 100


def documento_alcol(mov: dict) -> str:
    """"Fatt. 1401 del 15/07/2026 · Alcoolital Srl" (o il vecchio campo documento)."""
    parti = []
    if mov.get("doc_tipo") or mov.get("doc_numero"):
        parti.append(" ".join(x for x in (mov.get("doc_tipo", ""), mov.get("doc_numero", "")) if x)
                     + (f" del {data_it(mov['doc_data'])}" if mov.get("doc_data") else ""))
    if mov.get("mittente"):
        parti.append(mov["mittente"])
    if not parti and mov.get("documento"):
        parti.append(mov["documento"])
    return " · ".join(parti)


def chiave_rettifica(m: dict) -> str | None:
    """Giacenza toccata da una rettifica: None per l'alcol, formato (bottiglie e contrassegni), gradazione."""
    registro = m["registro"]
    if registro == "alcol":
        return None
    if registro == "bottiglie":
        return kf(m["formato"])
    if registro == "contrassegni":
        return kc(m["formato"])
    return kg(m["gradazione"])


# --------------------------------------------------------------------------- #
# Chiavi ed etichette
# --------------------------------------------------------------------------- #
def kf(formato) -> str:
    """Chiave di un formato di bottiglia (litri): 0.03 → "0.03", 1.0 → "1"."""
    return f"{float(formato):g}"


def kg(gradazione) -> str:
    """Chiave di una gradazione (% vol): 21.0 → "21"."""
    return f"{float(gradazione):g}"


def kc(formato, gradazione=None) -> str:
    """Chiave di un contrassegno: solo il formato (capacità). Ed (11/12/2026): i contrassegni non si distinguono
    per gradazione, né nel registro del cruscotto né nel registro n. 5 delle Dogane (colonne solo per capacità).
    `gradazione` resta tra i parametri solo per compatibilità e non conta."""
    return kf(formato)


def numero(x: float, decimali: int = 2) -> str:
    """Numero all'italiana senza zeri inutili: 1210.0 → "1.210", 51.22 → "51,22"."""
    testo = f"{x:,.{decimali}f}".replace(",", "§").replace(".", ",").replace("§", ".")
    if "," in testo:
        testo = testo.rstrip("0").rstrip(",")
    return "0" if testo in ("-0", "") else testo


def etichetta_formato(formato) -> str:
    return f"L {numero(float(formato), 3)}"


def etichetta_gradazione(gradazione) -> str:
    return f"{numero(float(gradazione))}%"


def etichetta_contrassegno(chiave: str) -> str:
    return etichetta_formato(chiave.split("|")[0])


def data_it(iso: str | None) -> str:
    return dt.date.fromisoformat(iso).strftime("%d/%m/%Y") if iso else ""


# --------------------------------------------------------------------------- #
# Archivio
# --------------------------------------------------------------------------- #
def dati_vuoti() -> dict:
    return {
        "versione": VERSIONE,
        "formati": list(FORMATI_PREDEFINITI),
        "gradazioni": list(GRADAZIONI_PREDEFINITE),
        "iniziali": {
            "alcol": {"data": None, "litri": 0.0},
            "bottiglie": {"data": None, "quantita": {}},
            "contrassegni": {"data": None, "quantita": {}},
            "prodotto": {"data": None, "litri": {}},
        },
        "movimenti": [],
    }


def completa(dati: dict) -> dict:
    """Aggiunge le parti mancanti (file nuovo o creato da una versione precedente)."""
    base = dati_vuoti()
    for chiave, valore in base.items():
        dati.setdefault(chiave, valore)
    for chiave, valore in base["iniziali"].items():
        dati["iniziali"].setdefault(chiave, valore)
    return contrassegni_per_formato(correggi_gradazioni(aggiungi_formati_nuovi(dati)))


def contrassegni_per_formato(dati: dict) -> dict:
    """Ed (11/12/2026): i contrassegni si contano solo per formato. Le rimanenze iniziali scritte prima per formato
    e gradazione ("0.5|21", "0.5|36") si sommano nel solo formato ("0.5"). Nei movimenti e nei lotti già salvati
    la gradazione resta ma non conta più."""
    q = dati["iniziali"]["contrassegni"].get("quantita", {})
    if any("|" in k for k in q):
        dati["iniziali"]["contrassegni"]["quantita"] = _rinomina(q, lambda k: k.split("|")[0])
    return dati


def aggiungi_formati_nuovi(dati: dict) -> dict:
    """Una volta sola (archivi della versione 1): aggiunge i formati 0,02 e 0,7 L. Se poi Ed li toglie dalle
    impostazioni non tornano."""
    if dati.get("versione", 1) < 2:
        presenti = {kf(f) for f in dati["formati"]}
        dati["formati"] = sorted([float(f) for f in dati["formati"]]
                                 + [f for f in FORMATI_NUOVI if kf(f) not in presenti])
        dati["versione"] = 2
    return dati


GRADAZIONI_SBAGLIATE = {"23": "21"}   # Ed (9/12/2026): la gradazione è sempre 21%, mai 23%


def _giusta(g) -> str:
    return GRADAZIONI_SBAGLIATE.get(kg(g), kg(g))


def correggi_gradazioni(dati: dict) -> dict:
    """Porta a 21% ogni 23% (impostazioni, rimanenze iniziali, movimenti)."""
    if not any(_giusta(g) != kg(g) for g in dati["gradazioni"]) and not any(
            g in GRADAZIONI_SBAGLIATE for g in gradazioni_usate(dati)):
        return dati
    dati["gradazioni"] = sorted({float(_giusta(g)) for g in dati["gradazioni"]})
    ini = dati["iniziali"]
    ini["prodotto"]["litri"] = _rinomina(ini["prodotto"].get("litri", {}), _giusta)
    ini["contrassegni"]["quantita"] = _rinomina(ini["contrassegni"].get("quantita", {}), lambda k: (
        f"{k.split('|')[0]}|{_giusta(k.split('|')[1])}" if "|" in k else k))
    for m in dati["movimenti"]:
        if "gradazione" in m:
            m["gradazione"] = float(_giusta(m["gradazione"]))
        if m.get("tipo") == PRODUZIONE and m.get("litri"):
            m["litri"] = _rinomina(m["litri"], _giusta)
    return dati


def _rinomina(valori: dict, chiave) -> dict:
    """Cambia le chiavi sommando i valori che finiscono sulla stessa chiave."""
    nuovi: dict = {}
    for k, v in valori.items():
        nuovi[chiave(k)] = nuovi.get(chiave(k), 0) + v
    return nuovi


def gradazioni_usate(dati: dict) -> set[str]:
    """Gradazioni che compaiono in rimanenze iniziali e movimenti."""
    ini = dati["iniziali"]
    usate = {kg(g) for g in ini["prodotto"].get("litri", {})}
    usate |= {kg(k.split("|")[1]) for k in ini["contrassegni"].get("quantita", {}) if "|" in k}
    for m in dati["movimenti"]:
        if "gradazione" in m:
            usate.add(kg(m["gradazione"]))
        if m.get("tipo") == PRODUZIONE:
            usate |= {kg(g) for g in m.get("litri", {})}
    return usate


# --------------------------------------------------------------------------- #
# Più persone insieme (9/12/2026)
# --------------------------------------------------------------------------- #
# Un salvataggio alla volta su questo server. `globals().get`: il lucchetto resta lo stesso anche quando il cruscotto
# ricarica questo file dopo un aggiornamento (importlib.reload riusa il dizionario del modulo).
SCRITTURA = globals().get("SCRITTURA") or threading.RLock()
_MANCA = object()


def _chiave_movimento(m: dict) -> str:
    return m.get("id") or json.dumps(m, sort_keys=True, ensure_ascii=False)


def _unisci_valore(base, mio, ora):
    """Se chi salva non ha cambiato il valore resta quello di adesso; i dizionari si uniscono parte per parte."""
    if mio == base:
        return ora
    if isinstance(mio, dict) and isinstance(base, dict) and isinstance(ora, dict):
        unito = dict(ora)
        for chiave in base.keys() | mio.keys():
            prima, dopo = base.get(chiave, _MANCA), mio.get(chiave, _MANCA)
            if dopo == prima:
                continue
            if dopo is _MANCA:
                unito.pop(chiave, None)                       # tolto da chi salva
            elif prima is _MANCA or chiave not in ora:
                unito[chiave] = dopo                          # aggiunto da chi salva
            else:
                unito[chiave] = _unisci_valore(prima, dopo, ora[chiave])
        return unito
    return mio


def _unisci_movimenti(base: list, mio: list, ora: list) -> list:
    prima = {_chiave_movimento(m): m for m in base}
    dopo = {_chiave_movimento(m): m for m in mio}
    tolti = prima.keys() - dopo.keys()
    unito = [m for m in ora if _chiave_movimento(m) not in tolti]
    posto = {_chiave_movimento(m): i for i, m in enumerate(unito)}
    for chiave, m in dopo.items():
        if prima.get(chiave) == m:
            continue                                          # non toccato da chi salva
        if chiave in posto:
            unito[posto[chiave]] = m                          # cambiato da chi salva
        else:
            unito.append(m)                                   # aggiunto da chi salva
    return unito


def unisci(base: dict, mio: dict, ora: dict) -> dict:
    """Unione a tre vie. `base` = i dati letti quando la pagina si è aperta, `mio` = gli stessi con le modifiche di
    chi sta salvando, `ora` = i dati di adesso, che nel frattempo un'altra persona può aver cambiato. Risultato:
    `ora` più le modifiche di chi salva. I movimenti si confrontano uno per uno (per id): quelli aggiunti, cambiati o
    tolti da altri restano come li hanno lasciati loro. Il resto (impostazioni, rimanenze iniziali, iscrizioni alle
    notifiche) parte per parte: dove chi salva ha cambiato qualcosa vince la sua modifica."""
    def senza_movimenti(dati: dict) -> dict:
        return {k: v for k, v in dati.items() if k != "movimenti"}

    unito = dict(_unisci_valore(senza_movimenti(base), senza_movimenti(mio), senza_movimenti(ora)))
    unito["movimenti"] = _unisci_movimenti(base.get("movimenti", []), mio.get("movimenti", []),
                                           ora.get("movimenti", []))
    return copy.deepcopy(unito)


def salva_unendo(archivio, base: dict | None, mio: dict,
                 controlla: Callable[[dict, dict], bool] | None = None) -> dict | None:
    """Salva le modifiche di chi sta usando la pagina senza cancellare quelle salvate nel frattempo da altri: un
    salvataggio alla volta (SCRITTURA), dati riletti appena prima di scrivere e, se qualcuno li ha cambiati, uniti
    (`unisci`). Prima si salvava la copia letta all'apertura della pagina: il movimento registrato nel frattempo da
    un'altra persona spariva. `controlla(ora, nuovi)` può fermare il salvataggio restituendo False.
    Restituisce i dati salvati, o None se non si è salvato."""
    with SCRITTURA:
        ora = archivio.carica()
        nuovi = mio if base is None or ora == base else unisci(base, mio, ora)
        if controlla is not None and not controlla(ora, nuovi):
            return None
        archivio.salva(nuovi)
        return nuovi


class Archivio:
    """Legge e scrive i registri su un file JSON (scrittura atomica)."""

    descrizione = property(lambda self: f"nel file `{self.percorso}` di questo computer")

    def __init__(self, percorso: str | Path | None = None):
        self.percorso = Path(percorso or os.environ.get("CONTRASSEGNI_FILE", "dati/contrassegni.json"))

    def carica(self) -> dict:
        if not self.percorso.exists():
            return dati_vuoti()
        return completa(json.loads(self.percorso.read_text(encoding="utf-8")))

    def salva(self, dati: dict) -> None:
        self.percorso.parent.mkdir(parents=True, exist_ok=True)
        fd, provvisorio = tempfile.mkstemp(dir=self.percorso.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dati, f, ensure_ascii=False, indent=2)
        os.replace(provvisorio, self.percorso)


class ArchivioDrive:
    """Legge e scrive i registri in un file JSON su Google Drive, con il service account della sincronizzazione.

    Il file appartiene all'account Google dell'agriturismo ed è condiviso con il service account come editor
    (un service account non ha spazio suo su Drive, quindi non può crearlo, solo aggiornarlo).
    """

    SCOPES = ["https://www.googleapis.com/auth/drive"]
    descrizione = "su Google Drive (file «Contrassegni - dati del cruscotto»)"

    def __init__(self, id_file: str, credenziali_file: str | None = None, api=None):
        import rete_google

        self.id_file = id_file
        # Scorta di collegamenti, uno per richiesta (più persone insieme: vedi rete_google). Nei test `api` è un
        # finto Drive, sempre lo stesso.
        crea = (lambda: api) if api is not None else (lambda: self._collega(credenziali_file))
        self._collegamenti = rete_google.Collegamenti(crea)
        self._collegamenti.rendi(self._collegamenti.prendi())     # il primo subito: credenziali sbagliate = errore qui

    def _collega(self, credenziali_file: str | None):
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        info = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if info:
            cred = service_account.Credentials.from_service_account_info(json.loads(info), scopes=self.SCOPES)
        elif credenziali_file and Path(credenziali_file).exists():
            cred = service_account.Credentials.from_service_account_file(credenziali_file, scopes=self.SCOPES)
        else:
            raise RuntimeError("Credenziali Google mancanti per leggere i Contrassegni da Drive.")
        import rete_google
        return build("drive", "v3", http=rete_google.http_autorizzato(cred), cache_discovery=False)

    def carica(self) -> dict:
        import rete_google
        testo = rete_google.esegui(self._collegamenti, lambda api: api.files().get_media(fileId=self.id_file))
        testo = testo.decode("utf-8") if isinstance(testo, bytes) else (testo or "")
        dati = json.loads(testo) if testo.strip() else {}
        return completa(dati) if dati else dati_vuoti()

    def salva(self, dati: dict) -> None:
        from googleapiclient.http import MediaIoBaseUpload

        corpo = json.dumps(dati, ensure_ascii=False, indent=2).encode("utf-8")
        import rete_google

        def richiesta(api):   # il contenuto si riprepara a ogni tentativo
            media = MediaIoBaseUpload(io.BytesIO(corpo), mimetype="application/json", resumable=False)
            return api.files().update(fileId=self.id_file, media_body=media)
        rete_google.esegui(self._collegamenti, richiesta)


def nuovo_movimento(tipo: str, data: dt.date, **campi) -> dict:
    if tipo not in NOMI_TIPI:
        raise ValueError(f"Tipo di movimento sconosciuto: {tipo}")
    return {"id": uuid.uuid4().hex[:10], "tipo": tipo, "data": data.isoformat(), **campi}


def ordina(movimenti: list[dict]) -> list[dict]:
    return sorted(movimenti, key=lambda m: (m["data"], ORDINE_TIPI[m["tipo"]]))


def litri_scarico(mov: dict) -> dict[str, float]:
    """Litri per formato di uno scarico: bottiglie × capacità."""
    return {f: round(float(f) * float(n), 6) for f, n in mov.get("bottiglie", {}).items()}


def descrivi(mov: dict) -> str:
    """Riassunto leggibile di un movimento, per l'elenco."""
    t = mov["tipo"]
    doc = f" – {mov['documento']}" if mov.get("documento") else ""
    if t == ACQUISTO_ALCOL:
        g, documento = grado_alcol(mov), documento_alcol(mov)
        return (f"{numero(mov['litri'])} L di alcol a {numero(g)}° ({numero(anidri(mov['litri'], g))} L anidri)"
                + (f" – {documento}" if documento else ""))
    if t == CARICO_BOTTIGLIE:
        return f"{numero(mov['quantita'], 0)} bottiglie {etichetta_formato(mov['formato'])} ({mov['causale']}){doc}"
    if t == CARICO_CONTRASSEGNI:
        lotto = testo_lotto(mov)
        return (f"{numero(mov['quantita'], 0)} contrassegni {etichetta_formato(mov['formato'])}"
                + (f" ({lotto})" if lotto else "") + doc)
    if t == LAVORAZIONE:
        if mov.get("alcolato_litri") is None:
            return f"{numero(mov['alcol_litri'])} L di alcol a {numero(grado_alcol(mov))}° → alcolato non ancora indicato"
        perc = f" al {numero(mov['percentuale'])}%" if mov.get("percentuale") is not None else ""
        return (f"{numero(mov['alcol_litri'])} L di alcol a {numero(grado_alcol(mov))}° → "
                f"{numero(mov['alcolato_litri'])} L di alcolato{perc}")
    if t == PRODUZIONE:
        return " + ".join(f"{numero(l)} L al {etichetta_gradazione(g)}" for g, l in mov["litri"].items() if l)
    if t == SCARICO:
        parti = [f"{numero(n, 0)} × {etichetta_formato(f)}" for f, n in mov["bottiglie"].items() if n]
        documento = documento_scarico(mov)
        return (f"{etichetta_gradazione(mov['gradazione'])}: " + ", ".join(parti) +
                f" = {numero(sum(litri_scarico(mov).values()))} L" + (f" – {documento}" if documento else ""))
    if t == RETTIFICA:
        return f"{voce_rettifica(mov)}: {quantita_rettifica(mov)} ({mov.get('causale', '')})"
    return ""


def voce_rettifica(mov: dict) -> str:
    """Cosa corregge una rettifica: "Alcol", "Bottiglie L 0,5", "Contrassegni L 1", "Prodotto finito 21%"."""
    registro, chiave = mov["registro"], chiave_rettifica(mov)
    if registro == "alcol":
        return "Alcol"
    if registro == "bottiglie":
        return f"Bottiglie {etichetta_formato(chiave)}"
    if registro == "contrassegni":
        return f"Contrassegni {etichetta_contrassegno(chiave)}"
    return f"Prodotto finito {etichetta_gradazione(chiave)}"


def quantita_rettifica(mov: dict) -> str:
    """Quantità con segno e unità: "−3", "+2", "−1,5 L"."""
    q = float(mov["quantita"])
    litri = mov["registro"] in ("alcol", "prodotto")
    testo = numero(abs(q), 2 if litri else 0) + (" L" if litri else "")
    return ("+" if q > 0 else "−") + testo


# --------------------------------------------------------------------------- #
# Calcolo
# --------------------------------------------------------------------------- #
@dataclass
class Controllo:
    livello: str        # "errore" | "avviso"
    messaggio: str
    registro: str = ""  # "alcol", "bottiglie", "contrassegni", "prodotto" (solo per le giacenze sotto zero)


@dataclass
class Riepilogo:
    da: dt.date | None
    a: dt.date | None
    formati: list[str]
    gradazioni: list[str]
    contrassegni_chiavi: list[str]
    alcol: dict
    bottiglie: dict[str, dict]
    contrassegni: dict[str, dict]
    lavorazioni: list[dict]
    semilavorato: dict
    prodotto: dict[str, dict]
    scarico: dict[str, dict]
    rettifiche: list[dict] = field(default_factory=list)     # movimenti di rettifica del periodo
    controlli: list[Controllo] = field(default_factory=list)

    @property
    def quadra(self) -> bool:
        return not any(c.livello == "errore" for c in self.controlli)


class _Giacenze:
    """Giacenze correnti, aggiornate movimento per movimento."""

    def __init__(self, dati: dict):
        ini = dati["iniziali"]
        self.alcol = float(ini["alcol"].get("litri") or 0)
        self.alcol_anidri = anidri(self.alcol, grado_alcol(ini["alcol"]))
        self.bottiglie = {k: float(v) for k, v in ini["bottiglie"].get("quantita", {}).items()}
        # per formato anche se i dati non sono passati da `completa` (vecchie chiavi "formato|gradazione")
        self.contrassegni = {k: float(v) for k, v in _rinomina(ini["contrassegni"].get("quantita", {}),
                                                                lambda k: k.split("|")[0]).items()}
        self.prodotto = {k: float(v) for k, v in ini["prodotto"].get("litri", {}).items()}

    def copia(self) -> dict:
        return {"alcol": self.alcol, "alcol_anidri": self.alcol_anidri, "bottiglie": dict(self.bottiglie), "contrassegni": dict(self.contrassegni),
                "prodotto": dict(self.prodotto)}

    def applica(self, m: dict) -> list[tuple[str, str, float]]:
        """Applica un movimento; restituisce le giacenze toccate (registro, chiave, nuovo valore)."""
        toccate = []

        def somma(registro: str, chiave: str | None, delta: float):
            if chiave is None:
                self.alcol = round(self.alcol + delta, 6)
                toccate.append((registro, "", self.alcol))
            else:
                diz = getattr(self, registro)
                diz[chiave] = round(diz.get(chiave, 0.0) + delta, 6)
                toccate.append((registro, chiave, diz[chiave]))

        t = m["tipo"]
        if t == ACQUISTO_ALCOL:
            somma("alcol", None, float(m["litri"]))
            self.alcol_anidri = round(self.alcol_anidri + anidri(m["litri"], grado_alcol(m)), 6)
        elif t == LAVORAZIONE:
            somma("alcol", None, -float(m["alcol_litri"]))
            self.alcol_anidri = round(self.alcol_anidri - anidri(m["alcol_litri"], grado_alcol(m)), 6)
        elif t == CARICO_BOTTIGLIE:
            somma("bottiglie", kf(m["formato"]), float(m["quantita"]))
        elif t == CARICO_CONTRASSEGNI:
            somma("contrassegni", kc(m["formato"]), float(m["quantita"]))
        elif t == PRODUZIONE:
            for g, litri in m["litri"].items():
                if litri:
                    somma("prodotto", kg(g), float(litri))
        elif t == RETTIFICA:
            somma(m["registro"], chiave_rettifica(m), float(m["quantita"]))
            if m["registro"] == "alcol":
                self.alcol_anidri = round(self.alcol_anidri + anidri(m["quantita"], grado_alcol(m)), 6)
        elif t == SCARICO:
            g = kg(m["gradazione"])
            for f, n in m["bottiglie"].items():
                if n:
                    somma("bottiglie", kf(f), -float(n))
                    somma("contrassegni", kc(f, g), -float(n))
            totale = sum(litri_scarico(m).values())
            if totale:
                somma("prodotto", g, -totale)
        return toccate


def _nel_periodo(m: dict, da: dt.date | None, a: dt.date | None) -> bool:
    d = dt.date.fromisoformat(m["data"])
    return (da is None or d >= da) and (a is None or d <= a)


def riepiloga(dati: dict, da: dt.date | None = None, a: dt.date | None = None) -> Riepilogo:
    """Registri del periodo [da, a] (estremi inclusi; None = senza limite) con i controlli di quadratura."""
    movimenti = ordina([m for m in dati["movimenti"] if a is None or dt.date.fromisoformat(m["data"]) <= a])

    # Formati, gradazioni e contrassegni: quelli impostati più quelli comparsi nei dati.
    formati = [kf(f) for f in dati.get("formati", FORMATI_PREDEFINITI)]
    gradazioni = [kg(g) for g in dati.get("gradazioni", GRADAZIONI_PREDEFINITE)]
    ini = dati["iniziali"]
    for chiave in ini["bottiglie"].get("quantita", {}):
        formati.append(kf(chiave))
    for chiave in ini["prodotto"].get("litri", {}):
        gradazioni.append(kg(chiave))
    for chiave in ini["contrassegni"].get("quantita", {}):
        formati.append(kf(chiave.split("|")[0]))
    for m in movimenti:
        if "formato" in m:
            formati.append(kf(m["formato"]))
        if "gradazione" in m:
            gradazioni.append(kg(m["gradazione"]))
        formati += [kf(f) for f in m.get("bottiglie", {})]
        if m["tipo"] == PRODUZIONE:
            gradazioni += [kg(g) for g in m["litri"]]
    formati = sorted(set(formati), key=float)
    gradazioni = sorted(set(gradazioni), key=float)
    chiavi_c = [kc(f) for f in formati]

    giacenze = _Giacenze(dati)
    controlli: list[Controllo] = []
    gia_segnalate: set[tuple[str, str]] = set()
    iniziali_periodo = None

    alcol = {"acquisti": [], "totale_acquisti": 0.0, "utilizzato": 0.0, "rettifiche": 0.0,
             "totale_acquisti_anidri": 0.0, "utilizzato_anidri": 0.0, "rettifiche_anidri": 0.0}
    bottiglie = {f: {"acquisti": 0.0, "riutilizzo": 0.0, "scaricate": 0.0, "rettifiche": 0.0} for f in formati}
    contr = {c: {"acquisti": 0.0, "utilizzati": 0.0, "rettifiche": 0.0} for c in chiavi_c}
    prodotto = {g: {"prodotto": 0.0, "scaricato": 0.0, "rettifiche": 0.0} for g in gradazioni}
    rettifiche: list[dict] = []
    scarico = {g: {"bottiglie": {f: 0.0 for f in formati}, "litri": {f: 0.0 for f in formati}, "totale_litri": 0.0}
               for g in gradazioni}
    lavorazioni: list[dict] = []
    produzioni_anidro = 0.0

    for m in movimenti:
        if iniziali_periodo is None and _nel_periodo(m, da, a):
            iniziali_periodo = giacenze.copia()
        nel = _nel_periodo(m, da, a)
        for registro, chiave, valore in giacenze.applica(m):
            if valore < -TOLLERANZA and (registro, chiave) not in gia_segnalate:
                gia_segnalate.add((registro, chiave))
                controlli.append(Controllo("errore", _messaggio_negativo(registro, chiave, valore, m), registro))
        if not nel:
            continue
        t = m["tipo"]
        if t == ACQUISTO_ALCOL:
            alcol["acquisti"].append(m)
            alcol["totale_acquisti"] += float(m["litri"])
            alcol["totale_acquisti_anidri"] += anidri(m["litri"], grado_alcol(m))
        elif t == LAVORAZIONE:
            alcol["utilizzato"] += float(m["alcol_litri"])
            alcol["utilizzato_anidri"] += anidri(m["alcol_litri"], grado_alcol(m))
            alcolato = m.get("alcolato_litri")
            perc = m.get("percentuale")
            lavorazioni.append({
                "data": m["data"], "alcol_litri": float(m["alcol_litri"]), "alcol_grado": grado_alcol(m),
                "alcol_anidri": anidri(m["alcol_litri"], grado_alcol(m)),
                "alcolato_litri": None if alcolato is None else float(alcolato),
                "percentuale": None if perc is None else float(perc),
                "anidro": None if alcolato is None or perc is None else float(alcolato) * float(perc) / 100,
                "note": m.get("note", ""),
            })
            if alcolato is None or perc is None:
                controlli.append(Controllo("avviso", f"Lavorazione del {data_it(m['data'])} "
                                           f"({numero(m['alcol_litri'])} L di alcol): manca "
                                           f"{'l’alcolato ottenuto' if alcolato is None else 'la % di alcol'}."))
        elif t == CARICO_BOTTIGLIE:
            voce = "riutilizzo" if m.get("causale") == CAUSALE_RIUTILIZZO else "acquisti"
            bottiglie[kf(m["formato"])][voce] += float(m["quantita"])
        elif t == CARICO_CONTRASSEGNI:
            contr[kc(m["formato"])]["acquisti"] += float(m["quantita"])
        elif t == PRODUZIONE:
            for g, litri in m["litri"].items():
                prodotto[kg(g)]["prodotto"] += float(litri or 0)
                produzioni_anidro += float(litri or 0) * float(g) / 100
        elif t == SCARICO:
            g = kg(m["gradazione"])
            litri = litri_scarico(m)
            for f, n in m["bottiglie"].items():
                f = kf(f)
                bottiglie[f]["scaricate"] += float(n)
                contr[kc(f, g)]["utilizzati"] += float(n)
                scarico[g]["bottiglie"][f] += float(n)
                scarico[g]["litri"][f] += litri[f]
            scarico[g]["totale_litri"] += sum(litri.values())
            prodotto[g]["scaricato"] += sum(litri.values())
        elif t == RETTIFICA:
            rettifiche.append(m)
            q, chiave = float(m["quantita"]), chiave_rettifica(m)
            if m["registro"] == "alcol":
                alcol["rettifiche_anidri"] += anidri(q, grado_alcol(m))
            {"alcol": alcol, "bottiglie": bottiglie.get(chiave), "contrassegni": contr.get(chiave),
             "prodotto": prodotto.get(chiave)}[m["registro"]]["rettifiche"] += q

    if iniziali_periodo is None:          # nessun movimento nel periodo
        iniziali_periodo = giacenze.copia()
    finali = giacenze.copia()

    alcol["iniziale"] = iniziali_periodo["alcol"]
    alcol["finale"] = finali["alcol"]
    alcol["totale"] = alcol["iniziale"] + alcol["totale_acquisti"]
    alcol["iniziale_anidri"] = iniziali_periodo["alcol_anidri"]
    alcol["finale_anidri"] = finali["alcol_anidri"]
    alcol["totale_anidri"] = alcol["iniziale_anidri"] + alcol["totale_acquisti_anidri"]
    alcol["data_iniziale"] = da.isoformat() if da else ini["alcol"].get("data")
    for f, r in bottiglie.items():
        r["iniziale"] = iniziali_periodo["bottiglie"].get(f, 0.0)
        r["totale"] = r["iniziale"] + r["acquisti"] + r["riutilizzo"]
        r["finale"] = finali["bottiglie"].get(f, 0.0)
    for c, r in contr.items():
        r["iniziale"] = iniziali_periodo["contrassegni"].get(c, 0.0)
        r["totale"] = r["iniziale"] + r["acquisti"]
        r["finale"] = finali["contrassegni"].get(c, 0.0)
    for g, r in prodotto.items():
        r["iniziale"] = iniziali_periodo["prodotto"].get(g, 0.0)
        r["totale"] = r["iniziale"] + r["prodotto"]
        r["finale"] = finali["prodotto"].get(g, 0.0)
        r["prodotto_anidri"] = r["prodotto"] * float(g) / 100      # Ed (10/12/2026): Prodotto × gradazione

    complete = [l for l in lavorazioni if l["anidro"] is not None]
    semilavorato = {
        "alcol_litri": sum(l["alcol_litri"] for l in lavorazioni),
        "alcol_anidri": sum(l["alcol_anidri"] for l in lavorazioni),
        "alcolato_litri": sum(l["alcolato_litri"] for l in complete),
        "anidro_alcolato": sum(l["anidro"] for l in complete),
        "anidro_prodotto": produzioni_anidro,
        "percentuale_media": (sum(l["anidro"] for l in complete) / sum(l["alcolato_litri"] for l in complete) * 100
                              if complete and sum(l["alcolato_litri"] for l in complete) else None),
    }
    if semilavorato["anidro_prodotto"] > semilavorato["anidro_alcolato"] + 0.01 and not any(
            l["anidro"] is None for l in lavorazioni):
        controlli.append(Controllo(
            "avviso", f"Nel periodo il prodotto finito contiene {numero(produzioni_anidro)} L di alcol, più dei "
                      f"{numero(semilavorato['anidro_alcolato'])} L di Alcol del semilavorato (alcolato): controlla "
                      f"litri e % dell'alcolato o del prodotto."))

    return Riepilogo(da=da, a=a, formati=formati, gradazioni=gradazioni, contrassegni_chiavi=chiavi_c, alcol=alcol,
                     bottiglie=bottiglie, contrassegni=contr, lavorazioni=lavorazioni, semilavorato=semilavorato,
                     prodotto=prodotto, scarico=scarico, rettifiche=rettifiche, controlli=controlli)


def carico_alcol(r: Riepilogo) -> list[list]:
    """Registro "Materie prime – carico" (Ed, 10/12/2026): rimanenza, un rigo per acquisto, totale.
    Colonne come COLONNE_CARICO_ALCOL."""
    a = r.alcol
    grado_ini = a["iniziale_anidri"] / a["iniziale"] * 100 if a["iniziale"] else None
    righe = [[f"Rimanenza al {data_it(a['data_iniziale'])}" if a.get("data_iniziale") else "Rimanenza iniziale",
              "", "", "", "Riporti", f"{TIPOLOGIA_ALCOL} rimanenza", a["iniziale"], grado_ini, a["iniziale_anidri"],
              ""]]
    for m in a["acquisti"]:
        g = grado_alcol(m)
        nota = " · ".join(x for x in (m.get("note", ""), "" if m.get("doc_numero") else m.get("documento", "")) if x)
        righe.append([data_it(m["data"]), m.get("doc_tipo", ""), m.get("doc_numero", ""),
                      data_it(m.get("doc_data")), m.get("mittente", ""), m.get("tipologia") or TIPOLOGIA_ALCOL,
                      float(m["litri"]), g, anidri(m["litri"], g), nota])
    righe.append(["Totale", "", "", "", "", "", a["totale"], None, a["totale_anidri"], ""])
    return righe


def _messaggio_negativo(registro: str, chiave: str, valore: float, m: dict) -> str:
    quando = f"il {data_it(m['data'])} ({NOMI_TIPI[m['tipo']].lower()})"
    manca = numero(-valore)
    if registro == "alcol":
        return (f"Alcol: {quando} l'alcol usato supera quello disponibile di {manca} L. "
                f"Non è possibile: manca un acquisto oppure i litri della lavorazione sono sbagliati.")
    if registro == "bottiglie":
        return (f"Bottiglie {etichetta_formato(chiave)}: {quando} la giacenza va a {numero(valore, 0)}. "
                f"Mancano {numero(-valore, 0)} bottiglie: manca un carico?")
    if registro == "contrassegni":
        return (f"Contrassegni {etichetta_contrassegno(chiave)}: {quando} la giacenza va a {numero(valore, 0)}. "
                f"Mancano {numero(-valore, 0)} contrassegni.")
    return (f"Prodotto finito al {etichetta_gradazione(chiave)}: {quando} la giacenza va a {numero(valore)} L. "
            f"Mancano {manca} L: manca una produzione?")


def errori_alcol(dati: dict) -> list[str]:
    """Giacenze di alcol che andrebbero sotto zero: l'alcol usato non può mai superare quello disponibile."""
    return [k.messaggio for k in riepiloga(dati).controlli if k.livello == "errore" and k.registro == "alcol"]


def alcol_disponibile(dati: dict, data: dt.date) -> float:
    """Alcol in giacenza a fine giornata della data indicata (prima di nuovi movimenti)."""
    return riepiloga(dati, a=data).alcol["finale"]


def andamento_percentuale(dati: dict) -> list[dict]:
    """Tutte le lavorazioni con la % di alcol dell'alcolato, in ordine di data (per il monitoraggio interno)."""
    return [{"data": m["data"], "percentuale": float(m["percentuale"]), "alcolato_litri": m.get("alcolato_litri"),
             "alcol_litri": m["alcol_litri"]}
            for m in ordina(dati["movimenti"]) if m["tipo"] == LAVORAZIONE and m.get("percentuale") is not None]


# --------------------------------------------------------------------------- #
# Esportazione in Excel (stesso ordine dei registri)
# --------------------------------------------------------------------------- #
def esporta_excel(dati: dict, r: Riepilogo) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    wb = Workbook()
    ws = wb.active
    ws.title = "Registri"
    grassetto = Font(bold=True)
    titolo_sez = Font(bold=True, size=13)
    sfondo = PatternFill("solid", fgColor="DDEBF7")
    riga = 1

    def scrivi(valori, font=None, fill=None):
        nonlocal riga
        for col, v in enumerate(valori, start=1):
            cella = ws.cell(row=riga, column=col, value=v)
            if font:
                cella.font = font
            if fill:
                cella.fill = fill
        riga += 1

    def sezione(nome):
        nonlocal riga
        riga += 1
        scrivi([nome], titolo_sez)

    periodo = (f"dal {r.da:%d/%m/%Y}" if r.da else "dall'inizio") + (f" al {r.a:%d/%m/%Y}" if r.a else " a oggi")
    scrivi(["Registri contrassegni – Alpes d'OC", "", periodo], titolo_sez)
    scrivi(["Quadratura", "OK" if r.quadra else "DA SISTEMARE"], grassetto)
    for c in r.controlli:
        scrivi([c.livello.upper(), c.messaggio])

    sezione("ALCOL – MATERIE PRIME (carico)")
    scrivi(COLONNE_CARICO_ALCOL, grassetto, sfondo)
    carico = carico_alcol(r)
    for i, valori in enumerate(carico):
        scrivi(["" if v is None else v for v in valori], grassetto if i == len(carico) - 1 else None)
    riga += 1
    a = r.alcol
    scrivi(["ALCOL (riepilogo)", "Litri idrati", "Litri anidri"], grassetto, sfondo)
    scrivi(["Rimanenza iniziale", a["iniziale"], a["iniziale_anidri"]])
    scrivi(["Totale acquisti", a["totale_acquisti"], a["totale_acquisti_anidri"]], grassetto)
    scrivi(["Totale", a["totale"], a["totale_anidri"]], grassetto)
    scrivi(["Scaricato in lavorazione", a["utilizzato"], a["utilizzato_anidri"]])
    if a["rettifiche"]:
        scrivi(["Rettifiche (±)", a["rettifiche"], a["rettifiche_anidri"]])
    scrivi(["Rimanenza finale", a["finale"], a["finale_anidri"]], grassetto)

    sezione("BOTTIGLIE (pezzi)")
    scrivi([""] + [etichetta_formato(f) for f in r.formati], grassetto, sfondo)
    for nome, chiave in (("Rimanenza iniziale", "iniziale"), ("Acquisti", "acquisti"),
                         ("Ristoro/riutilizzo", "riutilizzo"), ("Totale", "totale"),
                         ("Scaricate", "scaricate"), ("Rettifiche (±)", "rettifiche"), ("Rimanenza finale", "finale")):
        if chiave == "rettifiche" and not any(r.bottiglie[f][chiave] for f in r.formati):
            continue
        scrivi([nome] + [r.bottiglie[f][chiave] for f in r.formati],
               grassetto if chiave in ("totale", "finale") else None)

    sezione("CONTRASSEGNI (pezzi)")
    scrivi([""] + [etichetta_contrassegno(c) for c in r.contrassegni_chiavi], grassetto, sfondo)
    for nome, chiave in (("Rimanenza iniziale", "iniziale"), ("Acquisti", "acquisti"), ("Totale", "totale"),
                         ("Utilizzati", "utilizzati"), ("Rettifiche (±)", "rettifiche"),
                         ("Rimanenza finale", "finale")):
        if chiave == "rettifiche" and not any(r.contrassegni[c][chiave] for c in r.contrassegni_chiavi):
            continue
        scrivi([nome] + [r.contrassegni[c][chiave] for c in r.contrassegni_chiavi],
               grassetto if chiave in ("totale", "finale") else None)
        if chiave == "acquisti":     # Ed (10/12/2026): la serie, che non entra nei totali
            scrivi(["Serie"] + [serie_contrassegno(dati, c) for c in r.contrassegni_chiavi])

    sezione("PRODOTTO SEMILAVORATO (processo produttivo)")
    scrivi(["Data", "Alcol usato L idrati", "Grado", "Alcol usato L anidri", "Alcolato L", "Alcol L", "% alcol",
            "Note"], grassetto, sfondo)
    for l in r.lavorazioni:
        scrivi([data_it(l["data"]), l["alcol_litri"], l["alcol_grado"], l["alcol_anidri"], l["alcolato_litri"],
                l["anidro"], l["percentuale"], l["note"]])
    s = r.semilavorato
    scrivi(["Totale", s["alcol_litri"], "", s["alcol_anidri"], s["alcolato_litri"], s["anidro_alcolato"],
            s["percentuale_media"]], grassetto)

    sezione("PRODOTTO FINITO (litri)")
    scrivi([""] + [etichetta_gradazione(g) for g in r.gradazioni], grassetto, sfondo)
    for nome, chiave in (("Rimanenza iniziale", "iniziale"), ("Prodotto", "prodotto"),
                         ("  di cui litri anidri (Prodotto × gradazione, non nel totale)", "prodotto_anidri"), ("Totale", "totale"),
                         ("Scaricato", "scaricato"), ("Rettifiche (±)", "rettifiche"),
                         ("Rimanenza finale", "finale")):
        if chiave == "rettifiche" and not any(r.prodotto[g][chiave] for g in r.gradazioni):
            continue
        scrivi([nome] + [r.prodotto[g][chiave] for g in r.gradazioni],
               grassetto if chiave in ("totale", "finale") else None)

    # Ed (10/12/2026): prima i litri di prodotto finito scaricati (senza suddivisione), poi le bottiglie
    sezione("SCARICO PRODOTTO FINITO IN LITRI")
    scrivi(["Gradazione", "Litri scaricati"], grassetto, sfondo)
    for g in r.gradazioni:
        scrivi([etichetta_gradazione(g), r.scarico[g]["totale_litri"]])

    sezione("SCARICO PRODOTTO IN BOTTIGLIE (pezzi)")
    scrivi(["Gradazione"] + [etichetta_formato(f) for f in r.formati] + ["Totale"], grassetto, sfondo)
    for g in r.gradazioni:
        scrivi([etichetta_gradazione(g)] + [r.scarico[g]["bottiglie"][f] for f in r.formati]
               + [sum(r.scarico[g]["bottiglie"].values())])

    ws.column_dimensions["A"].width = 30
    for col in "BCDEFGHIJ":
        ws.column_dimensions[col].width = 16
    for riga_celle in ws.iter_rows():
        for cella in riga_celle:
            if isinstance(cella.value, float):
                cella.number_format = "#,##0.###"
            cella.alignment = Alignment(vertical="top")

    wm = wb.create_sheet("Movimenti")
    wm.append(["Data", "Tipo", "Descrizione", "Documento", "Note"])
    for cella in wm[1]:
        cella.font = grassetto
    for m in ordina(dati["movimenti"]):
        if _nel_periodo(m, r.da, r.a):
            wm.append([data_it(m["data"]), NOMI_TIPI[m["tipo"]], descrivi(m), m.get("documento", ""),
                       m.get("note", "")])
    for col, larghezza in zip("ABCDE", (12, 28, 60, 20, 30)):
        wm.column_dimensions[col].width = larghezza

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
