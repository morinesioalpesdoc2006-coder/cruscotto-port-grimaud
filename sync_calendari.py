#!/usr/bin/env python3
"""
Sincronizzazione calendari prenotazioni – Port Grimaud
=======================================================

Calendario principale: Google Calendar. Le prenotazioni si inseriscono SOLO lì.

A ogni esecuzione, per ciascun alloggio configurato:
  1. legge le prenotazioni dal calendario Google dell'alloggio; le richieste ancora da confermare
     passano nel calendario delle richieste (se configurato): le date si bloccano solo alla conferma;
  2. scarica il calendario iCal esportato da Airbnb ("Esporta calendario" dell'annuncio) e copia in
     Google le prenotazioni arrivate da lì, già confermate (crea / sposta / cancella);
  3. scrive un feed iCal "Non disponibile" che Airbnb importa ("Importa calendario"), così le
     prenotazioni inserite a mano chiudono le date anche su Airbnb (pubblicato via GitHub Pages);
  4. invia un riepilogo su Telegram (opzionale).

Airbnb non dà accesso diretto ai privati (solo a software partner): il calendario iCal è il collegamento
gratuito. Contiene date e codice della prenotazione, non nome dell'ospite né prezzo.

Uso:
    python sync_calendari.py                 # esecuzione normale
    python sync_calendari.py --dry-run       # mostra cosa farebbe, non scrive nulla
    python sync_calendari.py --config altro.toml -v
"""
from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import logging
import os
import re
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable
from zoneinfo import ZoneInfo

import requests

import rete_google

log = logging.getLogger("sync")

ORIGINE_GOOGLE = "google"
ORIGINE_AIRBNB = "airbnb"
STATO_IN_ATTESA = "in_attesa"      # da confermare: NON blocca le date (regola di Ed, 7/12/2026)
STATO_CONFERMATA = "confermata"    # l'unico stato che chiude le date sul sito e sui portali
STATO_RIFIUTATA = "rifiutata"      # rifiutata o annullata dal cruscotto: non blocca più nulla
UID_SUFFIX = "@portgrimaud-sync"
TITOLO_FEED = "Non disponibile"
UN_GIORNO = dt.timedelta(days=1)


# --------------------------------------------------------------------------- #
# Modello
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class Prenotazione:
    inizio: dt.date          # giorno di arrivo
    fine: dt.date            # giorno di partenza (esclusa: non è una notte occupata)
    uid: str
    titolo: str = ""
    origine: str = ORIGINE_GOOGLE
    google_id: str | None = None
    stato: str = STATO_CONFERMATA
    calendario: str | None = None    # dove sta l'evento, se non nel calendario dell'alloggio (es. le richieste)
    codice: str = ""                 # codice della prenotazione sul portale (Airbnb: HM…), se c'è

    def blocca(self) -> bool:
        """Solo le prenotazioni confermate chiudono le date: una richiesta in attesa lascia l'alloggio
        prenotabile da altri finché Ed non la conferma (regola del 7/12/2026)."""
        return self.stato == STATO_CONFERMATA

    def notti(self) -> Iterable[dt.date]:
        giorno = self.inizio
        while giorno < self.fine:
            yield giorno
            giorno += UN_GIORNO

    @property
    def uid_feed(self) -> str:
        base = self.google_id or self.uid
        return hashlib.sha1(base.encode()).hexdigest()[:20] + UID_SUFFIX


@dataclass
class Esito:
    messaggi: list[str] = field(default_factory=list)
    errori: list[str] = field(default_factory=list)
    notti: set[dt.date] = field(default_factory=set)   # notti occupate da oggi in poi
    # Airbnb non scaricato per un intoppo che di solito passa da solo (403, portale giù):
    # diventa un errore solo se dura a lungo (controlla_portale)
    intoppi: list[str] = field(default_factory=list)


def periodo(inizio: dt.date, fine: dt.date) -> str:
    return f"{inizio:%d/%m/%Y} → {fine:%d/%m/%Y}"


# --------------------------------------------------------------------------- #
# iCal: lettura e scrittura (senza dipendenze esterne)
# --------------------------------------------------------------------------- #
def _righe_ics(testo: str) -> list[str]:
    """Separa le righe e ricompone quelle spezzate (RFC 5545, 'line folding')."""
    righe: list[str] = []
    for riga in testo.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if riga[:1] in (" ", "\t") and righe:
            righe[-1] += riga[1:]
        elif riga.strip():
            righe.append(riga.rstrip())
    return righe


def _data_ics(valore: str, tz: ZoneInfo) -> dt.date:
    valore = valore.strip()
    if "T" not in valore:
        return dt.datetime.strptime(valore[:8], "%Y%m%d").date()
    momento = dt.datetime.strptime(valore[:15], "%Y%m%dT%H%M%S")
    if valore.endswith("Z"):
        momento = momento.replace(tzinfo=dt.timezone.utc).astimezone(tz)
    return momento.date()


def _testo_ics(valore: str) -> str:
    return (valore.replace("\\n", " ").replace("\\N", " ").replace("\\,", ",")
            .replace("\\;", ";").replace("\\\\", "\\").strip())


def _escape_ics(valore: str) -> str:
    return (valore.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,")
            .replace("\n", "\\n"))


def leggi_ics(testo: str, origine: str, tz: ZoneInfo) -> list[Prenotazione]:
    prenotazioni: list[Prenotazione] = []
    evento: dict[str, str] | None = None
    for riga in _righe_ics(testo):
        if riga.upper() == "BEGIN:VEVENT":
            evento = {}
        elif riga.upper() == "END:VEVENT":
            if evento is not None:
                p = _prenotazione_da_ics(evento, origine, tz)
                if p:
                    prenotazioni.append(p)
            evento = None
        elif evento is not None and ":" in riga:
            chiave, valore = riga.split(":", 1)
            evento[chiave.split(";", 1)[0].upper()] = valore
    return prenotazioni


def _prenotazione_da_ics(ev: dict[str, str], origine: str, tz: ZoneInfo) -> Prenotazione | None:
    if ev.get("STATUS", "").upper() == "CANCELLED" or "DTSTART" not in ev:
        return None
    try:
        inizio = _data_ics(ev["DTSTART"], tz)
        fine = _data_ics(ev["DTEND"], tz) if "DTEND" in ev else inizio + UN_GIORNO
    except ValueError:
        log.warning("Evento iCal con date non leggibili, ignorato (UID %s).", ev.get("UID", "?"))  # niente nomi: log pubblico
        return None
    if fine <= inizio:
        fine = inizio + UN_GIORNO
    titolo = _testo_ics(ev.get("SUMMARY", ""))
    uid = ev.get("UID", "").strip() or hashlib.sha1(f"{inizio}{fine}{titolo}".encode()).hexdigest()
    return Prenotazione(inizio, fine, uid, titolo, origine, codice=codice_prenotazione(ev.get("DESCRIPTION", "")))


def codice_prenotazione(descrizione: str) -> str:
    """Codice della prenotazione Airbnb (es. HMABCD1234) dal link "Reservation URL" della descrizione."""
    trovato = re.search(r"/reservations/details/([A-Z0-9]{6,})", _testo_ics(descrizione))
    return trovato.group(1) if trovato else ""


# Airbnb esporta anche le date chiuse a mano dall'host come "Airbnb (Not available)": non sono prenotazioni.
BLOCCHI_AIRBNB = ("not available", "non disponibile", "blocked", "bloccato")


def solo_blocco(p: Prenotazione) -> bool:
    titolo = p.titolo.lower()
    return any(parola in titolo for parola in BLOCCHI_AIRBNB) and not p.codice


def genera_ics(prenotazioni: Iterable[Prenotazione], nome_calendario: str, adesso: dt.datetime | None = None) -> str:
    stamp = (adesso or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    righe = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Port Grimaud//Sincronizzazione calendari//IT",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_escape_ics(nome_calendario)}",
    ]
    for p in sorted(prenotazioni, key=lambda x: (x.inizio, x.fine, x.uid_feed)):
        righe += [
            "BEGIN:VEVENT",
            f"UID:{p.uid_feed}",
            f"DTSTAMP:{stamp}",
            f"DTSTART;VALUE=DATE:{p.inizio:%Y%m%d}",
            f"DTEND;VALUE=DATE:{p.fine:%Y%m%d}",
            f"SUMMARY:{TITOLO_FEED}",
            "TRANSP:OPAQUE",
            "END:VEVENT",
        ]
    righe.append("END:VCALENDAR")
    return "\r\n".join(righe) + "\r\n"


def _senza_timestamp(ics: str) -> str:
    return "\n".join(r for r in ics.splitlines() if not r.startswith("DTSTAMP:"))


def scrivi_feed_se_cambiato(percorso: Path, contenuto: str) -> bool:
    """Riscrive il file solo se le prenotazioni sono cambiate (evita commit inutili)."""
    if percorso.exists() and _senza_timestamp(percorso.read_text(encoding="utf-8")) == _senza_timestamp(contenuto):
        return False
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(contenuto, encoding="utf-8", newline="")
    return True


ATTESE_NUOVO_TENTATIVO = (5, 20)        # secondi prima del 2° e del 3° tentativo di scaricare un calendario


def descrivi_errore_rete(errore: Exception) -> str:
    """L'errore di uno scaricamento, senza l'indirizzo: il registro di GitHub Actions è pubblico."""
    risposta = getattr(errore, "response", None)
    if risposta is not None and getattr(risposta, "status_code", None):
        return f"{risposta.status_code} {risposta.reason or ''}".strip()
    if isinstance(errore, requests.Timeout):
        return "nessuna risposta in 30 secondi"
    if isinstance(errore, requests.ConnectionError):
        return "portale non raggiungibile"
    return type(errore).__name__ if isinstance(errore, requests.RequestException) else str(errore)


def errore_passeggero(errore: Exception) -> bool:
    """Rifiuto (403, 429), guasto del portale (5xx) o rete: di solito al giro dopo passa da solo.
    Un link sbagliato (404) o una risposta che non è un calendario invece no."""
    risposta = getattr(errore, "response", None)
    codice = getattr(risposta, "status_code", None) if risposta is not None else None
    if codice:
        return codice in (403, 429) or codice >= 500
    return isinstance(errore, (requests.ConnectionError, requests.Timeout))


def scarica_ics(url: str, attendi: Callable[[float], None] = time.sleep) -> str:
    """Scarica un calendario iCal. Un portale ogni tanto rifiuta per qualche secondo (403) o non risponde:
    si riprova due volte prima di segnalare l'errore (così una sincronizzazione non fallisce per un intoppo)."""
    for attesa in (*ATTESE_NUOVO_TENTATIVO, None):
        try:
            risposta = requests.get(url, timeout=30, headers={"User-Agent": "cruscotto-calendar-sync/1.0"})
            if risposta.status_code in (403, 429) or risposta.status_code >= 500:
                risposta.raise_for_status()
            break
        except requests.RequestException as errore:
            if attesa is None:
                raise
            log.info("Calendario non scaricato (%s): nuovo tentativo tra %s secondi.",
                     descrivi_errore_rete(errore), attesa)
            attendi(attesa)
    risposta.raise_for_status()
    testo = risposta.text
    if "BEGIN:VCALENDAR" not in testo:
        raise ValueError("la risposta non è un calendario iCal (link scaduto o errato?)")
    return testo


# --------------------------------------------------------------------------- #
# Google Calendar
# --------------------------------------------------------------------------- #
class CalendarioGoogle:
    """Accesso a Google Calendar tramite service account (nessun login interattivo)."""

    SCOPES = ["https://www.googleapis.com/auth/calendar.events"]

    def __init__(self, percorso_credenziali: str | None):
        from google.oauth2 import service_account

        info = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if info:
            chiave = json.loads(info)
            self._nuove_credenziali = lambda: service_account.Credentials.from_service_account_info(
                chiave, scopes=self.SCOPES)
        elif percorso_credenziali and Path(percorso_credenziali).exists():
            self._nuove_credenziali = lambda: service_account.Credentials.from_service_account_file(
                percorso_credenziali, scopes=self.SCOPES)
        else:
            raise SystemExit("Credenziali Google mancanti: imposta GOOGLE_SERVICE_ACCOUNT_JSON "
                             "oppure 'credenziali_google' nel file di configurazione.")
        # Una scorta di collegamenti, ognuno usato da una sola richiesta alla volta: il cruscotto online è
        # condiviso da più persone e un collegamento usato da due richieste insieme fa crollare il programma.
        self._collegamenti = rete_google.Collegamenti(self._nuovo_collegamento)
        self._collegamenti.rendi(self._collegamenti.prendi())     # il primo subito: credenziali sbagliate = errore qui

    def _nuovo_collegamento(self):
        """Collegamento nuovo con credenziali tutte sue (anche il rinnovo dell'accesso non si condivide)."""
        from googleapiclient.discovery import build

        return build("calendar", "v3", http=rete_google.http_autorizzato(self._nuove_credenziali()),
                     cache_discovery=False)

    def _esegui(self, richiesta):
        return rete_google.esegui(self._collegamenti, richiesta)

    def evento(self, calendario: str, evento_id: str) -> dict | None:
        """L'evento com'è adesso su Google; None se non c'è più."""
        from googleapiclient.errors import HttpError

        try:
            evento = self._esegui(lambda api: api.events().get(calendarId=calendario, eventId=evento_id))
        except HttpError as errore:
            if getattr(errore, "status_code", None) in (404, 410) or getattr(errore.resp, "status", None) in (404, 410):
                return None
            raise
        return None if evento.get("status") == "cancelled" else evento

    def elenca(self, calendario: str, da: dt.date, a: dt.date) -> list[dict]:
        eventi: list[dict] = []
        token = None
        while True:
            risposta = self._esegui(lambda api, token=token: api.events().list(
                calendarId=calendario,
                timeMin=f"{da.isoformat()}T00:00:00Z",
                timeMax=f"{a.isoformat()}T00:00:00Z",
                singleEvents=True,
                maxResults=2500,
                pageToken=token,
            ))
            eventi += risposta.get("items", [])
            token = risposta.get("nextPageToken")
            if not token:
                return eventi

    def cerca(self, calendario: str, chiave: str, valore: str) -> list[dict]:
        """Eventi con una certa proprietà privata (es. sync_source = airbnb)."""
        eventi: list[dict] = []
        token = None
        while True:
            risposta = self._esegui(lambda api, token=token: api.events().list(
                calendarId=calendario, privateExtendedProperty=f"{chiave}={valore}", maxResults=250,
                pageToken=token))
            eventi += [e for e in risposta.get("items", []) if e.get("status") != "cancelled"]
            token = risposta.get("nextPageToken")
            if not token:
                return eventi

    def crea(self, calendario: str, corpo: dict) -> dict:
        return self._esegui(lambda api: api.events().insert(calendarId=calendario, body=corpo))

    def aggiorna(self, calendario: str, evento_id: str, corpo: dict) -> dict:
        return self._esegui(lambda api: api.events().patch(calendarId=calendario, eventId=evento_id, body=corpo))

    def elimina(self, calendario: str, evento_id: str) -> None:
        self._esegui(lambda api: api.events().delete(calendarId=calendario, eventId=evento_id))


def _data_google(campo: dict, tz: ZoneInfo) -> dt.date | None:
    if "date" in campo:
        return dt.date.fromisoformat(campo["date"])
    if "dateTime" in campo:
        return dt.datetime.fromisoformat(campo["dateTime"]).astimezone(tz).date()
    return None


def stato_evento(evento: dict) -> str | None:
    """Stato della prenotazione; None per eventi annullati o semplici promemoria ("Disponibile")."""
    if evento.get("status") == "cancelled":
        return None
    salvato = evento.get("extendedProperties", {}).get("private", {}).get("sync_stato")
    if salvato in (STATO_IN_ATTESA, STATO_CONFERMATA, STATO_RIFIUTATA):
        return salvato
    if evento.get("transparency") == "transparent":
        return None
    # Le richieste del sito arrivano come eventi "provvisori".
    return STATO_IN_ATTESA if evento.get("status") == "tentative" else STATO_CONFERMATA


def da_evento_google(evento: dict, tz: ZoneInfo) -> Prenotazione | None:
    stato = stato_evento(evento)
    if stato is None:
        return None
    inizio = _data_google(evento.get("start", {}), tz)
    fine = _data_google(evento.get("end", {}), tz)
    if not inizio or not fine:
        return None
    if fine <= inizio:
        fine = inizio + UN_GIORNO
    privato = evento.get("extendedProperties", {}).get("private", {})
    return Prenotazione(
        inizio=inizio,
        fine=fine,
        uid=privato.get("sync_uid") or evento["id"],
        titolo=evento.get("summary", ""),
        origine=privato.get("sync_source", ORIGINE_GOOGLE),
        google_id=evento["id"],
        stato=stato,
    )


PREFISSO_IN_ATTESA = "[DA CONFERMARE] "
ORIGINE_SITO = "sito"


def origine_evento(evento: dict) -> str:
    """Da dove arriva un evento: sync_source se c'è; le richieste del sito le scrive un service account."""
    privato = evento.get("extendedProperties", {}).get("private", {})
    if privato.get("sync_source"):
        return privato["sync_source"]
    creatore = evento.get("creator", {}).get("email", "")
    if creatore.endswith("gserviceaccount.com") or evento.get("summary", "").upper().startswith("[RICHIESTA]"):
        return ORIGINE_SITO
    return ORIGINE_GOOGLE


def corpo_evento_airbnb(p: Prenotazione) -> dict:
    """Prenotazione arrivata da Airbnb: è già confermata (l'ospite ha pagato su Airbnb), quindi va nel calendario
    dell'alloggio e chiude le date. Nome e prezzo Airbnb non li manda: si aggiungono dal cruscotto."""
    titolo = f"Airbnb – {p.codice}" if p.codice else "Airbnb – Prenotazione"
    privato = {"sync_source": ORIGINE_AIRBNB, "sync_uid": p.uid, "sync_stato": STATO_CONFERMATA}
    if p.codice:
        privato["sync_codice"] = p.codice
    righe = ["Importata automaticamente da Airbnb."]
    righe += [f"Codice prenotazione: {p.codice}"] if p.codice else []
    righe += ["Date spostate o annullate su Airbnb si aggiornano da sole."]
    return {
        "summary": titolo,
        "description": "\n".join(righe),
        "start": {"date": p.inizio.isoformat()},
        "end": {"date": p.fine.isoformat()},
        "status": "confirmed",
        "transparency": "opaque",
        "colorId": "4",
        "extendedProperties": {"private": privato},
    }


COPIA_EVENTO = ("summary", "description", "start", "end", "colorId")


def corpo_in_richieste(evento: dict, alloggio: str) -> dict:
    """Copia di una richiesta in attesa per il calendario delle richieste: ricorda l'alloggio, l'evento
    di partenza (per non copiarla due volte) e quando è arrivata."""
    privato = dict(evento.get("extendedProperties", {}).get("private", {}))
    privato.setdefault("sync_source", origine_evento(evento))
    privato.setdefault("sync_origine_id", evento["id"])
    if evento.get("created"):
        privato.setdefault("sync_ricevuta", evento["created"])
    privato.update(sync_alloggio=alloggio, sync_stato=STATO_IN_ATTESA)
    corpo = {k: evento[k] for k in COPIA_EVENTO if k in evento}
    corpo.update(status="tentative", transparency="transparent", extendedProperties={"private": privato})
    return corpo


# --------------------------------------------------------------------------- #
# Sincronizzazione di un alloggio
# --------------------------------------------------------------------------- #
def _intervalli(notti: Iterable[dt.date]) -> list[tuple[dt.date, dt.date]]:
    """Raggruppa notti consecutive in intervalli (arrivo, partenza)."""
    risultato: list[tuple[dt.date, dt.date]] = []
    for notte in sorted(set(notti)):
        if risultato and risultato[-1][1] == notte:
            risultato[-1] = (risultato[-1][0], notte + UN_GIORNO)
        else:
            risultato.append((notte, notte + UN_GIORNO))
    return risultato


def importa_da_airbnb(
    alloggio: dict, native: list[Prenotazione], importate: dict[str, Prenotazione],
    google, oggi: dt.date, tz: ZoneInfo, dry_run: bool, scarica: Callable[[str], str], esito: Esito,
    rifiutate: set[str] | None = frozenset(),
) -> None:
    """Copia in Google le prenotazioni del calendario Airbnb dell'alloggio (`airbnb_ical_url`).
    `importate`: quelle già in Google. `rifiutate`: UID di quelle che Ed ha annullato dal cruscotto (spostate
    nell'archivio): non vanno reimportate. None = archivio non leggibile → import saltato per sicurezza.
    I messaggi finiscono nel registro pubblico di GitHub Actions: niente codici né nomi."""
    nome, calendario = alloggio["nome"], alloggio["google_calendar_id"]
    url = (alloggio.get("airbnb_ical_url") or "").strip()
    if not url:
        return
    if rifiutate is None:
        esito.errori.append(f"⚠️ {nome}: archivio non leggibile, import da Airbnb saltato "
                            "(altrimenti tornerebbero le prenotazioni annullate).")
        return
    try:
        testo = scarica(url)
    except Exception as errore:  # noqa: BLE001
        if errore_passeggero(errore):       # si riprova al giro dopo; errore solo se dura (controlla_portale)
            esito.intoppi.append(f"{nome}: {descrivi_errore_rete(errore)}")
        else:
            esito.errori.append(f"⚠️ {nome}: calendario Airbnb non scaricato "
                                f"({descrivi_errore_rete(errore)}). Import saltato.")
        return

    tutte = [p for p in leggi_ics(testo, ORIGINE_AIRBNB, tz) if not solo_blocco(p)]
    periodi_nativi = {(p.inizio, p.fine) for p in native if p.blocca()}   # solo queste vanno nel nostro feed
    da_airbnb = [
        p for p in tutte
        if p.fine > oggi
        and not p.uid.endswith(UID_SUFFIX)          # nostri blocchi riesportati
        and p.titolo != TITOLO_FEED
        and (p.inizio, p.fine) not in periodi_nativi  # eco di una prenotazione già in Google
        and p.uid not in rifiutate                     # annullata da Ed, ora in archivio
    ]

    visti: set[str] = set()
    for p in da_airbnb:
        visti.add(p.uid)
        esistente = importate.get(p.uid)
        if esistente is None:
            esito.messaggi.append(f"🏠 {nome}: nuova prenotazione da Airbnb {periodo(p.inizio, p.fine)}")
            google_id = None if dry_run else google.crea(calendario, corpo_evento_airbnb(p))["id"]
            importate[p.uid] = dataclasses.replace(p, google_id=google_id, stato=STATO_CONFERMATA)
        elif (esistente.inizio, esistente.fine) != (p.inizio, p.fine):
            esito.messaggi.append(f"✏️ {nome}: prenotazione Airbnb spostata "
                                  f"{periodo(esistente.inizio, esistente.fine)} ⇒ {periodo(p.inizio, p.fine)}")
            if not dry_run:
                google.aggiorna(esistente.calendario or calendario, esistente.google_id,
                                {"start": {"date": p.inizio.isoformat()}, "end": {"date": p.fine.isoformat()}})
            importate[p.uid] = dataclasses.replace(esistente, inizio=p.inizio, fine=p.fine)

    sparite = [p for uid, p in importate.items() if uid not in visti and p.fine > oggi]
    if sparite and not tutte and len(sparite) > 1:
        esito.errori.append(f"⚠️ {nome}: Airbnb ha restituito un calendario vuoto; "
                            f"non cancello {len(sparite)} prenotazioni per sicurezza. Controlla su Airbnb.")
        return
    for p in sparite:
        esito.messaggi.append(f"❌ {nome}: prenotazione Airbnb annullata {periodo(p.inizio, p.fine)}")
        if not dry_run and p.google_id:
            google.elimina(p.calendario or calendario, p.google_id)
        del importate[p.uid]


def sposta_in_richieste(
    alloggio: dict, eventi: list[dict], google, cal_richieste: str, richieste: list[dict] | None,
    oggi: dt.date, tz: ZoneInfo, dry_run: bool, esito: Esito,
) -> list[dict]:
    """Le richieste in attesa trovate nel calendario dell'alloggio (es. quelle che scrive il sito) passano
    nel calendario delle richieste: lì non chiudono le date, nemmeno sul sito, che conta come occupato
    qualunque evento dell'alloggio. Prima la copia, poi la cancellazione: se qualcosa va storto non si
    perde nulla, e al giro dopo la copia già fatta viene riconosciuta (sync_origine_id).
    `richieste` = eventi già nel calendario delle richieste per questo alloggio (la lista si allunga con
    le copie); None = non leggibile → niente spostamenti. Restituisce gli eventi rimasti nell'alloggio."""
    nome, calendario = alloggio["nome"], alloggio["google_calendar_id"]
    da_spostare = [ev for ev in eventi if (p := da_evento_google(ev, tz))
                   and p.stato == STATO_IN_ATTESA and p.fine > oggi]
    if not da_spostare:
        return eventi
    if richieste is None:
        esito.errori.append(f"⚠️ {nome}: calendario delle richieste non leggibile, {len(da_spostare)} richieste "
                            "in attesa non spostate (il sito le vede ancora occupate).")
        return eventi
    gia_copiate = {ev.get("extendedProperties", {}).get("private", {}).get("sync_origine_id") for ev in richieste}
    for ev in da_spostare:
        p = da_evento_google(ev, tz)
        if dry_run:
            richieste.append(dict(corpo_in_richieste(ev, nome), id=f"prova-{ev['id']}"))
        else:
            if ev["id"] not in gia_copiate:
                richieste.append(google.crea(cal_richieste, corpo_in_richieste(ev, nome)))
            google.elimina(calendario, ev["id"])
        esito.messaggi.append(f"📥 {nome}: richiesta {periodo(p.inizio, p.fine)} tra quelle da confermare "
                              "(date libere finché non la confermi)")
    spostati = {ev["id"] for ev in da_spostare}
    return [ev for ev in eventi if ev["id"] not in spostati]


def sincronizza_alloggio(
    alloggio: dict, google, stato: dict, generale: dict, oggi: dt.date,
    dry_run: bool = False, scarica: Callable[[str], str] = scarica_ics,
    rifiutate_airbnb: set[str] | None = frozenset(),
    cal_richieste: str = "", richieste: list[dict] | None = (),
) -> Esito:
    """`cal_richieste`: calendario delle richieste da confermare ("" = non usato: le richieste in attesa
    restano nell'alloggio, comunque senza chiudere le date sui portali). `richieste`: i suoi eventi in
    attesa per questo alloggio; None = calendario non leggibile → niente spostamenti."""
    esito = Esito()
    nome, calendario = alloggio["nome"], alloggio["google_calendar_id"]
    tz = ZoneInfo(generale.get("fuso_orario", "Europe/Rome"))
    orizzonte = oggi + dt.timedelta(days=31 * int(generale.get("mesi_avanti", 18)))
    richieste = None if richieste is None else list(richieste)

    # 1. Google Calendar (le richieste in attesa passano nel calendario delle richieste)
    eventi = google.elenca(calendario, oggi - UN_GIORNO, orizzonte)
    if cal_richieste:
        eventi = sposta_in_richieste(alloggio, eventi, google, cal_richieste, richieste, oggi, tz, dry_run, esito)
    prenotazioni = [p for ev in eventi if (p := da_evento_google(ev, tz))]
    native = [p for p in prenotazioni if p.origine != ORIGINE_AIRBNB]   # Google, cruscotto, sito
    importate = {p.uid: p for p in prenotazioni if p.origine == ORIGINE_AIRBNB}
    log.info("%s: %d prenotazioni in Google (%d da Airbnb), %d richieste in attesa",
             nome, len(prenotazioni), len(importate), len(richieste or []))

    # 2. Airbnb -> Google
    importa_da_airbnb(alloggio, native, importate, google, oggi, tz, dry_run, scarica, esito, rifiutate_airbnb)
    tutte = [p for p in native + list(importate.values()) if p.blocca()]

    # 3. Feed iCal per Airbnb (senza le prenotazioni che arrivano già da lì)
    file_feed = (alloggio.get("feed_file") or "").strip()
    if file_feed:
        per_feed = [p for p in tutte if p.origine != ORIGINE_AIRBNB and p.fine >= oggi]
        contenuto = genera_ics(per_feed, f"Port Grimaud – {nome}")
        percorso = Path(generale.get("cartella_feed", "docs")) / file_feed
        if dry_run:
            log.info("%s: feed %s con %d periodi (non scritto, dry-run)", nome, percorso, len(per_feed))
        elif scrivi_feed_se_cambiato(percorso, contenuto):
            log.info("%s: feed aggiornato (%s, %d periodi)", nome, percorso, len(per_feed))

    esito.notti = {n for p in tutte for n in p.notti() if n >= oggi}
    return esito


# --------------------------------------------------------------------------- #
# Configurazione, stato, notifiche
# --------------------------------------------------------------------------- #
def carica_config(percorso: Path) -> dict:
    testo = os.environ.get("SYNC_CONFIG")
    config = tomllib.loads(testo) if testo else tomllib.loads(percorso.read_text(encoding="utf-8"))
    alloggi = config.get("alloggi") or []
    if not alloggi:
        raise SystemExit("Configurazione: nessun [[alloggi]] definito.")
    nomi = [a.get("nome") for a in alloggi]
    if None in nomi or len(set(nomi)) != len(nomi):
        raise SystemExit("Configurazione: ogni alloggio deve avere un 'nome' univoco.")
    for a in alloggi:
        if not a.get("google_calendar_id"):
            raise SystemExit(f"Configurazione: manca 'google_calendar_id' per {a['nome']}.")
    return config


def carica_stato(percorso: Path) -> dict:
    if percorso.exists():
        return json.loads(percorso.read_text(encoding="utf-8"))
    return {}


def salva_stato(percorso: Path, stato: dict) -> None:
    percorso.parent.mkdir(parents=True, exist_ok=True)
    percorso.write_text(json.dumps(stato, indent=2, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def invia_telegram(config: dict, testo: str) -> None:
    tg = config.get("telegram", {})
    token = os.environ.get("TELEGRAM_BOT_TOKEN") or tg.get("bot_token")
    chat = os.environ.get("TELEGRAM_CHAT_ID") or tg.get("chat_id")
    if not token or not chat:
        return
    try:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                      data={"chat_id": chat, "text": testo[:4000]}, timeout=20).raise_for_status()
    except requests.RequestException as errore:
        log.error("Invio Telegram non riuscito: %s", errore)


def calendario_richieste(config: dict) -> str:
    """Calendario delle richieste da confermare ("" se non configurato: `[generale] calendario_richieste`)."""
    return (config.get("generale", {}) or {}).get("calendario_richieste", "") or ""


def richieste_per_alloggio(google, config: dict, oggi: dt.date) -> dict[str, list[dict]] | None:
    """Richieste in attesa del calendario delle richieste, divise per alloggio (`sync_alloggio`).
    None = calendario non leggibile."""
    cal = calendario_richieste(config)
    if not cal:
        return {}
    mesi = int(config.get("generale", {}).get("mesi_avanti", 18))
    try:
        eventi = google.elenca(cal, oggi - UN_GIORNO, oggi + dt.timedelta(days=31 * mesi))
    except Exception:  # noqa: BLE001
        log.exception("Calendario delle richieste non leggibile")
        return None
    gruppi: dict[str, list[dict]] = {}
    for ev in eventi:
        alloggio = ev.get("extendedProperties", {}).get("private", {}).get("sync_alloggio")
        if alloggio and stato_evento(ev) == STATO_IN_ATTESA:
            gruppi.setdefault(alloggio, []).append(ev)
    return gruppi


def uid_rifiutate_airbnb(google, generale: dict) -> set[str] | None:
    """UID delle prenotazioni Airbnb annullate da Ed dal cruscotto (nel calendario d'archivio).
    Insieme vuoto se l'archivio non è configurato; None se non si riesce a leggerlo."""
    archivio = (generale.get("calendario_archivio") or "").strip()
    if not archivio:
        return set()
    try:
        return {uid for ev in google.cerca(archivio, "sync_source", ORIGINE_AIRBNB)
                if (uid := ev.get("extendedProperties", {}).get("private", {}).get("sync_uid"))}
    except Exception:  # noqa: BLE001
        log.exception("Archivio non leggibile")
        return None


ORE_TOLLERANZA_PORTALE = 6


def controlla_portale(stato: dict, intoppi: list[str], adesso: dt.datetime) -> list[str]:
    """Un portale ogni tanto rifiuta lo scaricamento (403) ad alcuni server di GitHub: al giro dopo di
    solito funziona. Un intoppo così non è un errore (niente email di GitHub a ogni giro); lo diventa solo se
    il calendario non si legge da più di ORE_TOLLERANZA_PORTALE ore, e allora al massimo una volta al giorno."""
    registro = stato.setdefault("_airbnb", {})
    if not intoppi:
        registro["ultima_lettura"] = adesso.isoformat(timespec="seconds")
        registro.pop("avvisato", None)
        return []
    for riga in intoppi:
        log.warning("Airbnb non scaricato (%s): si riprova al prossimo giro.", riga)
    ultima = registro.setdefault("ultima_lettura", adesso.isoformat(timespec="seconds"))  # si conta da ora
    ore = (adesso - dt.datetime.fromisoformat(ultima)).total_seconds() / 3600
    oggi = adesso.date().isoformat()
    if ore < ORE_TOLLERANZA_PORTALE or registro.get("avvisato") == oggi:
        return []
    registro["avvisato"] = oggi
    return [f"⚠️ Airbnb non si lascia leggere da {int(ore)} ore ({'; '.join(intoppi)}): le nuove "
            "prenotazioni non arrivano in Google. Se continua, controlla il link di esportazione."]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sincronizza i calendari delle prenotazioni.")
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="mostra le modifiche senza applicarle")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    config = carica_config(args.config)
    generale = config.get("generale", {})
    percorso_stato = Path(generale.get("file_stato", "stato/stato.json"))
    stato = carica_stato(percorso_stato)
    tz = ZoneInfo(generale.get("fuso_orario", "Europe/Rome"))
    adesso = dt.datetime.now(tz)
    oggi = adesso.date()
    google = CalendarioGoogle(generale.get("credenziali_google"))

    messaggi: list[str] = []
    errori: list[str] = []
    intoppi: list[str] = []

    rifiutate_airbnb = uid_rifiutate_airbnb(google, generale)
    cal_richieste = calendario_richieste(config)
    richieste = richieste_per_alloggio(google, config, oggi)
    for alloggio in config["alloggi"]:
        try:
            esito = sincronizza_alloggio(alloggio, google, stato, generale, oggi, args.dry_run,
                                         rifiutate_airbnb=rifiutate_airbnb, cal_richieste=cal_richieste,
                                         richieste=None if richieste is None else richieste.get(alloggio["nome"], []))
        except Exception as errore:  # noqa: BLE001
            log.exception("Errore su %s", alloggio["nome"])
            errori.append(f"⚠️ {alloggio['nome']}: errore imprevisto ({errore})")
            continue
        messaggi += esito.messaggi
        errori += esito.errori
        intoppi += esito.intoppi
    errori += controlla_portale(stato, intoppi, adesso)

    # Notifiche sul telefono (app web): novità arrivate dai portali.
    try:
        import notifiche
        messaggi += notifiche.controlla_e_invia(google, config, stato, oggi, tz, args.dry_run)
    except Exception as errore:  # noqa: BLE001  (le notifiche non devono mai fermare la sincronizzazione)
        log.warning("Notifiche non controllate: %s", type(errore).__name__)

    for riga in messaggi:
        log.info(riga)
    for riga in errori:
        log.error(riga)

    if not args.dry_run:
        salva_stato(percorso_stato, stato)
        if messaggi or errori:
            invia_telegram(config, "Calendari Port Grimaud\n\n" + "\n".join(messaggi + errori))
    return 1 if errori else 0


if __name__ == "__main__":
    sys.exit(main())
