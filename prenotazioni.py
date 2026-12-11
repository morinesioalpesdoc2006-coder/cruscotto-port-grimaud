"""
Prenotazioni Alpes d'OC – logica del cruscotto.

Il "database" è Google Calendar: ogni alloggio ha il suo calendario e ogni prenotazione è un evento
giornata intera. Lo stato della prenotazione è salvato nell'evento stesso:

  in_attesa  → richiesta da confermare. Sta nel calendario delle richieste (`yesalps.calendario_richieste`)
               con l'alloggio in `sync_alloggio`: così NON chiude le date da nessuna parte, nemmeno sul
               sito, che conta come occupato qualunque evento del calendario dell'alloggio. Regola di Ed
               (7/12/2026): le date si bloccano solo quando conferma, dopo l'accredito della caparra.
               Le richieste che il sito scrive direttamente nell'alloggio le sposta lì la sincronizzazione.
  confermata → evento normale nel calendario dell'alloggio. Blocca le date ovunque.
  rifiutata  → evento con titolo [RIFIUTATA]/[ANNULLATA], spostato nel calendario d'archivio
               (`generale.calendario_archivio`). Resta come storico e la sincronizzazione non lo ricrea.
               Senza archivio configurato resta dov'era come evento trasparente.

Il cruscotto (cruscotto.py) e la sincronizzazione (sync_calendari.py) usano entrambi queste funzioni.
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import threading
from dataclasses import dataclass
from urllib.parse import quote

from sync_calendari import (COPIA_EVENTO, ORIGINE_AGRI, ORIGINE_GOOGLE, ORIGINE_SITO, ORIGINE_YESALPS,
                            STATO_CONFERMATA, STATO_IN_ATTESA, STATO_RIFIUTATA, UN_GIORNO, da_evento_google,
                            origine_evento, stato_evento)

log = logging.getLogger("sync.prenotazioni")

ORIGINE_CRUSCOTTO = "cruscotto"
PREFISSI = ("[RICHIESTA]", "[DA CONFERMARE]", "[CONFERMATA]", "[RIFIUTATA]", "[ANNULLATA]",
            "[DA ASSEGNARE]", "[ASSEGNATA]", "[SCARTATA]", "[RITIRATA]")
NOMI_ORIGINE = {ORIGINE_AGRI: "agriturismo.it", ORIGINE_YESALPS: "YesAlps",
                ORIGINE_CRUSCOTTO: "Cruscotto", ORIGINE_SITO: "Sito web", ORIGINE_GOOGLE: "Google Calendar"}
COLORE = {ORIGINE_AGRI: "6", ORIGINE_YESALPS: "9"}       # arancione, blu
# Ed (10/12/2026): un'annullata si può riattivare per 7 giorni; dopo un mese esce dall'elenco delle annullate (resta
# nel calendario d'archivio e negli Excel).
GIORNI_RIATTIVA = 7
GIORNI_TRA_LE_ANNULLATE = 31
GIORNI_SCADENZA = 7          # dopo tanti giorni senza risposta una richiesta è "scaduta": avviso a Ed
# Casella da cui partono le email agli ospiti: solo in config.toml ([cruscotto] email_mittente), perché il
# repository è pubblico. Qui vuota: il pulsante ricorda di usare la casella dell'agriturismo.
MITTENTE_PREDEFINITO = ""


@dataclass
class Voce:
    """Una prenotazione come la mostra il cruscotto."""
    alloggio: str
    calendario: str
    evento: dict
    inizio: dt.date
    fine: dt.date
    stato: str
    origine: str                     # chiave di NOMI_ORIGINE
    titolo: str
    ospite: str = ""
    email: str = ""
    telefono: str = ""
    ospiti: str = ""
    prezzo: str = ""
    note: str = ""
    conflitto: bool = False          # si sovrappone a un'altra prenotazione attiva dello stesso alloggio
    ricevuta: dt.datetime | None = None   # quando è arrivata la richiesta (o è stata inserita)

    @property
    def notti(self) -> int:
        return (self.fine - self.inizio).days

    @property
    def origine_leggibile(self) -> str:
        return NOMI_ORIGINE.get(self.origine, self.origine)

    @property
    def scadenza(self) -> dt.datetime | None:
        """Entro quando rispondere a una richiesta (GIORNI_SCADENZA dopo l'arrivo)."""
        return self.ricevuta + dt.timedelta(days=GIORNI_SCADENZA) if self.ricevuta else None

    def scaduta(self, adesso: dt.datetime) -> bool:
        return self.stato == STATO_IN_ATTESA and self.scadenza is not None and adesso >= self.scadenza


# --------------------------------------------------------------------------- #
# Lettura
# --------------------------------------------------------------------------- #
def titolo_pulito(titolo: str) -> str:
    titolo = titolo.strip()
    cambiato = True
    while cambiato:
        cambiato = False
        for prefisso in PREFISSI:
            if titolo.upper().startswith(prefisso):
                titolo, cambiato = titolo[len(prefisso):].strip(), True
    return titolo


# Le modifiche ai calendari fatte dal cruscotto passano una alla volta su questo server: più persone possono usarlo
# insieme (9/12/2026). `globals().get`: resta lo stesso lucchetto anche quando il cruscotto ricarica questo file.
SCRITTURE = globals().get("SCRITTURE") or threading.RLock()


def firma(evento: dict) -> tuple:
    """Ciò che conta di un evento per capire se nel frattempo qualcun altro l'ha cambiato: stato, titolo, testo,
    date, stato della sincronizzazione e alloggio."""
    p = privato(evento)
    return (evento.get("status"), evento.get("summary"), evento.get("description"), evento.get("start"),
            evento.get("end"), p.get("sync_stato"), p.get("sync_alloggio"))


def privato(evento: dict) -> dict:
    return evento.get("extendedProperties", {}).get("private", {}) or {}


def ricevuta_evento(evento: dict, tz) -> dt.datetime | None:
    """Quando è arrivata la richiesta: `sync_ricevuta` (data della richiesta su YesAlps, o creazione
    dell'evento originale prima di uno spostamento) oppure la creazione dell'evento in Google."""
    return momento_google(privato(evento).get("sync_ricevuta") or evento.get("created") or "", tz)


def momento_google(valore: str, tz) -> dt.datetime | None:
    """"2026-12-10T08:00:00.000Z" (o ISO con fuso) → data e ora italiane; None se manca o non si legge."""
    if not valore:
        return None
    try:
        momento = dt.datetime.fromisoformat(valore.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if momento.tzinfo is None:                  # YesAlps può mandare l'ora senza fuso: è ora italiana
        momento = momento.replace(tzinfo=tz)
    return momento.astimezone(tz)


def _campo(descrizione: str, *etichette: str) -> str:
    for etichetta in etichette:
        trovato = re.search(rf"^\s*{etichetta}\s*:\s*(.+)$", descrizione, re.IGNORECASE | re.MULTILINE)
        if trovato:
            return trovato.group(1).strip()
    return ""


def _note(descrizione: str) -> str:
    """Le note sono l'ultima voce della descrizione e possono essere su più righe (es. quelle di YesAlps)."""
    trovato = re.search(r"^\s*Note\s*:\s*(.+)", descrizione, re.IGNORECASE | re.MULTILINE | re.DOTALL)
    return trovato.group(1).strip() if trovato else ""


def voce_da_evento(alloggio: dict, evento: dict, tz) -> Voce | None:
    p = da_evento_google(evento, tz)
    if p is None:
        return None
    descrizione = evento.get("description", "") or ""
    titolo = titolo_pulito(evento.get("summary", ""))
    ospite = _campo(descrizione, "Nome", "Ospite")
    if not ospite:
        ospite = titolo.split(" - ", 1)[-1] if " - " in titolo else titolo
    return Voce(
        alloggio=alloggio["nome"], calendario=alloggio["google_calendar_id"], evento=evento,
        inizio=p.inizio, fine=p.fine, stato=p.stato, origine=origine_evento(evento), titolo=titolo,
        ospite=ospite, email=_campo(descrizione, "Email", "E-mail"), telefono=_campo(descrizione, "Telefono", "Tel"),
        ospiti=_campo(descrizione, "Ospiti"), prezzo=_campo(descrizione, "Prezzo"), note=_note(descrizione),
        ricevuta=ricevuta_evento(evento, tz),
    )


def segna_conflitti(voci: list[Voce]) -> None:
    """Segna le prenotazioni attive che si sovrappongono nello stesso alloggio."""
    attive = [v for v in voci if v.stato != STATO_RIFIUTATA]
    for i, a in enumerate(attive):
        for b in attive[i + 1:]:
            if a.alloggio == b.alloggio and a.inizio < b.fine and b.inizio < a.fine:
                a.conflitto = b.conflitto = True


def calendario_richieste(config: dict) -> str:
    """Calendario delle richieste da confermare ("" se non configurato). Nato per le richieste YesAlps
    senza alloggio, dal 7/12/2026 raccoglie tutte le richieste in attesa (con l'alloggio in sync_alloggio)."""
    return (config.get("yesalps", {}) or {}).get("calendario_richieste", "") or ""


def alloggio_per_nome(config: dict, nome: str) -> dict | None:
    return next((a for a in config.get("alloggi", []) if a["nome"] == nome), None)


def in_richieste(voce: Voce, config: dict) -> bool:
    """La voce sta nel calendario delle richieste (in attesa), non in quello dell'alloggio."""
    cal = calendario_richieste(config)
    return bool(cal) and voce.calendario == cal


def elenca(google, config: dict, da: dt.date, a: dt.date, tz) -> tuple[list[Voce], list[str]]:
    """Tutte le prenotazioni di tutti gli alloggi tra `da` e `a`, comprese le richieste in attesa del
    calendario delle richieste (come voci del loro alloggio). Restituisce (voci, errori)."""
    voci: list[Voce] = []
    errori: list[str] = []
    for alloggio in config["alloggi"]:
        try:
            eventi = google.elenca(alloggio["google_calendar_id"], da, a)
        except Exception as errore:  # noqa: BLE001
            errori.append(f"{alloggio['nome']}: calendario non leggibile ({errore})")
            continue
        voci += [v for ev in eventi if (v := voce_da_evento(alloggio, ev, tz))]
    if cal := calendario_richieste(config):
        try:
            eventi = google.elenca(cal, da, a)
        except Exception as errore:  # noqa: BLE001
            errori.append(f"Richieste da confermare: calendario non leggibile ({errore})")
            eventi = []
        for ev in eventi:
            nome = privato(ev).get("sync_alloggio")
            if nome and (v := voce_da_evento({"nome": nome, "google_calendar_id": cal}, ev, tz)) \
                    and v.stato == STATO_IN_ATTESA:
                voci.append(v)
    segna_conflitti(voci)
    voci.sort(key=lambda v: (v.inizio, v.alloggio))
    return voci, errori


def libero(google, alloggio: dict, inizio: dt.date, fine: dt.date, tz, escludi_id: str | None = None) -> list[Voce]:
    """Prenotazioni confermate che occupano l'alloggio in quel periodo (una richiesta in attesa non occupa:
    le date restano prenotabili finché Ed non la conferma)."""
    eventi = google.elenca(alloggio["google_calendar_id"], inizio - UN_GIORNO, fine + UN_GIORNO)
    occupanti = []
    for ev in eventi:
        v = voce_da_evento(alloggio, ev, tz)
        if v and v.stato == STATO_CONFERMATA and ev.get("id") != escludi_id and v.inizio < fine and inizio < v.fine:
            occupanti.append(v)
    return occupanti


# --------------------------------------------------------------------------- #
# Azioni del cruscotto
# --------------------------------------------------------------------------- #
def _privato(evento: dict, **valori: str) -> dict:
    privato = dict(evento.get("extendedProperties", {}).get("private", {}))
    privato.update(valori)
    return {"private": privato}


def _memoria(voce: Voce) -> dict[str, str]:
    """Cosa deve sopravvivere quando un evento viene ricreato altrove: l'evento di partenza (le notifiche
    lo riconoscono) e quando è arrivata la richiesta."""
    memoria = {"sync_origine_id": privato(voce.evento).get("sync_origine_id") or voce.evento["id"]}
    if voce.ricevuta:
        memoria["sync_ricevuta"] = (privato(voce.evento).get("sync_ricevuta") or voce.evento.get("created")
                                    or voce.ricevuta.isoformat())
    return memoria


def _ricrea(google, voce: Voce, calendario: str, corpo: dict) -> dict:
    """Ricrea l'evento in un altro calendario con le modifiche di `corpo`, poi cancella l'originale.
    Prima la copia, poi la cancellazione: se qualcosa va storto non si perde nulla."""
    nuovo = {k: voce.evento[k] for k in (*COPIA_EVENTO, "status", "transparency") if k in voce.evento}
    nuovo.update(corpo)
    creato = google.crea(calendario, nuovo)
    google.elimina(voce.calendario, voce.evento["id"])
    return creato


def conferma(google, voce: Voce, config: dict | None = None) -> dict:
    """Conferma (di solito dopo l'accredito della caparra): da qui le date sono chiuse ovunque.
    Una richiesta del calendario delle richieste passa nel calendario del suo alloggio."""
    valori = {"sync_stato": STATO_CONFERMATA}
    corpo = {
        "status": "confirmed",
        "transparency": "opaque",
        "summary": f"[CONFERMATA] {voce.titolo}",
    }
    if not in_richieste(voce, config or {}):
        corpo["extendedProperties"] = _privato(voce.evento, **valori)
        return google.aggiorna(voce.calendario, voce.evento["id"], corpo)
    alloggio = alloggio_per_nome(config, voce.alloggio)
    if alloggio is None:
        raise ValueError(f"L'alloggio «{voce.alloggio}» non è più nella configurazione.")
    privati = dict(privato(voce.evento), **_memoria(voce), **valori)
    privati.pop("sync_alloggio", None)
    corpo["extendedProperties"] = {"private": privati}
    return _ricrea(google, voce, alloggio["google_calendar_id"], corpo)


def calendario_archivio(config: dict) -> str:
    """Calendario dove finiscono le richieste rifiutate e le prenotazioni annullate ("" se non configurato)."""
    return (config.get("generale", {}) or {}).get("calendario_archivio", "") or ""


def annullata(voce: Voce) -> bool:
    """Prenotazione confermata e poi annullata (non una richiesta rifiutata)."""
    return voce.stato == STATO_RIFIUTATA and voce.evento.get("summary", "").upper().startswith("[ANNULLATA]")


def chiusa_il(voce: Voce, tz) -> dt.datetime | None:
    """Quando è stata annullata o rifiutata: `sync_chiusa_il`, scritto da rifiuta(); per le più vecchie l'ultima
    modifica dell'evento (nell'archivio è la copia fatta in quel momento)."""
    return momento_google(privato(voce.evento).get("sync_chiusa_il") or voce.evento.get("updated")
                          or voce.evento.get("created") or "", tz)


def riattivabile(voce: Voce, adesso: dt.datetime, tz) -> bool:
    """Ed (10/12/2026): un'annullata si può riattivare entro GIORNI_RIATTIVA, se il soggiorno non è già finito."""
    quando = chiusa_il(voce, tz)
    return (annullata(voce) and quando is not None and adesso - quando <= dt.timedelta(days=GIORNI_RIATTIVA)
            and voce.fine > adesso.date())


def tra_le_annullate(voce: Voce, adesso: dt.datetime, tz) -> bool:
    """Annullate e rifiutate restano nell'elenco per un mese da quando sono state chiuse."""
    quando = chiusa_il(voce, tz)
    return quando is None or adesso - quando <= dt.timedelta(days=GIORNI_TRA_LE_ANNULLATE)


def riattiva(google, voce: Voce, config: dict) -> dict:
    """Ed (10/12/2026): una prenotazione annullata torna confermata nel calendario del suo alloggio e le date si
    richiudono ovunque. Prima la copia, poi la cancellazione dall'archivio: se qualcosa va storto non si perde nulla."""
    alloggio = alloggio_per_nome(config, voce.alloggio)
    if alloggio is None:
        raise ValueError(f"L'alloggio «{voce.alloggio}» non è più nella configurazione.")
    privati = dict(privato(voce.evento), sync_stato=STATO_CONFERMATA)
    for chiave in ("sync_alloggio", "sync_chiusa_il"):
        privati.pop(chiave, None)
    corpo = {"status": "confirmed", "transparency": "opaque", "summary": f"[CONFERMATA] {voce.titolo}",
             "extendedProperties": {"private": privati}}
    if voce.calendario == alloggio["google_calendar_id"]:          # annullata senza calendario d'archivio
        return google.aggiorna(voce.calendario, voce.evento["id"], corpo)
    nuovo = {k: voce.evento[k] for k in ("description", "start", "end") if k in voce.evento}
    creato = google.crea(alloggio["google_calendar_id"], dict(nuovo, **corpo))
    google.elimina(voce.calendario, voce.evento["id"])
    return creato


def rifiuta(google, voce: Voce, annullata: bool = False, archivio: str = "") -> dict:
    """Rifiuta una richiesta (o annulla una prenotazione confermata): le date tornano libere ovunque.

    Con `archivio`: l'evento viene ricreato lì (con l'alloggio di provenienza) e cancellato dall'alloggio.
    Prima si crea la copia, poi si cancella l'originale: se qualcosa va storto non si perde nulla.
    """
    corpo = {
        "status": "confirmed",
        "transparency": "transparent",
        "colorId": "8",
        "summary": f"{'[ANNULLATA]' if annullata else '[RIFIUTATA]'} {voce.titolo}",
        "extendedProperties": _privato(voce.evento, sync_stato=STATO_RIFIUTATA, sync_alloggio=voce.alloggio,
                                       sync_chiusa_il=dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                       **_memoria(voce)),
    }
    if not archivio:
        return google.aggiorna(voce.calendario, voce.evento["id"], corpo)
    copia = {k: voce.evento[k] for k in ("description", "start", "end") if k in voce.evento}
    # Nel calendario d'archivio il titolo deve dire di che alloggio era.
    copia["summary"] = corpo["summary"] + ("" if voce.alloggio in voce.titolo else f" ({voce.alloggio})")
    archiviato = google.crea(archivio, dict(copia, **{k: v for k, v in corpo.items() if k != "summary"}))
    google.elimina(voce.calendario, voce.evento["id"])
    return archiviato


def archiviate(google, config: dict, da: dt.date, a: dt.date, tz) -> list[Voce]:
    """Richieste rifiutate e prenotazioni annullate finite nell'archivio, come voci del loro alloggio."""
    cal = calendario_archivio(config)
    if not cal:
        return []
    voci = []
    for ev in google.elenca(cal, da, a):
        alloggio = ev.get("extendedProperties", {}).get("private", {}).get("sync_alloggio", "Archivio")
        if v := voce_da_evento({"nome": alloggio, "google_calendar_id": cal}, ev, tz):
            coda = f" ({alloggio})"                                    # aggiunta da rifiuta()
            v.titolo = v.titolo.removesuffix(coda)
            v.ospite = v.ospite.removesuffix(coda)
            voci.append(v)
    return voci


def descrizione_prenotazione(nome: str, email: str = "", telefono: str = "", ospiti: int | str = "",
                             prezzo: str = "", note: str = "", intestazione: str = "Prenotazione") -> str:
    righe = [intestazione, "OSPITE", f"Nome: {nome}"]
    righe += [f"Email: {email}"] if email else []
    righe += [f"Telefono: {telefono}"] if telefono else []
    righe += ["DETTAGLI"]
    righe += [f"Ospiti: {ospiti}"] if ospiti else []
    righe += [f"Prezzo: {prezzo}"] if prezzo else []
    righe += [f"\nNote: {note}"] if note else []
    return "\n".join(righe)


def nuova(google, alloggio: dict, inizio: dt.date, fine: dt.date, nome: str, email: str = "",
          telefono: str = "", ospiti: int | str = "", prezzo: str = "", note: str = "",
          confermata: bool = True, richieste: str = "", contatto: str = "") -> dict:
    """Prenotazione inserita da Ed. Se è ancora da confermare e c'è il calendario delle richieste
    (`richieste`), va lì: le date restano libere finché non la conferma. `contatto` = come è arrivata
    (Telefono, WhatsApp, Email, Di persona…), scritto nella descrizione."""
    if fine <= inizio:
        raise ValueError("La partenza deve essere dopo l'arrivo.")
    stato = STATO_CONFERMATA if confermata else STATO_IN_ATTESA
    privati = {"sync_source": ORIGINE_CRUSCOTTO, "sync_stato": stato}
    attesa = not confermata and bool(richieste)
    if attesa:
        privati["sync_alloggio"] = alloggio["nome"]
    corpo = {
        "summary": f"{'[CONFERMATA]' if confermata else '[DA CONFERMARE]'} {alloggio['nome']} - {nome}",
        "description": descrizione_prenotazione(nome, email, telefono, ospiti, prezzo, note,
                                                "Prenotazione inserita dal cruscotto"
                                                + (f" (contatto: {contatto})" if contatto else "")),
        "start": {"date": inizio.isoformat()},
        "end": {"date": fine.isoformat()},
        "status": "confirmed" if confermata else "tentative",
        "transparency": "transparent" if attesa else "opaque",
        "extendedProperties": {"private": privati},
    }
    return google.crea(richieste if attesa else alloggio["google_calendar_id"], corpo)


# --------------------------------------------------------------------------- #
# Modifica (dati cambiati dopo, es. via chat con l'ospite)
# --------------------------------------------------------------------------- #
ETICHETTE = {"Nome": ("Nome", "Ospite"), "Email": ("Email", "E-mail"), "Telefono": ("Telefono", "Tel"),
             "Ospiti": ("Ospiti",), "Prezzo": ("Prezzo",)}
INIZIO_NOTE = re.compile(r"^[ \t]*Note[ \t]*:", re.IGNORECASE | re.MULTILINE)


def aggiorna_descrizione(descrizione: str, campi: dict[str, str]) -> str:
    """Cambia nella descrizione dell'evento le righe "Etichetta: valore" (Nome, Email, Telefono, Ospiti,
    Prezzo) e le note finali, lasciando com'è tutto il resto (ogni portale scrive la descrizione a modo
    suo). Valore vuoto = riga tolta; campo che non c'era = riga aggiunta prima delle note."""
    note_trovate = INIZIO_NOTE.search(descrizione)
    testa = descrizione[:note_trovate.start()] if note_trovate else descrizione
    coda = descrizione[note_trovate.start():] if note_trovate else ""
    for chiave, valore in campi.items():
        if chiave == "Note":
            continue
        valore = " ".join(str(valore).split())            # una riga sola
        schema = re.compile(rf"^[ \t]*(?:{'|'.join(map(re.escape, ETICHETTE[chiave]))})[ \t]*:.*$\n?",
                            re.IGNORECASE | re.MULTILINE)
        if schema.search(testa):
            testa = schema.sub(lambda m: f"{chiave}: {valore}\n" if valore else "", testa, count=1)
        elif valore:
            testa = testa.rstrip("\n") + ("\n" if testa.strip() else "") + f"{chiave}: {valore}\n"
    if "Note" in campi:
        note = campi["Note"].strip()
        coda = f"Note: {note}" if note else ""
    testa = testa.rstrip("\n")
    return f"{testa}\n\n{coda}" if coda else testa


def modifica(google, voce: Voce, config: dict, alloggio: str | None = None, inizio: dt.date | None = None,
             fine: dt.date | None = None, campi: dict[str, str] | None = None) -> dict:
    """Cambia date, alloggio e dati dell'ospite di una prenotazione o richiesta.

    Una richiesta in attesa resta nel calendario delle richieste (cambia solo l'alloggio segnato); una
    prenotazione confermata che cambia alloggio viene ricreata nel calendario del nuovo alloggio."""
    inizio, fine = inizio or voce.inizio, fine or voce.fine
    if fine <= inizio:
        raise ValueError("La partenza deve essere dopo l'arrivo.")
    corpo: dict = {}
    if campi:
        descrizione = voce.evento.get("description", "") or ""
        nuova_descrizione = aggiorna_descrizione(descrizione, campi)
        if nuova_descrizione != descrizione:
            corpo["description"] = nuova_descrizione
    titolo = voce.evento.get("summary", "")
    nome = (campi or {}).get("Nome", "").strip()
    if nome and voce.ospite and nome != voce.ospite and voce.ospite in titolo:
        titolo = titolo.replace(voce.ospite, nome)
    if alloggio and alloggio != voce.alloggio and voce.alloggio in titolo:
        titolo = titolo.replace(voce.alloggio, alloggio)
    if titolo != voce.evento.get("summary", ""):
        corpo["summary"] = titolo
    if (inizio, fine) != (voce.inizio, voce.fine):
        corpo["start"], corpo["end"] = {"date": inizio.isoformat()}, {"date": fine.isoformat()}
    cambia_alloggio = bool(alloggio) and alloggio != voce.alloggio
    if cambia_alloggio and in_richieste(voce, config):
        corpo["extendedProperties"] = _privato(voce.evento, sync_alloggio=alloggio)
    elif cambia_alloggio:
        nuovo = alloggio_per_nome(config, alloggio)
        if nuovo is None:
            raise ValueError(f"L'alloggio «{alloggio}» non è nella configurazione.")
        corpo["extendedProperties"] = _privato(voce.evento, **_memoria(voce))
        return _ricrea(google, voce, nuovo["google_calendar_id"], corpo)
    if not corpo:
        return voce.evento
    return google.aggiorna(voce.calendario, voce.evento["id"], corpo)


def messaggio_ospite(voce: Voce, confermata: bool, struttura: str = "Alpes d'OC") -> tuple[str, str]:
    """(oggetto, testo) del messaggio già pronto per l'ospite: conferma o risposta negativa."""
    periodo = f"dal {voce.inizio:%d/%m/%Y} al {voce.fine:%d/%m/%Y}"
    nome = voce.ospite.split()[0].title() if voce.ospite else ""
    if confermata:
        oggetto = f"{struttura} – prenotazione confermata"
        testo = (f"Gentile {nome},\n\nsiamo lieti di confermare la sua prenotazione per {voce.alloggio} "
                 f"{periodo}.\n\nA presto!\n{struttura}")
    else:
        oggetto = f"{struttura} – la sua richiesta di prenotazione"
        testo = (f"Gentile {nome},\n\nla ringraziamo per la richiesta per {voce.alloggio} {periodo}. "
                 f"Purtroppo l'alloggio non è disponibile per queste date.\n\nCordiali saluti,\n{struttura}")
    return oggetto, testo


def messaggio_contatto(voce: Voce, struttura: str = "Alpes d'OC") -> tuple[str, str]:
    """(oggetto, inizio del testo) per scrivere all'ospite di una richiesta: il resto lo scrive Ed."""
    nome = voce.ospite.split()[0].title() if voce.ospite else ""
    oggetto = f"{struttura} – {voce.alloggio}, dal {voce.inizio:%d/%m/%Y} al {voce.fine:%d/%m/%Y}"
    testo = f"Gentile {nome},\n\n\n\nCordiali saluti,\n{struttura}"
    return oggetto, testo


def link_posta(email: str, oggetto: str, testo: str, programma: str = "outlook") -> str:
    """Link per scrivere un'email già impostata. "outlook" = Outlook sul web (Microsoft 365): parte dalla
    casella con cui si è entrati, cioè quella di alpesdoc.com; "mailto" = programma di posta predefinito."""
    if not email:
        return ""
    if programma == "outlook":
        return ("https://outlook.office.com/mail/deeplink/compose?"
                f"to={quote(email)}&subject={quote(oggetto)}&body={quote(testo)}")
    return f"mailto:{quote(email)}?subject={quote(oggetto)}&body={quote(testo)}"


def link_email(voce: Voce, confermata: bool, struttura: str = "Alpes d'OC", programma: str = "mailto") -> str:
    """Link per un'email con il messaggio di conferma o di rifiuto già scritto per l'ospite."""
    return link_posta(voce.email, *messaggio_ospite(voce, confermata, struttura), programma)


def link_scrivi(voce: Voce, struttura: str = "Alpes d'OC", programma: str = "outlook") -> str:
    """Link del pulsante "Scrivi": email all'ospite con oggetto e saluto già pronti."""
    return link_posta(voce.email, *messaggio_contatto(voce, struttura), programma)


def link_chiama(telefono: str) -> str:
    """Link del pulsante "Chiama" (tel:), "" se il numero non c'è."""
    numero = re.sub(r"[^0-9+]", "", telefono or "")
    return f"tel:{numero}" if len(re.sub(r"\D", "", numero)) >= 6 else ""


NOMI_STATO = {STATO_IN_ATTESA: "Da confermare", STATO_CONFERMATA: "Confermata", STATO_RIFIUTATA: "Rifiutata / annullata"}


def _nome_leggibile(testo: str) -> str:
    testo = " ".join((testo or "").split())
    return testo.title() if testo.isupper() or testo.islower() else testo


def contatti(voci: list[Voce], da_assegnare: list[Voce] = ()) -> list[dict]:
    """Rubrica di chi ha scritto per prenotare (pulsante "Scarica contatti"): una riga per persona,
    riconosciuta dall'email o dal telefono, con i dati della sua ultima richiesta. Dalla più recente.
    La città resta vuota: né il sito né YesAlps la comunicano."""
    da_assegnare_id = {id(v) for v in da_assegnare}
    persone: dict[str, list[Voce]] = {}
    for v in list(voci) + list(da_assegnare):
        if not (v.ospite.strip() or v.email.strip() or v.telefono.strip()):
            continue                                        # blocchi senza ospite
        cifre = re.sub(r"\D", "", v.telefono or "")
        chiave = ("e:" + v.email.strip().lower() if v.email.strip()
                  else "t:" + cifre[-9:] if len(cifre) >= 6 else "n:" + v.ospite.strip().lower())
        persone.setdefault(chiave, []).append(v)

    def quando(v: Voce) -> tuple:
        return (v.ricevuta.timestamp() if v.ricevuta else 0, v.inizio.toordinal())

    righe = []
    for elenco in persone.values():
        elenco.sort(key=quando)
        ultima = elenco[-1]
        ultimo = lambda campo: next((getattr(v, campo).strip() for v in reversed(elenco)  # noqa: E731
                                     if getattr(v, campo).strip()), "")
        nome = _nome_leggibile(ultimo("ospite"))
        if nome.lower() in ("ospite", "non disponibile"):
            nome = ""
        parti = nome.split(" ", 1)
        senza_alloggio = id(ultima) in da_assegnare_id
        righe.append({
            "Nome": parti[0], "Cognome": parti[1] if len(parti) > 1 else "", "Città": "",
            "Cellulare": ultimo("telefono"), "Email": ultimo("email").lower(),
            "Provenienza": ", ".join(sorted({v.origine_leggibile for v in elenco})),
            "Richieste": len(elenco),
            "Ultima richiesta ricevuta": ultima.ricevuta,
            "Alloggio": "Da assegnare" if senza_alloggio else ultima.alloggio,
            "Arrivo": ultima.inizio, "Partenza": ultima.fine,
            "Stato": "Da assegnare" if senza_alloggio else NOMI_STATO.get(ultima.stato, ultima.stato),
            "_ordine": quando(ultima),
        })
    righe.sort(key=lambda r: r.pop("_ordine"), reverse=True)
    return righe


def numero_whatsapp(telefono: str) -> str:
    """Numero nel formato di wa.me (solo cifre, con prefisso internazionale; italiano se manca)."""
    cifre = re.sub(r"\D", "", telefono or "")
    if (telefono or "").strip().startswith("00"):
        cifre = cifre[2:]
    elif len(cifre) in (9, 10) and cifre[0] in "03":      # cellulare o fisso italiano senza prefisso
        cifre = "39" + cifre
    return cifre if len(cifre) >= 8 else ""


def link_whatsapp(voce: Voce, confermata: bool, struttura: str = "Alpes d'OC") -> str:
    """Link WhatsApp all'ospite con lo stesso messaggio dell'email ("" se manca il telefono)."""
    numero = numero_whatsapp(voce.telefono)
    if not numero:
        return ""
    return f"https://wa.me/{numero}?text={quote(messaggio_ospite(voce, confermata, struttura)[1])}"


# --------------------------------------------------------------------------- #
# Importazione da YesAlps (chiamata dalla sincronizzazione)
# --------------------------------------------------------------------------- #
def scegli_alloggio(google, config: dict, richiesta, tz) -> tuple[dict | None, bool]:
    """Alloggio per una richiesta YesAlps: (alloggio, libero?). Prende il primo libero della tipologia."""
    candidati = [a for a in config["alloggi"] if a.get("yesalps")
                 and a.get("yesalps_codice_categoria") == richiesta.categoria
                 and (not richiesta.camera or not a.get("yesalps_codice_camera")
                      or a.get("yesalps_codice_camera") == richiesta.camera)]
    for alloggio in candidati:
        if not libero(google, alloggio, richiesta.inizio, richiesta.fine, tz):
            return alloggio, True
    return (candidati[0], False) if candidati else (None, False)


def _privati_yesalps(richiesta, **altri: str) -> dict:
    privati = {"sync_source": ORIGINE_YESALPS, "sync_uid": richiesta.uid, "sync_res": richiesta.id_yesalps,
               "sync_stato": STATO_IN_ATTESA, **altri}
    if getattr(richiesta, "ricevuta", ""):
        privati["sync_ricevuta"] = richiesta.ricevuta        # quando l'ospite l'ha inviata su YesAlps
    return {"private": privati}


def corpo_da_yesalps(richiesta, alloggio: dict, tra_le_richieste: bool = False) -> dict:
    """Richiesta YesAlps per un alloggio, da confermare. `tra_le_richieste`: va nel calendario delle
    richieste (con l'alloggio segnato), così non chiude le date finché Ed non la conferma."""
    tipo = "Prenotazione" if richiesta.stato.lower() == "reserved" else "Richiesta di prenotazione"
    return {
        "summary": f"[DA CONFERMARE] YesAlps – {alloggio['nome']} - {richiesta.nome or 'Ospite'}",
        "description": descrizione_prenotazione(
            richiesta.nome, richiesta.email, richiesta.telefono, richiesta.ospiti or "", "", richiesta.note,
            f"{tipo} da YesAlps\nRiferimento YesAlps: {richiesta.id_yesalps}"),
        "start": {"date": richiesta.inizio.isoformat()},
        "end": {"date": richiesta.fine.isoformat()},
        "status": "tentative",
        "transparency": "transparent" if tra_le_richieste else "opaque",
        "colorId": COLORE[ORIGINE_YESALPS],
        "extendedProperties": _privati_yesalps(
            richiesta, **({"sync_alloggio": alloggio["nome"]} if tra_le_richieste else {})),
    }


def corpo_richiesta_generica(richiesta) -> dict:
    """Evento per una richiesta YesAlps senza alloggio: aspetta che Ed scelga gli alloggi dal cruscotto."""
    tipo = "Prenotazione" if richiesta.stato.lower() == "reserved" else "Richiesta di disponibilità"
    return {
        "summary": f"[DA ASSEGNARE] YesAlps - {richiesta.nome or 'Ospite'}",
        "description": descrizione_prenotazione(
            richiesta.nome or "Ospite", richiesta.email, richiesta.telefono, richiesta.ospiti or "", "",
            richiesta.note, f"{tipo} da YesAlps (alloggio non indicato)\nRiferimento YesAlps: {richiesta.id_yesalps}"),
        "start": {"date": richiesta.inizio.isoformat()},
        "end": {"date": richiesta.fine.isoformat()},
        "status": "tentative",
        "transparency": "transparent",          # questo calendario non va sui portali: non deve segnare "occupato"
        "colorId": COLORE[ORIGINE_YESALPS],
        "extendedProperties": _privati_yesalps(richiesta),
    }


def importa_da_yesalps(google, config: dict, richieste: list, tz, dry_run: bool = False) -> tuple[list[str], list[str], list]:
    """Registra in Google le richieste lette da YesAlps.

    Con l'alloggio indicato: richiesta "da confermare" per il primo alloggio libero di quella tipologia,
    nel calendario delle richieste (non chiude le date finché Ed non conferma; senza quel calendario,
    nel calendario dell'alloggio).
    Senza alloggio (richieste generiche alla struttura): evento nel calendario `calendario_richieste`,
    da cui Ed sceglie gli alloggi nel cruscotto; se il calendario non è configurato, solo un avviso.

    Restituisce (messaggi, errori, richieste_registrate): solo le registrate vanno confermate come
    ricevute a YesAlps, così quelle non registrate vengono riproposte alla prossima esecuzione.
    I messaggi finiscono nel registro di GitHub Actions, che è pubblico: mai nomi o contatti degli ospiti.
    """
    messaggi: list[str] = []
    errori: list[str] = []
    registrate = []
    cal_richieste = calendario_richieste(config)
    calendari = [a["google_calendar_id"] for a in config["alloggi"] if a.get("yesalps")]
    calendari += [cal_richieste] if cal_richieste else []
    cal_archivio = calendario_archivio(config)
    calendari += [cal_archivio] if cal_archivio else []    # già rifiutate: non vanno ricreate
    nomi = {a["google_calendar_id"]: a["nome"] for a in config["alloggi"]}
    for r in richieste:
        try:
            periodo = f"{r.inizio:%d/%m/%Y} → {r.fine:%d/%m/%Y}"
            generica = not r.categoria and not r.camera
            esistenti = [(cal, ev) for cal in calendari for ev in google.cerca(cal, "sync_res", r.id_yesalps)]
            if r.annullata:
                for cal, ev in esistenti:
                    if cal == cal_archivio:
                        continue                   # già rifiutata o annullata da Ed
                    if cal == cal_richieste:
                        if not dry_run:
                            google.aggiorna(cal, ev["id"], {
                                "summary": f"[RITIRATA] {titolo_pulito(ev.get('summary', ''))}",
                                "extendedProperties": _privato(ev, sync_stato=STATO_RIFIUTATA)})
                        messaggi.append(f"❌ YesAlps: richiesta {periodo} ritirata dall'ospite")
                    else:
                        if not dry_run:
                            google.elimina(cal, ev["id"])
                        messaggi.append(f"❌ YesAlps: prenotazione {r.id_yesalps} annullata dall'ospite "
                                        f"({nomi.get(cal, 'alloggio')}, {periodo})")
                if not esistenti and generica:
                    messaggi.append(f"❌ YesAlps: richiesta {periodo} ritirata dall'ospite")
                registrate.append(r)
                continue
            if any(ev.get("extendedProperties", {}).get("private", {}).get("sync_uid") == r.uid
                   for _, ev in esistenti):
                registrate.append(r)       # già registrata (es. conferma di ricezione non arrivata)
                continue
            if generica:
                tipo = "prenotazione" if r.stato.lower() == "reserved" else "richiesta di disponibilità"
                dettagli = f"{periodo} ({(r.fine - r.inizio).days} notti, {r.ospiti} ospiti)"
                if cal_richieste:
                    if not dry_run:
                        google.crea(cal_richieste, corpo_richiesta_generica(r))
                    messaggi.append(f"📩 YesAlps: nuova {tipo} {dettagli}: scegli gli alloggi nel cruscotto")
                else:
                    messaggi.append(f"📩 YesAlps: nuova {tipo} {dettagli}, alloggio non indicato: "
                                    "rispondi dal portale YesAlps")
                registrate.append(r)
                continue
            alloggio, era_libero = scegli_alloggio(google, config, r, tz)
            if alloggio is None:
                errori.append(f"⚠️ YesAlps: prenotazione {r.id_yesalps} per la tipologia '{r.categoria}' "
                              "che non corrisponde a nessun alloggio in configurazione.")
                continue
            if not dry_run:
                google.crea(cal_richieste or alloggio["google_calendar_id"],
                            corpo_da_yesalps(r, alloggio, tra_le_richieste=bool(cal_richieste)))
            avviso = "" if era_libero else " ⚠️ DATE GIÀ OCCUPATE: controlla nel cruscotto"
            messaggi.append(f"🕓 {alloggio['nome']}: nuova richiesta da YesAlps {periodo} – da confermare{avviso}")
            registrate.append(r)
        except Exception as errore:  # noqa: BLE001
            errori.append(f"⚠️ YesAlps: prenotazione {r.id_yesalps} non registrata ({errore}).")
    return messaggi, errori, registrate


# --------------------------------------------------------------------------- #
# Richieste YesAlps senza alloggio (azioni del cruscotto)
# --------------------------------------------------------------------------- #
def richieste_da_assegnare(google, config: dict, da: dt.date, a: dt.date, tz) -> list[Voce]:
    """Richieste del calendario `calendario_richieste` ancora senza alloggio (non scartate, non ritirate)."""
    cal = calendario_richieste(config)
    if not cal:
        return []
    contenitore = {"nome": "Richiesta YesAlps", "google_calendar_id": cal}
    voci = [v for ev in google.elenca(cal, da, a)
            if not privato(ev).get("sync_alloggio") and (v := voce_da_evento(contenitore, ev, tz))]
    return sorted((v for v in voci if v.stato == STATO_IN_ATTESA), key=lambda v: v.inizio)


def assegna(google, richiesta: Voce, alloggi: list[dict], confermata: bool) -> list[dict]:
    """Assegna la richiesta agli alloggi scelti e la segna come assegnata. Confermata: le date si chiudono
    negli alloggi; da confermare: resta nel calendario delle richieste, con l'alloggio segnato."""
    if not alloggi:
        raise ValueError("Scegli almeno un alloggio.")
    dati = privato(richiesta.evento)
    riferimento = dati.get("sync_res", "")
    stato = STATO_CONFERMATA if confermata else STATO_IN_ATTESA
    creati = []
    for alloggio in alloggi:
        privati = {"sync_source": ORIGINE_YESALPS, "sync_res": riferimento,
                   "sync_uid": f"{dati.get('sync_uid', riferimento)}@{alloggio['google_calendar_id']}",
                   "sync_stato": stato}
        if richiesta.ricevuta:
            privati["sync_ricevuta"] = dati.get("sync_ricevuta") or richiesta.ricevuta.isoformat()
        if not confermata:
            privati["sync_alloggio"] = alloggio["nome"]
        creati.append(google.crea(richiesta.calendario if not confermata else alloggio["google_calendar_id"], {
            "summary": f"{'[CONFERMATA]' if confermata else '[DA CONFERMARE]'} YesAlps – {alloggio['nome']} - "
                       f"{richiesta.ospite or 'Ospite'}",
            "description": richiesta.evento.get("description", ""),
            "start": {"date": richiesta.inizio.isoformat()},
            "end": {"date": richiesta.fine.isoformat()},
            "status": "confirmed" if confermata else "tentative",
            "transparency": "opaque" if confermata else "transparent",
            "colorId": COLORE[ORIGINE_YESALPS],
            "extendedProperties": {"private": privati},
        }))
    google.aggiorna(richiesta.calendario, richiesta.evento["id"], {
        "summary": f"[ASSEGNATA] {richiesta.titolo} → {', '.join(a['nome'] for a in alloggi)}",
        "extendedProperties": _privato(richiesta.evento, sync_stato=STATO_CONFERMATA),
    })
    return creati


def scarta(google, richiesta: Voce) -> dict:
    """Richiesta non accettata: esce dalla lista, resta nel calendario come storico."""
    return google.aggiorna(richiesta.calendario, richiesta.evento["id"], {
        "summary": f"[SCARTATA] {richiesta.titolo}",
        "colorId": "8",
        "extendedProperties": _privato(richiesta.evento, sync_stato=STATO_RIFIUTATA),
    })
