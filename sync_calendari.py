#!/usr/bin/env python3
"""
Sincronizzazione calendari prenotazioni – Alpes d'OC
=====================================================

Calendario principale: Google Calendar. Le prenotazioni si inseriscono SOLO lì.

A ogni esecuzione, per ciascun alloggio configurato:
  1. legge le prenotazioni dal calendario Google dell'alloggio; le richieste ancora da confermare
     (es. quelle che il sito scrive lì) passano nel calendario delle richieste: regola di Ed del
     7/12/2026, le date si bloccano solo quando conferma (dopo l'accredito della caparra);
  2. scarica il calendario iCal esportato da agriturismo.it e copia in Google
     le prenotazioni arrivate dal portale (crea / sposta / cancella);
  3. scrive un feed iCal "Non disponibile" che agriturismo.it importa
     (pubblicato via GitHub Pages);
  4. confronta le notti occupate con l'esecuzione precedente e segnala cosa
     chiudere o riaprire su YesAlps, che non accetta feed iCal;
  5. invia un riepilogo su Telegram (opzionale).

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
ORIGINE_AGRI = "agriturismo.it"
ORIGINE_YESALPS = "yesalps"
STATO_IN_ATTESA = "in_attesa"      # da confermare: NON blocca le date (regola di Ed, 7/12/2026)
STATO_CONFERMATA = "confermata"    # l'unico stato che chiude le date sul sito e sui portali
STATO_RIFIUTATA = "rifiutata"      # rifiutata o annullata dal cruscotto: non blocca più nulla
UID_SUFFIX = "@alpesdoc-sync"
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
    # agriturismo.it non scaricato per un intoppo che di solito passa da solo (403, portale giù):
    # diventa un errore solo se dura a lungo (controlla_agriturismo)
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
    return Prenotazione(inizio, fine, uid, titolo, origine)


def genera_ics(prenotazioni: Iterable[Prenotazione], nome_calendario: str, adesso: dt.datetime | None = None) -> str:
    stamp = (adesso or dt.datetime.now(dt.timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    righe = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Alpes d'OC//Sincronizzazione calendari//IT",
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
    """Scarica un calendario iCal. agriturismo.it ogni tanto rifiuta per qualche secondo (403) o non risponde:
    si riprova due volte prima di segnalare l'errore (così una sincronizzazione non fallisce per un intoppo)."""
    for attesa in (*ATTESE_NUOVO_TENTATIVO, None):
        try:
            risposta = requests.get(url, timeout=30, headers={"User-Agent": "AlpesdOC-calendar-sync/1.0"})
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
        """Eventi con una certa proprietà privata (es. sync_res = codice YesAlps)."""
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


def corpo_evento_importato(p: Prenotazione, alloggio: str = "") -> dict:
    """Prenotazione arrivata da agriturismo.it, da confermare. Con `alloggio` va nel calendario delle
    richieste (così non chiude le date altrove finché Ed non la conferma)."""
    titolo = f"agriturismo.it – {p.titolo}" if p.titolo else "agriturismo.it – Prenotazione"
    privato = {"sync_source": ORIGINE_AGRI, "sync_uid": p.uid, "sync_stato": STATO_IN_ATTESA}
    if alloggio:
        privato["sync_alloggio"] = alloggio
    return {
        "summary": PREFISSO_IN_ATTESA + titolo,
        "description": ("Importata automaticamente da agriturismo.it. Confermala o rifiutala dal cruscotto. "
                        "Date spostate o annullate sul portale si aggiornano da sole."),
        "start": {"date": p.inizio.isoformat()},
        "end": {"date": p.fine.isoformat()},
        "status": "tentative",
        "transparency": "transparent" if alloggio else "opaque",
        "colorId": "6",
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


def importa_da_agriturismo(
    alloggio: dict, native: list[Prenotazione], importate: dict[str, Prenotazione],
    google, oggi: dt.date, tz: ZoneInfo, dry_run: bool, scarica: Callable[[str], str], esito: Esito,
    rifiutate: set[str] | None = frozenset(), cal_richieste: str = "",
) -> None:
    """`rifiutate`: UID delle prenotazioni del portale che Ed ha rifiutato o annullato (spostate
    nell'archivio): non vanno reimportate. None = archivio non leggibile → import saltato per sicurezza.
    `importate`: quelle già in Google, sia nell'alloggio (confermate) sia tra le richieste (in attesa).
    Le nuove vanno nel calendario delle richieste `cal_richieste`, se c'è: finché Ed non le conferma
    non chiudono le date sul sito e su YesAlps."""
    nome, calendario = alloggio["nome"], alloggio["google_calendar_id"]
    url = (alloggio.get("agriturismo_it_export_url") or "").strip()
    if not url:
        return
    if rifiutate is None:
        esito.errori.append(f"⚠️ {nome}: archivio non leggibile, import da agriturismo.it saltato "
                            "(altrimenti tornerebbero le prenotazioni rifiutate).")
        return
    try:
        testo = scarica(url)
    except Exception as errore:  # noqa: BLE001
        if errore_passeggero(errore):       # si riprova al giro dopo; errore solo se dura (controlla_agriturismo)
            esito.intoppi.append(f"{nome}: {descrivi_errore_rete(errore)}")
        else:
            esito.errori.append(f"⚠️ {nome}: calendario agriturismo.it non scaricato "
                                f"({descrivi_errore_rete(errore)}). Import saltato.")
        return

    tutte = leggi_ics(testo, ORIGINE_AGRI, tz)
    periodi_nativi = {(p.inizio, p.fine) for p in native if p.blocca()}   # solo queste vanno nel nostro feed
    dal_portale = [
        p for p in tutte
        if p.fine > oggi
        and not p.uid.endswith(UID_SUFFIX)          # nostri blocchi riesportati
        and p.titolo != TITOLO_FEED
        and (p.inizio, p.fine) not in periodi_nativi  # eco di una prenotazione già in Google
        and p.uid not in rifiutate                     # rifiutata/annullata da Ed, ora in archivio
    ]

    visti: set[str] = set()
    for p in dal_portale:
        visti.add(p.uid)
        esistente = importate.get(p.uid)
        if esistente is None:
            esito.messaggi.append(f"🕓 {nome}: nuova prenotazione da agriturismo.it {periodo(p.inizio, p.fine)} "
                                  "– da confermare nel cruscotto")
            dove = cal_richieste or calendario
            corpo = corpo_evento_importato(p, nome if cal_richieste else "")
            google_id = None if dry_run else google.crea(dove, corpo)["id"]
            importate[p.uid] = dataclasses.replace(p, google_id=google_id, stato=STATO_IN_ATTESA,
                                                   calendario=cal_richieste or None)
        elif (esistente.inizio, esistente.fine) != (p.inizio, p.fine):
            esito.messaggi.append(f"✏️ {nome}: prenotazione agriturismo.it spostata "
                                  f"{periodo(esistente.inizio, esistente.fine)} ⇒ {periodo(p.inizio, p.fine)}")
            if not dry_run:
                google.aggiorna(esistente.calendario or calendario, esistente.google_id,
                                {"start": {"date": p.inizio.isoformat()}, "end": {"date": p.fine.isoformat()}})
            importate[p.uid] = dataclasses.replace(esistente, inizio=p.inizio, fine=p.fine)

    sparite = [p for uid, p in importate.items() if uid not in visti and p.fine > oggi]
    if sparite and not tutte and len(sparite) > 1:
        esito.errori.append(f"⚠️ {nome}: agriturismo.it ha restituito un calendario vuoto; "
                            f"non cancello {len(sparite)} prenotazioni per sicurezza. Controlla il portale.")
        return
    for p in sparite:
        esito.messaggi.append(f"❌ {nome}: prenotazione agriturismo.it annullata {periodo(p.inizio, p.fine)}")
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
    promemoria_yesalps: bool = True, rifiutate_agri: set[str] | None = frozenset(),
    cal_richieste: str = "", richieste: list[dict] | None = (),
) -> Esito:
    """`cal_richieste`: calendario delle richieste da confermare ("" = non usato: le richieste in attesa
    restano nell'alloggio, comunque senza chiudere le date sui portali). `richieste`: i suoi eventi in
    attesa per questo alloggio; None = calendario non leggibile → niente spostamenti né import da
    agriturismo.it (non si saprebbe quali prenotazioni del portale sono già registrate)."""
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
    in_attesa = [dataclasses.replace(p, calendario=cal_richieste) for ev in (richieste or [])
                 if (p := da_evento_google(ev, tz))] if cal_richieste else []
    native = [p for p in prenotazioni if p.origine != ORIGINE_AGRI]   # Google, sito, cruscotto, YesAlps
    importate = {p.uid: p for p in prenotazioni + in_attesa if p.origine == ORIGINE_AGRI}
    log.info("%s: %d prenotazioni in Google (%d importate da agriturismo.it), %d richieste in attesa",
             nome, len(prenotazioni), len(importate), len(in_attesa))

    # 2. agriturismo.it -> Google
    if cal_richieste and richieste is None:
        if (alloggio.get("agriturismo_it_export_url") or "").strip():
            esito.errori.append(f"⚠️ {nome}: calendario delle richieste non leggibile, import da agriturismo.it "
                                "saltato (altrimenti si duplicherebbero le prenotazioni in attesa).")
    else:
        importa_da_agriturismo(alloggio, native, importate, google, oggi, tz, dry_run, scarica, esito,
                               rifiutate_agri, cal_richieste)
    tutte = [p for p in native + list(importate.values()) if p.blocca()]

    # 3. Feed iCal per agriturismo.it (senza le prenotazioni che arrivano già da lì)
    file_feed = (alloggio.get("feed_file") or "").strip()
    if file_feed:
        per_feed = [p for p in tutte if p.origine != ORIGINE_AGRI and p.fine >= oggi]
        contenuto = genera_ics(per_feed, f"Alpes d'OC – {nome}")
        percorso = Path(generale.get("cartella_feed", "docs")) / file_feed
        if dry_run:
            log.info("%s: feed %s con %d periodi (non scritto, dry-run)", nome, percorso, len(per_feed))
        elif scrivi_feed_se_cambiato(percorso, contenuto):
            log.info("%s: feed aggiornato (%s, %d periodi)", nome, percorso, len(per_feed))

    notti = {n for p in tutte for n in p.notti() if n >= oggi}
    esito.notti = notti

    # 4. YesAlps senza collegamento automatico: cosa chiudere / riaprire rispetto all'ultima volta
    if alloggio.get("yesalps", False) and promemoria_yesalps:
        precedenti = stato.get(nome, {}).get("notti_yesalps")
        if precedenti is None:
            if notti:
                elenco = ", ".join(periodo(a, b) for a, b in _intervalli(notti))
                esito.messaggi.append(f"🗓 YesAlps – {nome} (primo avvio): verifica che siano chiusi: {elenco}")
        else:
            prec = {d for d in map(dt.date.fromisoformat, precedenti) if d >= oggi}
            for a, b in _intervalli(notti - prec):
                esito.messaggi.append(f"🔒 YesAlps – {nome}: CHIUDI {periodo(a, b)}")
            for a, b in _intervalli(prec - notti):
                esito.messaggi.append(f"🔓 YesAlps – {nome}: RIAPRI {periodo(a, b)}")
        stato.setdefault(nome, {})["notti_yesalps"] = sorted(d.isoformat() for d in notti)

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


# --------------------------------------------------------------------------- #
# YesAlps via AlpineBits (richiede le credenziali fornite da YesAlps)
# --------------------------------------------------------------------------- #
def config_yesalps(config: dict) -> dict:
    yes = dict(config.get("yesalps", {}))
    for chiave, variabile in (("utente", "YESALPS_USER"), ("password", "YESALPS_PASSWORD")):
        yes[chiave] = os.environ.get(variabile) or yes.get(chiave, "")
    return yes


GIORNI_HANDSHAKE = 7      # YesAlps: l'handshake si rinnova periodicamente, non a ogni chiamata


def handshake_salvato(stato: dict | None, versione: str, adesso: dt.datetime | None = None) -> set[str] | None:
    """Capacità negoziate con YesAlps in un giro precedente, se ancora buone (stessa versione, meno di
    GIORNI_HANDSHAKE giorni). None = serve un nuovo handshake."""
    salvato = (stato or {}).get("_yesalps_handshake") or {}
    if salvato.get("versione") != versione or not salvato.get("data"):
        return None
    adesso = adesso or dt.datetime.now(dt.timezone.utc)
    if adesso - dt.datetime.fromisoformat(salvato["data"]) >= dt.timedelta(days=GIORNI_HANDSHAKE):
        return None
    return set(salvato.get("capacita", []))


def ricorda_handshake(client, stato: dict, problemi: bool = False, adesso: dt.datetime | None = None) -> None:
    """Salva le capacità dopo un handshake; le dimentica se il server ha chiesto di rifarlo o se YesAlps ha
    dato problemi (al giro dopo si rinegozia, come raccomandato dopo cambi di configurazione)."""
    if client is None:
        return
    if problemi or client.chiede_handshake:
        stato.pop("_yesalps_handshake", None)
    elif client.handshake_fatto and client._capacita is not None:
        adesso = adesso or dt.datetime.now(dt.timezone.utc)
        stato["_yesalps_handshake"] = {"versione": client.versione, "data": adesso.isoformat(timespec="seconds"),
                                       "capacita": sorted(client._capacita)}


def client_yesalps(yes: dict, stato: dict | None = None):
    from yesalps_alpinebits import ClientAlpineBits
    versione = yes.get("versione", "2022-10")
    return ClientAlpineBits(yes.get("url", ""), yes["utente"], yes["password"],
                            versione=versione, client_id=yes.get("client_id", "alpesdoc-sync"),
                            capacita=handshake_salvato(stato, versione))


def aggiorna_yesalps(
    config: dict, notti_per_alloggio: dict[str, set[dt.date]], stato: dict, oggi: dt.date,
    dry_run: bool, client=None, adesso: dt.datetime | None = None,
) -> Esito:
    from yesalps_alpinebits import UnitaYesAlps, calcola_periodi

    esito = Esito()
    yes = config_yesalps(config)
    unita = []
    for alloggio in config["alloggi"]:
        if not alloggio.get("yesalps", False):
            continue
        if not alloggio.get("yesalps_codice_categoria"):
            esito.errori.append(f"⚠️ YesAlps: manca 'yesalps_codice_categoria' per {alloggio['nome']}.")
            return esito
        if len(alloggio["yesalps_codice_categoria"]) > 8:   # limite dello schema AlpineBits (InvTypeCode)
            esito.errori.append(f"⚠️ YesAlps: il codice '{alloggio['yesalps_codice_categoria']}' di {alloggio['nome']} "
                                "supera gli 8 caratteri ammessi da AlpineBits. Invio saltato.")
            return esito
        unita.append(UnitaYesAlps(alloggio["yesalps_codice_categoria"], alloggio.get("yesalps_codice_camera"),
                                  frozenset(notti_per_alloggio[alloggio["nome"]])))
    if not unita:
        return esito

    mesi = int(config.get("generale", {}).get("mesi_avanti", 18))
    periodi = calcola_periodi(unita, oggi, oggi + dt.timedelta(days=31 * mesi))
    impronta = json.dumps([[p.categoria, p.camera, p.inizio.isoformat(), p.ultima_notte.isoformat(), p.libere]
                           for p in periodi if p.ultima_notte >= oggi])
    # stessa disponibilità: reinvio solo una volta al giorno (l'orizzonte avanza)
    adesso = adesso or dt.datetime.now(dt.timezone.utc)
    precedente = stato.get("_yesalps", {})
    ultimo = precedente.get("ultimo_invio")
    recente = ultimo and adesso - dt.datetime.fromisoformat(ultimo) < dt.timedelta(hours=23)
    impronta_breve = hashlib.sha1(impronta.encode()).hexdigest()
    if precedente.get("impronta") == impronta_breve and recente:
        log.info("YesAlps: disponibilità invariata, nessun invio.")
        return esito
    if dry_run:
        log.info("YesAlps: invierei %d periodi (dry-run).", len(periodi))
        return esito

    try:
        modalita = (client or client_yesalps(yes)).invia_disponibilita(yes.get("hotel_code", ""), periodi)
    except Exception as errore:  # noqa: BLE001
        esito.errori.append(f"⚠️ YesAlps: aggiornamento non riuscito ({errore}).")
        return esito
    if precedente.get("impronta") != impronta_breve:
        esito.messaggi.append("✅ YesAlps: disponibilità aggiornate automaticamente.")
    stato["_yesalps"] = {"impronta": impronta_breve, "ultimo_invio": adesso.isoformat(), "modalita": modalita}
    return esito


GIORNI_RILETTURA_YESALPS = 30      # YesAlps considera al massimo l'ultimo mese
MARGINE_LETTURA_YESALPS = dt.timedelta(hours=1)   # sovrapposizione tra una lettura e l'altra (orologi, fusi)


def importa_richieste_yesalps(config: dict, google, client, dry_run: bool, stato: dict | None = None,
                              adesso: dt.datetime | None = None) -> tuple[list[str], list[str]]:
    """Legge da YesAlps le richieste arrivate dall'ultima lettura riuscita e registra quelle non ancora gestite.

    YesAlps segna le richieste come consegnate già alla lettura: per questo non si legge "solo le non
    consegnate" ma dal momento dell'ultima lettura andata a buon fine (meno un margine), come suggerito da
    YesAlps il 4/12/2026. Se un giro si interrompe o qualcosa non si registra, la data non avanza e al giro
    dopo le richieste vengono riprese. Mai più indietro di GIORNI_RILETTURA_YESALPS giorni.
    In `stato["_yesalps_richieste"]`: `da` = attivazione (le richieste precedenti non vengono importate),
    `ultima_lettura` = inizio dell'ultima lettura riuscita e `gestite` = uid|stato già registrati (così un
    cambio di stato, es. annullata, viene visto).
    """
    from prenotazioni import importa_da_yesalps

    stato = stato if stato is not None else {}
    adesso = adesso or dt.datetime.now(dt.timezone.utc)
    memoria = stato.setdefault("_yesalps_richieste", {})
    attivazione = dt.datetime.fromisoformat(memoria.setdefault("da", adesso.strftime("%Y-%m-%dT%H:%M:%S")))
    da = max(attivazione.replace(tzinfo=None),
             (adesso - dt.timedelta(days=GIORNI_RILETTURA_YESALPS)).replace(tzinfo=None))
    if memoria.get("ultima_lettura"):
        da = max(da, dt.datetime.fromisoformat(memoria["ultima_lettura"]) - MARGINE_LETTURA_YESALPS)
    gestite: dict[str, str] = memoria.setdefault("gestite", {})

    tz = ZoneInfo(config.get("generale", {}).get("fuso_orario", "Europe/Rome"))
    lette = client.leggi_richieste(config_yesalps(config).get("hotel_code", ""), da=da)
    chiave = lambda r: f"{r.uid}|{r.stato}"  # noqa: E731
    nuove = [r for r in lette if chiave(r) not in gestite]
    log.info("YesAlps: %d richieste dal %s, %d da gestire", len(lette), f"{da:%d/%m/%Y}", len(nuove))
    messaggi, errori, registrate = importa_da_yesalps(google, config, nuove, tz, dry_run)
    if registrate and not dry_run:
        client.conferma_ricezione(registrate)
        oggi = adesso.date().isoformat()
        gestite.update({chiave(r): oggi for r in registrate})
        limite = (adesso - dt.timedelta(days=2 * GIORNI_RILETTURA_YESALPS)).date().isoformat()
        memoria["gestite"] = {k: v for k, v in gestite.items() if v >= limite}
    if not dry_run and not errori:
        memoria["ultima_lettura"] = adesso.replace(tzinfo=None).strftime("%Y-%m-%dT%H:%M:%S")
    return messaggi, errori


def richieste_per_alloggio(google, config: dict, oggi: dt.date) -> dict[str, list[dict]] | None:
    """Richieste in attesa del calendario delle richieste, divise per alloggio (`sync_alloggio`).
    Quelle senza alloggio (YesAlps "da assegnare") non entrano. None = calendario non leggibile."""
    cal = (config.get("yesalps", {}) or {}).get("calendario_richieste", "") or ""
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


def uid_rifiutate_agriturismo(google, generale: dict) -> set[str] | None:
    """UID delle prenotazioni agriturismo.it rifiutate o annullate da Ed (nel calendario d'archivio).
    Insieme vuoto se l'archivio non è configurato; None se non si riesce a leggerlo."""
    archivio = (generale.get("calendario_archivio") or "").strip()
    if not archivio:
        return set()
    try:
        return {uid for ev in google.cerca(archivio, "sync_source", ORIGINE_AGRI)
                if (uid := ev.get("extendedProperties", {}).get("private", {}).get("sync_uid"))}
    except Exception:  # noqa: BLE001
        log.exception("Archivio non leggibile")
        return None


ORE_TOLLERANZA_AGRITURISMO = 6


def controlla_agriturismo(stato: dict, intoppi: list[str], adesso: dt.datetime) -> list[str]:
    """agriturismo.it ogni tanto rifiuta lo scaricamento (403) ad alcuni server di GitHub: al giro dopo di
    solito funziona. Un intoppo così non è un errore (niente email di GitHub a ogni giro); lo diventa solo se
    il portale non si legge da più di ORE_TOLLERANZA_AGRITURISMO ore, e allora al massimo una volta al giorno."""
    registro = stato.setdefault("_agriturismo", {})
    if not intoppi:
        registro["ultima_lettura"] = adesso.isoformat(timespec="seconds")
        registro.pop("avvisato", None)
        return []
    for riga in intoppi:
        log.warning("agriturismo.it non scaricato (%s): si riprova al prossimo giro.", riga)
    ultima = registro.setdefault("ultima_lettura", adesso.isoformat(timespec="seconds"))  # si conta da ora
    ore = (adesso - dt.datetime.fromisoformat(ultima)).total_seconds() / 3600
    oggi = adesso.date().isoformat()
    if ore < ORE_TOLLERANZA_AGRITURISMO or registro.get("avvisato") == oggi:
        return []
    registro["avvisato"] = oggi
    return [f"⚠️ agriturismo.it non si lascia leggere da {int(ore)} ore ({'; '.join(intoppi)}): le nuove "
            "prenotazioni del portale non arrivano in Google. Se continua, controlla i link di esportazione."]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sincronizza i calendari delle prenotazioni.")
    parser.add_argument("--config", default="config.toml", type=Path)
    parser.add_argument("--dry-run", action="store_true", help="mostra le modifiche senza applicarle")
    parser.add_argument("--test-yesalps", action="store_true",
                        help="verifica solo la connessione AlpineBits con YesAlps (handshake)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s")

    config = carica_config(args.config)
    generale = config.get("generale", {})
    yesalps_auto = bool(config.get("yesalps", {}).get("attivo", False))

    if args.test_yesalps:
        capacita = client_yesalps(config_yesalps(config)).handshake()
        print("Connessione riuscita. Il server YesAlps dichiara:")
        for voce in sorted(capacita) or ["(nessuna capacità dichiarata)"]:
            print("  -", voce)
        return 0

    percorso_stato = Path(generale.get("file_stato", "stato/stato.json"))
    stato = carica_stato(percorso_stato)
    tz = ZoneInfo(generale.get("fuso_orario", "Europe/Rome"))
    adesso = dt.datetime.now(tz)
    oggi = adesso.date()
    google = CalendarioGoogle(generale.get("credenziali_google"))

    messaggi: list[str] = []
    errori: list[str] = []
    intoppi: list[str] = []
    client = None

    # YesAlps -> Google: nuove richieste e prenotazioni, registrate come "da confermare".
    # Indipendente da `attivo` (invio delle disponibilità): leggere non cambia niente su YesAlps.
    if config.get("yesalps", {}).get("importa_prenotazioni", False):
        try:
            client = client_yesalps(config_yesalps(config), stato)
            m, e = importa_richieste_yesalps(config, google, client, args.dry_run, stato)
            messaggi += m
            errori += e
        except Exception as errore:  # noqa: BLE001
            log.exception("YesAlps: lettura prenotazioni")
            errori.append(f"⚠️ YesAlps: prenotazioni non lette ({errore}).")

    rifiutate_agri = uid_rifiutate_agriturismo(google, generale)
    cal_richieste = (config.get("yesalps", {}) or {}).get("calendario_richieste", "") or ""
    richieste = richieste_per_alloggio(google, config, oggi)
    notti_per_alloggio: dict[str, set[dt.date]] = {}
    for alloggio in config["alloggi"]:
        try:
            esito = sincronizza_alloggio(alloggio, google, stato, generale, oggi, args.dry_run,
                                         promemoria_yesalps=not yesalps_auto, rifiutate_agri=rifiutate_agri,
                                         cal_richieste=cal_richieste,
                                         richieste=None if richieste is None else richieste.get(alloggio["nome"], []))
        except Exception as errore:  # noqa: BLE001
            log.exception("Errore su %s", alloggio["nome"])
            errori.append(f"⚠️ {alloggio['nome']}: errore imprevisto ({errore})")
            continue
        messaggi += esito.messaggi
        errori += esito.errori
        intoppi += esito.intoppi
        notti_per_alloggio[alloggio["nome"]] = esito.notti
    errori += controlla_agriturismo(stato, intoppi, adesso)

    if yesalps_auto:
        if client is None:
            try:
                client = client_yesalps(config_yesalps(config), stato)
            except Exception:  # noqa: BLE001  (l'errore lo segnala aggiorna_yesalps)
                client = None
        if len(notti_per_alloggio) < len(config["alloggi"]):
            # Un invio completo con un alloggio mancante lo farebbe risultare libero: meglio non inviare.
            errori.append("⚠️ YesAlps: invio saltato perché almeno un calendario non è stato letto.")
        else:
            esito = aggiorna_yesalps(config, notti_per_alloggio, stato, oggi, args.dry_run, client=client)
            messaggi += esito.messaggi
            errori += esito.errori

    # Notifiche sul telefono (app web): novità arrivate dal sito o dai portali.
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
        ricorda_handshake(client, stato, problemi=any("YesAlps" in riga for riga in errori))
        salva_stato(percorso_stato, stato)
        if messaggi or errori:
            invia_telegram(config, "Calendari Alpes d'OC\n\n" + "\n".join(messaggi + errori))
    return 1 if errori else 0


if __name__ == "__main__":
    sys.exit(main())
