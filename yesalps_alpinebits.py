"""
Client AlpineBits® HotelData per YesAlps – azione FreeRooms (disponibilità camere).

YesAlps è un server AlpineBits: riceve le disponibilità dai gestionali/channel manager
compatibili (Abbonamento Premium). Questo modulo fa la parte del "gestionale":
  1. Handshaking (OTA_Ping:Handshaking) per sapere cosa accetta il server;
  2. invio del set completo di disponibilità (CompleteSet) per i mesi configurati.

Inoltre legge da YesAlps le richieste e le prenotazioni degli ospiti (GuestRequests:
OTA_Read:GuestRequests) e ne conferma la ricezione (OTA_NotifReport:GuestRequests), così
arrivano nel calendario Google come "da confermare".

Versioni supportate:
  - 2022-10 e successive: OTA_HotelInvCountNotif:FreeRooms (OTA_HotelInvCountNotifRQ)
  - 2018-10:              OTA_HotelAvailNotif:FreeRooms   (OTA_HotelAvailNotifRQ)

Le credenziali (URL, utente, password, HotelCode, codici camere) le fornisce YesAlps.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape

import requests

log = logging.getLogger("sync.yesalps")

NS = "http://www.opentravel.org/OTA/2003/05"
UN_GIORNO = dt.timedelta(days=1)


class ErroreAlpineBits(Exception):
    pass


@dataclass(frozen=True)
class UnitaYesAlps:
    """Un alloggio come lo conosce YesAlps."""
    codice_categoria: str            # InvTypeCode (es. "DOPPIA")
    codice_camera: str | None        # InvCode, solo se YesAlps gestisce le singole camere
    notti_occupate: frozenset[dt.date]


@dataclass(frozen=True)
class Periodo:
    categoria: str
    camera: str | None
    inizio: dt.date
    ultima_notte: dt.date            # AlpineBits: End = ultima notte (inclusa)
    libere: int


def calcola_periodi(unita: list[UnitaYesAlps], da: dt.date, a: dt.date) -> list[Periodo]:
    """Disponibilità per ogni notte in [da, a), compressa in periodi di valore costante."""
    per_camere = any(u.codice_camera for u in unita)
    if per_camere and not all(u.codice_camera for u in unita):
        raise ErroreAlpineBits("Configurazione YesAlps: indica 'yesalps_codice_camera' per tutti gli alloggi "
                               "oppure per nessuno (AlpineBits non permette di mescolare camere e categorie).")
    gruppi: dict[tuple[str, str | None], list[UnitaYesAlps]] = {}
    for u in unita:
        gruppi.setdefault((u.codice_categoria, u.codice_camera if per_camere else None), []).append(u)

    periodi: list[Periodo] = []
    for (categoria, camera), membri in sorted(gruppi.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        corrente: Periodo | None = None
        giorno = da
        while giorno < a:
            libere = sum(1 for m in membri if giorno not in m.notti_occupate)
            if corrente and corrente.libere == libere and corrente.ultima_notte + UN_GIORNO == giorno:
                corrente = Periodo(categoria, camera, corrente.inizio, giorno, libere)
            else:
                if corrente:
                    periodi.append(corrente)
                corrente = Periodo(categoria, camera, giorno, giorno, libere)
            giorno += UN_GIORNO
        if corrente:
            periodi.append(corrente)
    return periodi


@dataclass(frozen=True)
class RichiestaOspite:
    """Una prenotazione o richiesta letta da YesAlps (un alloggio, un periodo)."""
    id_yesalps: str                  # UniqueID della prenotazione su YesAlps
    tipo_id: str                     # UniqueID/@Type, da rimandare nella conferma di ricezione
    indice: int                      # posizione della camera nella prenotazione (0, 1, ...)
    stato: str                       # "Requested" (richiesta), "Reserved" (prenotazione), "Cancelled"
    categoria: str
    camera: str | None
    inizio: dt.date                  # arrivo
    fine: dt.date                    # partenza
    nome: str = ""
    email: str = ""
    telefono: str = ""
    ospiti: int = 0
    note: str = ""
    ricevuta: str = ""               # CreateDateTime: quando l'ospite ha inviato la richiesta

    @property
    def annullata(self) -> bool:
        return self.stato.lower() == "cancelled" or self.tipo_id == "15"

    @property
    def uid(self) -> str:
        return self.id_yesalps if self.indice == 0 else f"{self.id_yesalps}#{self.indice + 1}"


def _testo(nodo: ET.Element | None) -> str:
    return (nodo.text or "").strip() if nodo is not None else ""


def leggi_guest_requests(radice: ET.Element) -> list[RichiestaOspite]:
    n = {"o": NS}
    risultato: list[RichiestaOspite] = []
    for res in radice.iterfind(".//o:ReservationsList/o:HotelReservation", n):
        uid = res.find("o:UniqueID", n)
        if uid is None or not uid.get("ID"):
            log.warning("YesAlps: prenotazione senza UniqueID, ignorata.")
            continue
        cliente = res.find(".//o:ResGuests//o:Customer", n)
        nome = email = telefono = ""
        if cliente is not None:
            nome = " ".join(x for x in (_testo(cliente.find("o:PersonName/o:GivenName", n)),
                                        _testo(cliente.find("o:PersonName/o:Surname", n))) if x)
            email = _testo(cliente.find("o:Email", n))
            tel = cliente.find("o:Telephone", n)
            telefono = tel.get("PhoneNumber", "") if tel is not None else ""
        note = " ".join(t for c in res.iterfind(".//o:ResGlobalInfo/o:Comments/o:Comment", n)
                        for t in [_testo(c.find("o:Text", n))] + [_testo(li) for li in c.iterfind("o:ListItem", n)] if t)
        stanze = res.findall("o:RoomStays/o:RoomStay", n)
        for indice, stanza in enumerate(stanze):
            periodo = stanza.find("o:TimeSpan", n)
            tipo = stanza.find("o:RoomTypes/o:RoomType", n)
            if periodo is None or not periodo.get("Start") or not periodo.get("End"):
                log.warning("YesAlps: prenotazione %s senza date, ignorata.", uid.get("ID"))
                continue
            ospiti = sum(int(g.get("Count", "0") or 0) for g in stanza.iterfind("o:GuestCounts/o:GuestCount", n))
            risultato.append(RichiestaOspite(
                id_yesalps=uid.get("ID"), tipo_id=uid.get("Type", "14"), indice=indice,
                stato=res.get("ResStatus", "Requested"),
                categoria=(tipo.get("RoomTypeCode", "") if tipo is not None else ""),
                camera=(tipo.get("RoomID") if tipo is not None else None) or None,
                inizio=dt.date.fromisoformat(periodo.get("Start")[:10]),
                fine=dt.date.fromisoformat(periodo.get("End")[:10]),
                nome=nome, email=email, telefono=telefono, ospiti=ospiti, note=note,
                ricevuta=res.get("CreateDateTime", ""),
            ))
        if not stanze:   # annullamenti senza dettagli delle camere
            risultato.append(RichiestaOspite(uid.get("ID"), uid.get("Type", "15"), 0,
                                             res.get("ResStatus", "Cancelled"), "", None, dt.date.min, dt.date.min))
    return risultato


def _attr(valore: str) -> str:
    return escape(valore, {'"': "&quot;"})


def _attr_controllo(p: Periodo) -> str:
    camera = f' InvCode="{_attr(p.camera)}"' if p.camera else ""
    return (f'Start="{p.inizio.isoformat()}" End="{p.ultima_notte.isoformat()}" '
            f'InvTypeCode="{_attr(p.categoria)}"{camera}')


def xml_freerooms(hotel_code: str, periodi: list[Periodo], versione: str, complete_set: bool = True) -> str:
    unique = '<UniqueID Type="16" ID="1" Instance="CompleteSet"/>' if complete_set else ""
    hotel = _attr(hotel_code)
    if versione >= "2020-10":
        righe = "".join(
            f'<Inventory><StatusApplicationControl {_attr_controllo(p)}/>'
            f'<InvCounts><InvCount CountType="2" Count="{p.libere}"/></InvCounts></Inventory>'
            for p in periodi
        )
        return (f'<?xml version="1.0" encoding="UTF-8"?>'
                f'<OTA_HotelInvCountNotifRQ xmlns="{NS}" Version="4">{unique}'
                f'<Inventories HotelCode="{hotel}">{righe}</Inventories></OTA_HotelInvCountNotifRQ>')
    righe = "".join(
        f'<AvailStatusMessage BookingLimit="{p.libere}" BookingLimitMessageType="SetLimit">'
        f'<StatusApplicationControl {_attr_controllo(p)}/></AvailStatusMessage>'
        for p in periodi
    )
    return (f'<?xml version="1.0" encoding="UTF-8"?>'
            f'<OTA_HotelAvailNotifRQ xmlns="{NS}" Version="1.002">{unique}'
            f'<AvailStatusMessages HotelCode="{hotel}">{righe}</AvailStatusMessages></OTA_HotelAvailNotifRQ>')


def azione_freerooms(versione: str) -> str:
    return "OTA_HotelInvCountNotif:FreeRooms" if versione >= "2020-10" else "OTA_HotelAvailNotif:FreeRooms"


def _prefisso_capacita(versione: str) -> str:
    return "OTA_HotelInvCountNotif" if versione >= "2020-10" else "OTA_HotelAvailNotif"


class ClientAlpineBits:
    def __init__(self, url: str, utente: str, password: str, versione: str = "2022-10",
                 client_id: str = "alpesdoc-sync", sessione: requests.Session | None = None,
                 capacita: set[str] | None = None):
        """`capacita`: quelle negoziate con un handshake precedente (salvate dalla sincronizzazione). YesAlps
        (4/12/2026): l'handshake non va ripetuto a ogni chiamata, solo periodicamente, dopo un cambio di
        configurazione o quando il server lo chiede (Warning Status="ALPINEBITS_SEND_HANDSHAKE")."""
        if not (url and utente and password):
            raise ErroreAlpineBits("YesAlps: mancano url, utente o password AlpineBits.")
        self.url, self.auth, self.versione, self.client_id = url, (utente, password), versione, client_id
        self.sessione = sessione or requests.Session()
        self._capacita: set[str] | None = set(capacita) if capacita is not None else None
        self.handshake_fatto = False      # in questo giro: le capacità vanno salvate
        self.chiede_handshake = False     # il server ha chiesto di rifarlo

    def _invia(self, azione: str, xml: str) -> ET.Element:
        risposta = self.sessione.post(
            self.url,
            auth=self.auth,
            headers={"X-AlpineBits-ClientProtocolVersion": self.versione,
                     "X-AlpineBits-ClientID": self.client_id},
            files={"action": (None, azione), "request": ("request.xml", xml.encode("utf-8"), "text/xml")},
            timeout=60,
        )
        testo = risposta.text.strip()
        if risposta.status_code >= 400 or testo.startswith("ERROR"):
            raise ErroreAlpineBits(f"{azione}: HTTP {risposta.status_code} – {testo[:300]}")
        try:
            radice = ET.fromstring(testo)
        except ET.ParseError as errore:
            raise ErroreAlpineBits(f"{azione}: risposta non XML ({testo[:200]})") from errore
        errori = [e.text or e.get("ShortText") or e.get("Code") or "errore" for e in radice.iter(f"{{{NS}}}Error")]
        if errori:
            raise ErroreAlpineBits(f"{azione}: il server ha risposto con errore: {'; '.join(errori)}")
        for avviso in radice.iter(f"{{{NS}}}Warning"):
            if avviso.get("Status") == "ALPINEBITS_SEND_HANDSHAKE":
                log.info("YesAlps (%s): il server chiede un nuovo handshake.", azione)
                self.chiede_handshake, self._capacita = True, None
            elif avviso.get("Status") != "ALPINEBITS_HANDSHAKE":
                log.warning("YesAlps (%s): %s", azione, (avviso.text or avviso.get("Status") or "").strip())
        return radice

    def handshake(self) -> set[str]:
        """Restituisce azioni e capacità che il server dichiara per la nostra versione."""
        if self._capacita is not None:
            return self._capacita
        pref = _prefisso_capacita(self.versione)
        richiesta = {"versions": [{"version": self.versione, "actions": [
            {"action": "action_OTA_Ping"},
            {"action": f"action_{pref}", "supports": [
                f"{pref}_accept_rooms", f"{pref}_accept_categories",
                f"{pref}_accept_deltas", f"{pref}_accept_complete_set"]},
            {"action": "action_OTA_Read"},   # GuestRequests: il server risponde solo con ciò che chiediamo
        ]}]}
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><OTA_PingRQ xmlns="{NS}" Version="8.000">'
               f'<EchoData>{escape(json.dumps(richiesta))}</EchoData></OTA_PingRQ>')
        radice = self._invia("OTA_Ping:Handshaking", xml)
        capacita: set[str] = set()
        for avviso in radice.iter(f"{{{NS}}}Warning"):
            if avviso.get("Status") == "ALPINEBITS_HANDSHAKE" and avviso.text:
                for versione in json.loads(avviso.text).get("versions", []):
                    if versione.get("version") != self.versione:
                        continue
                    for azione in versione.get("actions", []):
                        capacita.add(azione["action"])
                        capacita.update(azione.get("supports", []))
        self._capacita = capacita
        self.handshake_fatto, self.chiede_handshake = True, False
        return capacita

    def invia_disponibilita(self, hotel_code: str, periodi: list[Periodo]) -> str:
        """Handshake + invio. Restituisce la modalità usata ('complete_set' o 'deltas')."""
        pref = _prefisso_capacita(self.versione)
        capacita = self.handshake()
        log.info("YesAlps – capacità dichiarate dal server: %s", ", ".join(sorted(capacita)) or "nessuna")
        if capacita and f"action_{pref}" not in capacita:
            raise ErroreAlpineBits(f"Il server non accetta FreeRooms nella versione {self.versione}.")
        per_camere = any(p.camera for p in periodi)
        richiesta_tipo = f"{pref}_accept_rooms" if per_camere else f"{pref}_accept_categories"
        if capacita and richiesta_tipo not in capacita:
            altro = "categorie" if per_camere else "singole camere"
            raise ErroreAlpineBits(f"Il server accetta solo {altro}: rivedi i codici YesAlps in configurazione.")

        if not capacita or f"{pref}_accept_complete_set" in capacita or self.versione < "2022-10":
            modalita = "complete_set"
        elif f"{pref}_accept_deltas" in capacita:
            modalita = "deltas"   # inviamo comunque ogni notte dell'orizzonte: equivale a un set completo
        else:
            raise ErroreAlpineBits("Il server non dichiara né CompleteSet né deltas.")
        xml = xml_freerooms(hotel_code, periodi, self.versione, complete_set=(modalita == "complete_set"))
        self._invia(azione_freerooms(self.versione), xml)
        return modalita

    def leggi_richieste(self, hotel_code: str, da: dt.datetime | None = None) -> list[RichiestaOspite]:
        """Scarica le richieste/prenotazioni.

        Senza `da`: quelle non ancora consegnate (YesAlps le considera consegnate anche senza conferma di
        ricezione, verificato il 3/12/2026). Con `da`: tutte quelle dal momento indicato (YesAlps considera al
        massimo l'ultimo mese), anche già consegnate. La sincronizzazione passa il momento dell'ultima lettura
        riuscita (come suggerito da YesAlps il 4/12/2026): così un giro interrotto non perde richieste.
        """
        capacita = self.handshake()
        if capacita and "action_OTA_Read" not in capacita:
            raise ErroreAlpineBits("Il server YesAlps non permette di leggere le prenotazioni (GuestRequests).")
        criterio = f'<SelectionCriteria Start="{da:%Y-%m-%dT%H:%M:%S}"/>' if da else ""
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><OTA_ReadRQ xmlns="{NS}" Version="7.000">'
               f'<ReadRequests><HotelReadRequest HotelCode="{_attr(hotel_code)}">{criterio}</HotelReadRequest>'
               f'</ReadRequests></OTA_ReadRQ>')
        return leggi_guest_requests(self._invia("OTA_Read:GuestRequests", xml))

    def conferma_ricezione(self, richieste: list[RichiestaOspite]) -> None:
        """Dice a YesAlps che le prenotazioni sono state registrate: non verranno più rimandate."""
        visti = {(r.tipo_id, r.id_yesalps) for r in richieste}
        if not visti:
            return
        righe = "".join(f'<HotelReservation><UniqueID Type="{_attr(t)}" ID="{_attr(i)}"/></HotelReservation>'
                        for t, i in sorted(visti))
        xml = (f'<?xml version="1.0" encoding="UTF-8"?><OTA_NotifReportRQ xmlns="{NS}" Version="7.000">'
               f'<Success/><NotifDetails><HotelNotifReport><HotelReservations>{righe}'
               f'</HotelReservations></HotelNotifReport></NotifDetails></OTA_NotifReportRQ>')
        self._invia("OTA_NotifReport:GuestRequests", xml)
