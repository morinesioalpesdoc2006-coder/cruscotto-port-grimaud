"""
Cruscotto di gestione – Port Grimaud
==================================

Unico punto di comando per le prenotazioni dell'agriturismo, pensato per essere semplice e chiaro
(testo grande, pochi passaggi, conferma prima di ogni azione che libera delle date).
Menu in alto:

  Oggi               – chi arriva, chi parte, richieste da decidere, stato della sincronizzazione;
  Richieste          – conferma o rifiuta le richieste dal sito, da agriturismo.it e da YesAlps;
  Calendario         – il mese di tutti gli alloggi (solo confermate, un colore per alloggio);
  Camere             – appartamenti e camere, ognuno col suo colore e il suo calendario;
  Nuova prenotazione – inserimento guidato in quattro passi;
  Prenotazioni       – elenco con ricerca e annullamento;
  Contrassegni       – registri alcol, bottiglie e contrassegni (vista_contrassegni.py).

Ogni elenco si scarica in Excel o PDF o si invia su WhatsApp (esporta.py). L'aspetto (stile.py e
.streamlit/config.toml) riprende colori, logo e caratteri del sito www.alpesdoc.com.

Avvio in locale:      streamlit run cruscotto.py
Prova senza Google:   CRUSCOTTO_DEMO=1 streamlit run cruscotto.py
"""
from __future__ import annotations

import calendar
import dataclasses
import datetime as dt
import hmac
import html
import importlib
import os
import sys
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st

# Streamlit Cloud, dopo un aggiornamento da GitHub, rilancia questo file ma può tenere in memoria la versione
# vecchia degli altri file del progetto (4/12/2026: "module 'stile' has no attribute 'periodo'" e CSS vecchio).
# Per questo, prima di usarli, ricarico ogni modulo del progetto il cui file è cambiato da quando l'ho visto
# l'ultima volta (la prima volta lo ricarico comunque: non so se quello in memoria è aggiornato).
MODULI_PROGETTO = ("tema", "stile", "esporta", "rete_google", "sync_calendari", "prenotazioni", "contrassegni",
                   "moduli", "vista_contrassegni", "notifiche", "accesso", "assistente")


@st.cache_resource
def _un_ricaricamento_alla_volta() -> threading.Lock:
    """Lo stesso lucchetto per tutte le sessioni: con più persone collegate, dopo un aggiornamento due sessioni
    non ricaricano insieme lo stesso modulo (una lo vedrebbe a metà)."""
    return threading.Lock()


def ricarica_moduli_cambiati() -> None:
    with _un_ricaricamento_alla_volta():
        _ricarica_moduli_cambiati()


def _ricarica_moduli_cambiati() -> None:
    for nome in MODULI_PROGETTO:            # in quest'ordine: ognuno dopo i moduli che importa
        modulo = sys.modules.get(nome)
        if modulo is None or not getattr(modulo, "__file__", None):
            continue
        try:
            firma = os.path.getmtime(modulo.__file__)
        except OSError:
            continue
        if getattr(modulo, "_firma_file", None) != firma:
            modulo = importlib.reload(modulo)
            modulo._firma_file = firma


ricarica_moduli_cambiati()

import accesso
import assistente
import esporta
import prenotazioni as pr
import stile
import tema
from sync_calendari import (STATO_CONFERMATA, STATO_IN_ATTESA, STATO_RIFIUTATA, ORIGINE_AGRI, ORIGINE_GOOGLE,
                            ORIGINE_YESALPS, CalendarioGoogle, carica_config)

st.set_page_config(page_title="Port Grimaud – Gestione", page_icon=str(stile.FAVICON), layout="wide")
stile.applica()

DEMO = os.environ.get("CRUSCOTTO_DEMO") == "1"
UN_GIORNO = dt.timedelta(days=1)

# Su Streamlit Community Cloud i segreti stanno in st.secrets: li rendo disponibili come variabili d'ambiente.
try:
    for chiave in ("SYNC_CONFIG", "GOOGLE_SERVICE_ACCOUNT_JSON", "CRUSCOTTO_PASSWORD", "GITHUB_TOKEN_SYNC"):
        if chiave in st.secrets and not os.environ.get(chiave):
            os.environ[chiave] = str(st.secrets[chiave])
except Exception:  # noqa: BLE001  (nessun file di segreti: va bene in locale)
    pass


# --------------------------------------------------------------------------- #
# Accesso
# --------------------------------------------------------------------------- #
def questo_dispositivo() -> str:
    """Come chiamare il dispositivo dell'app: "questo computer" se l'app l'ha detto (?pc=1), se no "questo telefono"."""
    return "questo computer" if st.session_state.get("da_computer") else "questo telefono"


def senza_password() -> bool:
    """Prova (salvo CRUSCOTTO_DEMO_PASSWORD=1, per provare l'accesso) o avvio dall'icona sul desktop."""
    return ((DEMO and os.environ.get("CRUSCOTTO_DEMO_PASSWORD") != "1")
            or os.environ.get("CRUSCOTTO_SOLO_QUESTO_PC") == "1")


def controlla_password() -> None:
    # Aperto dall'app installabile (docs/app): lo ricordo per tutta la sessione, i parametri poi spariscono.
    if st.query_params.get("app") == "1":
        st.session_state["da_app"] = True
        del st.query_params["app"]
    if st.query_params.get("pc") == "1":           # l'app è aperta sul computer, non sul telefono
        st.session_state["da_computer"] = True
        del st.query_params["pc"]
    gettone = st.query_params.get("ricordami")
    if gettone:
        del st.query_params["ricordami"]
    # Senza password: prova, oppure avvio dall'icona sul desktop (raggiungibile solo da questo computer).
    if senza_password() or st.session_state.get("entrato"):
        return
    attesa = os.environ.get("CRUSCOTTO_PASSWORD", "")
    if st.session_state.pop("dimentica", False):
        with st.container(key="gettone"):
            st.html(accesso.script_dimentica(), unsafe_allow_javascript=True)
    if gettone and st.session_state.get("da_app") and accesso.gettone_valido(gettone, attesa):
        st.session_state["entrato"] = True
        st.session_state["ricordami"] = True          # rinnovo il gettone (scadenza spostata in avanti)
        return
    _, centro, _ = st.columns([1, 1.3, 1])
    with centro:
        st.markdown(f'<div class="centrato">{stile.logo_html(120)}</div>', unsafe_allow_html=True)
        st.markdown('<h1 class="centrato">Port Grimaud</h1>'
                    '<p class="centrato">Cruscotto di gestione</p>', unsafe_allow_html=True)
        if not attesa:
            st.error("Password del cruscotto non impostata (CRUSCOTTO_PASSWORD).")
            st.stop()
        with st.form("accesso"):
            scritta = st.text_input("Scrivi la password", type="password")
            ricorda = (st.checkbox(f"Ricordami su {questo_dispositivo()}", value=True)
                       if st.session_state.get("da_app") else False)
            if st.form_submit_button("Entra", type="primary", width="stretch"):
                if hmac.compare_digest(scritta.encode(), attesa.encode()):
                    st.session_state["entrato"] = True
                    st.session_state["ricordami"] = ricorda
                    st.rerun()
                st.error("Password sbagliata. Riprova.")
    st.stop()


# --------------------------------------------------------------------------- #
# Collegamento a Google (o ai dati di prova)
# --------------------------------------------------------------------------- #
CONFIG_DEMO = {
    "generale": {"fuso_orario": "Europe/Rome", "calendario_archivio": "demo-archivio"},
    "yesalps": {"calendario_richieste": "demo-richieste"},
    "alloggi": [{"nome": n, "google_calendar_id": f"demo-{i}", "yesalps": True}
                for i, n in enumerate(["Appartamento Regina delle Alpi", "Appartamento Annalisa",
                                       "Appartamento Isotta", "Appartamento Isabella", "Appartamento Panorama",
                                       "Camera Anemone", "Camera Rododendro", "Camera Bucaneve"])],
}


def _momento(giorni_fa: float) -> str:
    """Data e ora di creazione di un evento di prova, come la scrive Google ("...Z")."""
    momento = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=giorni_fa)
    return momento.strftime("%Y-%m-%dT%H:%M:%S.000Z")


class GoogleDemo:
    """Calendario finto in memoria, per provare il cruscotto senza toccare Google."""

    def __init__(self):
        oggi = dt.date.today()
        d = lambda n: (oggi + dt.timedelta(days=n)).isoformat()  # noqa: E731
        self.eventi: dict[str, dict] = {}
        self.n = 0
        # Richieste da confermare: stanno nel calendario delle richieste, con l'alloggio segnato
        self._ev("demo-richieste", d(29), d(33), "[RICHIESTA] Appartamento Isabella - Mario Rossi", "tentative",
                 "Richiesta di Prenotazione\nOSPITE\nNome: Mario Rossi\nEmail: mario.rossi@example.com\n"
                 "Telefono: +39 333 1234567\nDETTAGLI\nOspiti: 3\nPrezzo: €560.00\n\nNote: Cagnolino",
                 privato={"sync_source": "sito", "sync_stato": STATO_IN_ATTESA,
                          "sync_alloggio": "Appartamento Isabella", "sync_ricevuta": _momento(2.3)},
                 creatore="booking-calendar-bot@alpesdoc-sito.iam.gserviceaccount.com")
        self._ev("demo-richieste", d(5), d(8), "[DA CONFERMARE] agriturismo.it – Prenotazione Bianchi", "tentative",
                 "Importata automaticamente da agriturismo.it.",
                 privato={"sync_source": ORIGINE_AGRI, "sync_stato": STATO_IN_ATTESA, "sync_uid": "a1",
                          "sync_alloggio": "Camera Anemone"}, creato=_momento(9.2))
        self._ev("demo-richieste", d(12), d(16), "[DA CONFERMARE] YesAlps – Appartamento Isotta - Lisa Müller",
                 "tentative", "Richiesta di prenotazione da YesAlps\nOSPITE\nNome: Lisa Müller-Schönberger\n"
                 "Email: lisa.mueller-schoenberger.familienurlaub@ferienwohnung-beispiel.example.de\n"
                 "Telefono: +49 171 2345678\nDETTAGLI\nOspiti: 4\n\nNote: Arriviamo in serata",
                 privato={"sync_source": ORIGINE_YESALPS, "sync_stato": STATO_IN_ATTESA, "sync_uid": "Y1",
                          "sync_res": "Y1", "sync_alloggio": "Appartamento Isotta",
                          "sync_ricevuta": _momento(0.2)})
        self._ev("demo-2", d(14), d(18), "Famiglia Ferrero", "confirmed", "Nome: Famiglia Ferrero\nOspiti: 4")
        self._ev("demo-0", d(1), d(6), "[CONFERMATA] Appartamento Regina delle Alpi - Giulia Conti", "confirmed",
                 "Nome: Giulia Conti\nEmail: giulia@example.com\nTelefono: 347 555 1234\nOspiti: 2")
        self._ev("demo-4", d(0), d(3), "[CONFERMATA] Appartamento Panorama - Luca Neri", "confirmed",
                 "Nome: Luca Neri\nTelefono: 340 111 2222\nOspiti: 4\nPrezzo: 390 €")
        self._ev("demo-1", d(-3), d(0), "Anna Colombo", "confirmed", "Nome: Anna Colombo\nOspiti: 2")
        self._ev("demo-1", d(-40), d(-35), "Marco Villa", "confirmed", "Nome: Marco Villa\nOspiti: 3")
        self._ev("demo-6", d(3), d(5), "Paolo Gallo", "confirmed", "Nome: Paolo Gallo")
        self._ev("demo-7", d(20), d(27), "[CONFERMATA] Camera Bucaneve - Sara Ricci", "confirmed",
                 "Nome: Sara Ricci\nOspiti: 2")
        # Annullate (nell'archivio): una di 2 giorni fa, ancora riattivabile, e una di 40 giorni fa (solo nell'Excel)
        self._ev("demo-archivio", d(9), d(12), "[ANNULLATA] Camera Rododendro - Elena Marino", "confirmed",
                 "Nome: Elena Marino\nTelefono: 348 222 3333\nOspiti: 2",
                 privato={"sync_stato": STATO_RIFIUTATA, "sync_alloggio": "Camera Rododendro",
                          "sync_chiusa_il": _momento(2)})
        self._ev("demo-archivio", d(30), d(34), "[ANNULLATA] Appartamento Annalisa - Davide Russo", "confirmed",
                 "Nome: Davide Russo\nOspiti: 4",
                 privato={"sync_stato": STATO_RIFIUTATA, "sync_alloggio": "Appartamento Annalisa",
                          "sync_chiusa_il": _momento(40)})
        self._ev("demo-richieste", d(21), d(24), "[DA ASSEGNARE] YesAlps - Famiglia Weber", "tentative",
                 "Richiesta di disponibilità da YesAlps (alloggio non indicato)\nRiferimento YesAlps: 6518772\n"
                 "OSPITE\nNome: Famiglia Weber\nEmail: weber@example.com\nDETTAGLI\nOspiti: 16\n\n"
                 "Note: Due famiglie con un cane", privato={"sync_source": ORIGINE_YESALPS, "sync_stato": STATO_IN_ATTESA,
                                                            "sync_uid": "6518772", "sync_res": "6518772"},
                 creato=_momento(1.1))

    def _ev(self, cal, inizio, fine, titolo, stato, descrizione="", privato=None, creatore="morinesio@example.com",
            creato=None):
        self.n += 1
        e = {"id": f"e{self.n}", "cal": cal, "summary": titolo, "status": stato, "description": descrizione,
             "start": {"date": inizio}, "end": {"date": fine}, "creator": {"email": creatore},
             "created": creato or _momento(20 + self.n)}
        if privato:
            e["extendedProperties"] = {"private": privato}
        self.eventi[e["id"]] = e

    def elenca(self, cal, da, a):
        return [e for e in self.eventi.values() if e["cal"] == cal
                and e["start"]["date"] < a.isoformat() and e["end"]["date"] > da.isoformat()]

    def crea(self, cal, corpo):
        self.n += 1
        e = dict(corpo, id=f"e{self.n}", cal=cal, created=_momento(0))
        self.eventi[e["id"]] = e
        return e

    def aggiorna(self, cal, eid, corpo):
        self.eventi[eid].update(corpo)
        return self.eventi[eid]

    def elimina(self, cal, eid):
        self.eventi.pop(eid, None)

    def evento(self, cal, eid):
        e = self.eventi.get(eid)
        return dict(e) if e and e["cal"] == cal else None

    def cerca(self, cal, chiave, valore):
        return [e for e in self.eventi.values() if e.get("extendedProperties", {}).get("private", {}).get(chiave) == valore]


@st.cache_resource
def collegamento(versione: int = 0):
    """Configurazione e collegamento con Google: uno solo per tutto il server, condiviso da tutte le persone
    collegate (per questo le richieste a Google passano da rete_google, che le tiene separate). `versione` cambia
    quando sync_calendari viene ricaricato dopo un aggiornamento: così non resta in memoria il collegamento creato
    dal codice vecchio."""
    if DEMO:
        return CONFIG_DEMO, GoogleDemo()
    config = carica_config(Path(os.environ.get("CRUSCOTTO_CONFIG", "config.toml")))
    return config, CalendarioGoogle(config.get("generale", {}).get("credenziali_google"))


def avvia_sincronizzazione(config: dict) -> str:
    """Lancia subito la sincronizzazione su GitHub Actions (facoltativo: serve un token)."""
    repo = config.get("cruscotto", {}).get("github_repo", "")
    token = os.environ.get("GITHUB_TOKEN_SYNC", "")
    if DEMO:
        return "Modalità prova: nessuna sincronizzazione reale."
    if not (repo and token):
        return "Il sito e i portali si aggiornano da soli entro pochi minuti."
    try:
        r = requests.post(f"https://api.github.com/repos/{repo}/actions/workflows/sync.yml/dispatches",
                          headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json"},
                          json={"ref": config.get("cruscotto", {}).get("branch", "main")}, timeout=15)
        r.raise_for_status()
        return "Il sito e i portali si stanno aggiornando: ci vuole qualche minuto."
    except requests.RequestException:
        return "Il sito e i portali si aggiorneranno da soli al prossimo giro automatico."


@st.cache_data(ttl=300, show_spinner=False)
def ultima_sincronizzazione(repo: str) -> dict | None:
    """Ultima esecuzione del workflow su GitHub (repository pubblico: basta l'API senza token)."""
    if DEMO or not repo:
        return None
    token = os.environ.get("GITHUB_TOKEN_SYNC", "")
    try:
        r = requests.get(f"https://api.github.com/repos/{repo}/actions/workflows/sync.yml/runs",
                         params={"per_page": 5}, timeout=10,
                         headers={"Accept": "application/vnd.github+json",
                                  **({"Authorization": f"Bearer {token}"} if token else {})})
        r.raise_for_status()
        finite = [x for x in r.json().get("workflow_runs", []) if x.get("status") == "completed"]
    except (requests.RequestException, ValueError):
        return None
    if not finite:
        return None
    x = finite[0]
    return {"esito": x.get("conclusion"), "url": x.get("html_url", ""),
            "quando": dt.datetime.fromisoformat(x["updated_at"].replace("Z", "+00:00"))}


# --------------------------------------------------------------------------- #
# Dati della pagina
# --------------------------------------------------------------------------- #
@st.cache_data(ttl=120, show_spinner="Leggo i calendari…")
def leggi_calendari(_google, _config: dict, oggi: dt.date, fuso: str) -> tuple[list, list, list]:
    """(prenotazioni, richieste YesAlps da assegnare, problemi). Prenotazioni da un anno fa in avanti."""
    tz = ZoneInfo(fuso)
    mesi = int(_config.get("generale", {}).get("mesi_avanti", 18))
    da, a = oggi - dt.timedelta(days=366), oggi + dt.timedelta(days=31 * mesi)
    voci, errori = pr.elenca(_google, _config, da, a, tz)
    problemi = [("errore", e) for e in errori]
    try:   # rifiutate e annullate: stanno nel calendario d'archivio, servono solo all'elenco
        voci += pr.archiviate(_google, _config, da, a, tz)
    except Exception as errore:  # noqa: BLE001
        problemi.append(("avviso", f"Archivio delle prenotazioni rifiutate non leggibile ({errore})"))
    try:
        richieste = [r for r in pr.richieste_da_assegnare(_google, _config, oggi - UN_GIORNO, a, tz) if r.fine > oggi]
    except Exception as errore:  # noqa: BLE001
        richieste = []
        problemi.append(("errore", f"Richieste YesAlps non leggibili ({errore})"))
    voci.sort(key=lambda v: (v.inizio, v.alloggio))
    return voci, richieste, problemi


@dataclass
class Contesto:
    config: dict = field(default_factory=dict)
    google: object = None
    tz: ZoneInfo = field(default_factory=lambda: ZoneInfo("Europe/Rome"))
    oggi: dt.date = field(default_factory=dt.date.today)
    voci: list = field(default_factory=list)
    richieste: list = field(default_factory=list)
    problemi: list = field(default_factory=list)
    errore: str = ""

    @property
    def alloggi(self) -> list[dict]:
        return self.config.get("alloggi", [])

    @property
    def attive(self) -> list[pr.Voce]:
        """Confermate e in attesa (quelle che occupano le date)."""
        return [v for v in self.voci if v.stato != STATO_RIFIUTATA]

    @property
    def in_attesa(self) -> list[pr.Voce]:
        return [v for v in self.voci if v.stato == STATO_IN_ATTESA and v.fine > self.oggi]

    @property
    def da_decidere(self) -> int:
        return len(self.in_attesa) + len(self.richieste)

    @property
    def adesso(self) -> dt.datetime:
        return dt.datetime.now(self.tz)

    @property
    def scadute(self) -> list[pr.Voce]:
        """Richieste senza risposta da più di GIORNI_SCADENZA giorni."""
        return [v for v in self.in_attesa + self.richieste if v.scaduta(self.adesso)]


CTX = Contesto()
PAGINE: dict[str, st.Page] = {}


def prepara() -> Contesto:
    try:
        config, google = collegamento(id(CalendarioGoogle))
    except Exception as errore:  # noqa: BLE001
        return Contesto(errore=f"Non riesco a collegarmi a Google Calendar ({errore}).")
    fuso = config.get("generale", {}).get("fuso_orario", "Europe/Rome")
    tz = ZoneInfo(fuso)
    oggi = dt.datetime.now(tz).date()
    try:
        voci, richieste, problemi = leggi_calendari(google, config, oggi, fuso)
    except Exception as errore:  # noqa: BLE001
        return Contesto(config, google, tz, oggi, errore=f"Non riesco a leggere i calendari ({errore}).")
    return Contesto(config, google, tz, oggi, voci, richieste, problemi)


def dati_pronti() -> bool:
    """Mostra gli eventuali problemi di lettura; False se non ci sono dati da mostrare."""
    if CTX.errore:
        st.error(CTX.errore + " Riprova tra qualche minuto.")
        return False
    for livello, testo in CTX.problemi:
        (st.error if livello == "errore" else st.warning)(testo)
    return True


# --------------------------------------------------------------------------- #
# Testi e pezzi comuni
# --------------------------------------------------------------------------- #
PROVENIENZA = {"sito": "Sito web", ORIGINE_AGRI: "agriturismo.it", ORIGINE_YESALPS: "YesAlps",
               pr.ORIGINE_CRUSCOTTO: "Inserita da te", ORIGINE_GOOGLE: "Google Calendar"}
TIPO_STATO = {STATO_CONFERMATA: "confermata", STATO_IN_ATTESA: "attesa", STATO_RIFIUTATA: "rifiutata"}
COLONNE = ["Alloggio", "Ospite", "Arrivo", "Partenza", "Notti", "Ospiti", "Stato", "Provenienza", "Telefono",
           "Email", "Prezzo", "Note", "Annullata il"]


def e(testo) -> str:
    return html.escape(str(testo or ""))


def nome_breve(alloggio: str) -> str:
    for prefisso in ("Appartamento ", "Camera "):
        if alloggio.startswith(prefisso):
            return alloggio[len(prefisso):]
    return alloggio


def colore_alloggio(alloggio: str) -> str:
    """Il colore dell'alloggio come variabile CSS (Ed, 10/12/2026). Segue l'ordine degli alloggi nella
    configurazione, così ogni camera e appartamento ha sempre lo stesso colore."""
    return "var(--" + nome_colore_alloggio(alloggio).replace("_", "-") + ")"


def nome_colore_alloggio(alloggio: str) -> str:
    nomi = [a["nome"] for a in CTX.alloggi]
    i = nomi.index(alloggio) if alloggio in nomi else len(nomi)
    return tema.COLORI_ALLOGGI[i % len(tema.COLORI_ALLOGGI)]


def testo_alloggio(alloggio: str) -> str:
    """Colore della scritta sul colore dell'alloggio: bianco, o marrone sui colori chiari (giallo, arancione…)."""
    return "var(--" + tema.TESTO_ALLOGGI.get(nome_colore_alloggio(alloggio), "bianco").replace("_", "-") + ")"


def stato_leggibile(v: pr.Voce) -> str:
    if v.stato == STATO_RIFIUTATA:
        return "Annullata" if pr.annullata(v) else "Rifiutata"
    return "Confermata" if v.stato == STATO_CONFERMATA else "Da confermare"


def provenienza(v: pr.Voce) -> str:
    return PROVENIENZA.get(v.origine, v.origine_leggibile)


def riassunto(v: pr.Voce) -> str:
    """Es. "Mario Rossi – Isabella, ven 5 dic → lun 8 dic (3 notti)"."""
    return (f"{v.ospite or v.titolo} – {nome_breve(v.alloggio)}, {stile.data_breve(v.inizio)} → "
            f"{stile.data_breve(v.fine)} ({stile.notti(v.notti)})")


def ospiti_testo(v: pr.Voce) -> str:
    n = v.ospiti.strip()
    return f"{n} ospit{'e' if n == '1' else 'i'}" if n.isdigit() else n


# Provenienza ben riconoscibile: un'icona e un colore del sito per ogni canale (niente semaforo: è uno stato)
ORIGINI = {"sito": ("Sito alpesdoc.com", "language", "o-sito"),
           ORIGINE_YESALPS: ("YesAlps", "landscape", "o-yesalps"),
           ORIGINE_AGRI: ("agriturismo.it", "agriculture", "o-agri"),
           pr.ORIGINE_CRUSCOTTO: ("Inserita da te", "edit_note", "o-mano"),
           ORIGINE_GOOGLE: ("Google Calendar", "calendar_month", "o-mano")}


def origine_html(v: pr.Voce) -> str:
    nome, icona, classe = ORIGINI.get(v.origine, (provenienza(v), "public", "o-mano"))
    return f'<span class="sc-origine {classe}">{stile.icona(icona)}{e(nome)}</span>'


def quando_html(momento: dt.datetime) -> str:
    """Es. "oggi alle 9:41", "ieri alle 21:35", "sab 5 dic alle 01:32" (con l'anno se non è quest'anno)."""
    giorno = momento.date()
    giorni = (CTX.oggi - giorno).days
    if giorni == 0:
        testo = "oggi"
    elif giorni == 1:
        testo = "ieri"
    else:
        testo = stile.data_breve(giorno) + (f" {giorno.year}" if giorno.year != CTX.oggi.year else "")
    return f"{testo} alle {momento:%H:%M}"


def ricevuta_html(v: pr.Voce) -> str:
    """Quando è arrivata la richiesta e, se è ancora da decidere, entro quando rispondere."""
    if not v.ricevuta:
        return ""
    verbo = "Inserita" if v.origine in (pr.ORIGINE_CRUSCOTTO, ORIGINE_GOOGLE) else "Ricevuta"
    giorni = (CTX.oggi - v.ricevuta.date()).days
    fa = f" · {giorni} giorni fa" if giorni >= 2 else ""
    righe = f'<div class="sc-ricevuta">{stile.icona("schedule")}<span>{verbo} {quando_html(v.ricevuta)}{fa}</span></div>'
    if v.stato == STATO_IN_ATTESA and v.fine > CTX.oggi and v.scadenza:
        if v.scaduta(CTX.adesso):
            testo, classe, icona = f"Scaduta: aspetta una risposta da {giorni} giorni", "s-scaduta", "alarm"
        else:
            mancano = (v.scadenza.date() - CTX.oggi).days
            entro = "oggi" if mancano == 0 else "domani" if mancano == 1 else f"entro {stile.data_breve(v.scadenza.date())}"
            testo, classe, icona = f"Da gestire {entro}", "s-attesa", "hourglass_top"
        righe += f'<div class="sc-scadenza {classe}">{stile.icona(icona)}<span>{e(testo)}</span></div>'
    return righe


def scheda_html(v: pr.Voce, etichette: str = "", con_alloggio: bool = True) -> str:
    """Scheda di una prenotazione: da dove arriva e stato, chi e dove, quando, ricevuta il, contatti e note."""
    etichette = etichette or stile.etichetta(stato_leggibile(v), TIPO_STATO.get(v.stato, "origine"))
    dove = e(v.alloggio) if con_alloggio else "Alloggio da scegliere"
    anno = v.inizio.year != CTX.oggi.year or v.fine.year != CTX.oggi.year
    dettagli = [e(ospiti_testo(v)) if v.ospiti else "", e(v.prezzo) if v.prezzo else ""]
    contatti = []
    if v.telefono and (tel := pr.link_chiama(v.telefono)):
        contatti.append(f'<a href="{e(tel)}">{stile.icona("call")}<span>{e(v.telefono)}</span></a>')
    elif v.telefono:
        contatti.append(f'<span>{stile.icona("call")}<span>{e(v.telefono)}</span></span>')
    if v.email:     # stesso collegamento del pulsante Scrivi (email dalla casella di alpesdoc.com)
        scrivi = pr.link_scrivi(v, programma=posta()[0])
        nuova_scheda = ' target="_blank" rel="noopener"' if scrivi.startswith("http") else ""
        contatti.append(f'<a href="{e(scrivi)}"{nuova_scheda}>{stile.icona("mail")}<span>{e(v.email)}</span></a>')
    # Intestazione: provenienza; stato con sotto quando è arrivata e entro quando rispondere (richiesta di
    # Ed: visibile al primo sguardo); chi e dove. Sul computer lo stato sta a destra, sul telefono sotto.
    righe = [f'<div class="sc-intesta">{origine_html(v)}<div class="sc-stato">{etichette}{ricevuta_html(v)}</div>'
             f'<div class="sc-chi"><div class="nome-ospite">{e(v.ospite or v.titolo)}</div>'
             f'<div class="sc-alloggio">{dove}</div></div></div>',
             f'<div class="sc-quando">{stile.periodo(v.inizio, v.fine, anno)} · {stile.notti(v.notti)}</div>']
    if any(dettagli):
        righe.append(f'<div class="sc-dettaglio">{" · ".join(x for x in dettagli if x)}</div>')
    if contatti:
        righe.append(f'<div class="sc-contatti">{"".join(contatti)}</div>')
    if v.note:
        righe.append(f'<div class="nota">{e(v.note).replace(chr(10), "<br>")}</div>')
    return "".join(righe)


def tabella_prenotazioni(voci: list[pr.Voce], colonne: list[str] | None = None) -> pd.DataFrame:
    righe = [{"Alloggio": v.alloggio, "Ospite": v.ospite or v.titolo, "Arrivo": f"{v.inizio:%d/%m/%Y}",
              "Partenza": f"{v.fine:%d/%m/%Y}", "Notti": v.notti, "Ospiti": v.ospiti, "Stato": stato_leggibile(v),
              "Provenienza": provenienza(v), "Telefono": v.telefono, "Email": v.email, "Prezzo": v.prezzo,
              "Note": v.note, "Annullata il": chiusa_testo(v)} for v in voci]
    return pd.DataFrame(righe, columns=COLONNE)[colonne or COLONNE]


def chiusa_testo(v: pr.Voce) -> str:
    """Per l'Excel: quando è stata annullata o rifiutata (vuoto per le attive)."""
    quando = pr.chiusa_il(v, CTX.tz) if v.stato == STATO_RIFIUTATA else None
    return f"{quando:%d/%m/%Y}" if quando else ""


def occupato(alloggio: str, inizio: dt.date, fine: dt.date, escludi: pr.Voce | None = None) -> list[pr.Voce]:
    """Prenotazioni confermate dell'alloggio in quel periodo (le richieste in attesa non occupano)."""
    return [v for v in CTX.voci if v.stato == STATO_CONFERMATA and v.alloggio == alloggio
            and v.inizio < fine and inizio < v.fine and v is not escludi]


def richieste_concorrenti(v: pr.Voce) -> list[pr.Voce]:
    """Altre richieste in attesa per lo stesso alloggio e date che si sovrappongono."""
    return [x for x in CTX.in_attesa if x is not v and x.alloggio == v.alloggio
            and x.inizio < v.fine and v.inizio < x.fine]


def posta() -> tuple[str, str]:
    """(programma, casella) per le email agli ospiti: Outlook con la casella di alpesdoc.com, se non
    configurato diversamente in [cruscotto] email_programma / email_mittente."""
    impostazioni = (CTX.config or {}).get("cruscotto", {})
    return (impostazioni.get("email_programma", "outlook"),
            impostazioni.get("email_mittente", pr.MITTENTE_PREDEFINITO))


def aiuto_posta() -> str:
    programma, casella = posta()
    if programma == "outlook" and casella:
        return f"Si apre Outlook: l'email parte da {casella} (se chiede di entrare, usa questa casella)."
    if programma == "outlook":
        return ("Si apre Outlook: l'email parte dalla casella con cui sei entrato "
                "(usa quella dell'agriturismo, @alpesdoc.com).")
    return "Si apre il programma di posta di questo dispositivo."


# --------------------------------------------------------------------------- #
# Dopo ogni azione: riquadro verde con "avvisa l'ospite" e promemoria del portale
# --------------------------------------------------------------------------- #
def fatto(testo: str, voce: pr.Voce | None = None, confermata: bool | None = None) -> None:
    st.session_state["avviso"] = {"testo": testo, "sync": avvia_sincronizzazione(CTX.config),
                                  "voce": voce, "confermata": confermata}
    leggi_calendari.clear()
    st.rerun()


def prova(azione, *argomenti, prima=None, **opzioni):
    """Esegue un'azione su Google; se non riesce lo dice con parole semplici. None = non riuscita.
    Più persone insieme (9/12/2026): le modifiche ai calendari passano una alla volta (pr.SCRITTURE) e i controlli
    di `prima` (la prenotazione è ancora com'era? le date sono ancora libere?) si fanno dal vivo nello stesso turno:
    nessuno conferma due volte la stessa richiesta né prenota date appena prese da un altro."""
    with pr.SCRITTURE:
        if prima is not None and not prima():
            return None
        try:
            return azione(*argomenti, **opzioni) or True
        except Exception as errore:  # noqa: BLE001
            st.error(f"Non sono riuscito a salvare la modifica ({errore}). Controlla la connessione e riprova.")
            return None


def invariata(v: pr.Voce) -> bool:
    """La prenotazione è ancora come la vede questa pagina? La rileggo da Google appena prima di cambiarla: se nel
    frattempo un'altra persona l'ha confermata, rifiutata o modificata non tocco nulla e ricarico la pagina con la
    situazione aggiornata."""
    try:
        adesso = CTX.google.evento(v.calendario, v.evento["id"])
    except Exception:  # noqa: BLE001  (Google non risponde: ci prova l'azione, che spiegherà l'errore)
        return True
    if adesso is not None and pr.firma(adesso) == pr.firma(v.evento):
        return True
    st.session_state["avviso_altri"] = (f"{v.ospite or v.titolo}: nel frattempo un'altra persona ha già gestito o "
                                        "cambiato questa prenotazione, quindi non ho toccato nulla. Qui sotto vedi "
                                        "la situazione aggiornata.")
    leggi_calendari.clear()
    st.rerun()


def ancora_libero(nomi: list[str], inizio: dt.date, fine: dt.date, escludi: pr.Voce | None = None) -> bool:
    """Controllo dal vivo appena prima di salvare: nel frattempo un'altra persona può aver prenotato le stesse date
    (l'elenco sullo schermo può essere di qualche minuto fa)."""
    for nome in nomi:
        alloggio = pr.alloggio_per_nome(CTX.config, nome)
        if alloggio is None:
            continue
        try:
            presi = pr.libero(CTX.google, alloggio, inizio, fine, CTX.tz,
                              escludi_id=escludi.evento["id"] if escludi else None)
        except Exception:  # noqa: BLE001  (Google non risponde: ci prova l'azione, che spiegherà l'errore)
            continue
        if presi:
            leggi_calendari.clear()
            st.error(f"Nel frattempo {nome_breve(nome)} è stato prenotato in queste date: " + "; ".join(
                f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in presi)
                + ". Non ho salvato: scegli altre date o un altro alloggio.")
            return False
    return True


def mostra_avviso() -> None:
    if altri := st.session_state.pop("avviso_altri", None):
        st.warning(altri, icon=":material/group:")
    avviso = st.session_state.pop("avviso", None)
    if not avviso:
        return
    voce, confermata = avviso.get("voce"), avviso.get("confermata")
    with st.container(key="fatto"):
        st.markdown(f"#### :material/check_circle: {avviso['testo']}")
        st.markdown(avviso["sync"])
        if voce is not None and confermata is not None:
            programma, _ = posta()
            whatsapp = pr.link_whatsapp(voce, confermata)
            email = pr.link_email(voce, confermata, programma=programma)
            if whatsapp or email:
                st.markdown("**Vuoi avvisare l'ospite?** Il messaggio è già scritto: controllalo e invialo.")
                colonne = iter(st.columns(3))
                if whatsapp:
                    next(colonne).link_button("Scrivi su WhatsApp", whatsapp, icon=":material/chat:", width="stretch")
                if email:
                    next(colonne).link_button("Scrivi un'email", email, icon=":material/mail:", width="stretch",
                                              help=aiuto_posta())
        link = CTX.config.get("cruscotto", {})
        origine = voce.origine if voce is not None else ""
        if origine == ORIGINE_AGRI:
            st.info("Rispondi all'ospite anche su **agriturismo.it**: il portale non accetta conferme da "
                    "programmi esterni." + (f" [Apri agriturismo.it]({link['link_agriturismo_it']})"
                                           if link.get("link_agriturismo_it") else ""))
        elif origine == ORIGINE_YESALPS:
            st.info("Rispondi all'ospite anche su **YesAlps**." +
                    (f" [Apri YesAlps]({link['link_yesalps']})" if link.get("link_yesalps") else ""))


def notifiche_iniziali() -> None:
    """All'apertura: un avviso a comparsa per le novità da gestire (una volta sola)."""
    if st.session_state.get("notifiche_mostrate") or CTX.errore:
        return
    st.session_state["notifiche_mostrate"] = True
    if n := len(CTX.richieste):
        st.toast(f"{n} richiest{'a' if n == 1 else 'e'} YesAlps da assegnare a un alloggio", icon=":material/inbox:")
    if n := len(CTX.in_attesa):
        st.toast(f"{n} prenotazion{'e' if n == 1 else 'i'} da confermare", icon=":material/notifications:")
    if n := len(CTX.scadute):
        st.toast(f"{n} richiest{'a aspetta' if n == 1 else 'e aspettano'} una risposta da più di "
                 f"{pr.GIORNI_SCADENZA} giorni", icon=":material/alarm:")


def stato_sincronizzazione() -> None:
    if DEMO:
        st.caption("Modalità prova: dati di esempio, Google Calendar non viene toccato.")
        return
    sync = ultima_sincronizzazione(CTX.config.get("cruscotto", {}).get("github_repo", ""))
    if not sync:
        return
    ora = sync["quando"].astimezone(CTX.tz)
    quando = f"{'oggi' if ora.date() == CTX.oggi else f'il {ora:%d/%m}'} alle {ora:%H:%M}"
    if sync["esito"] != "success":
        st.error(f"L'ultimo aggiornamento del sito e dei portali ({quando}) non è riuscito. "
                 f"[Vedi i dettagli]({sync['url']})")
    elif dt.datetime.now(dt.timezone.utc) - sync["quando"] > dt.timedelta(hours=3):
        st.warning(f"Il sito e i portali non si aggiornano da {quando}: da più di 3 ore.")
    else:
        st.caption(f":material/check: Sito e portali aggiornati {quando}.")


# --------------------------------------------------------------------------- #
# Schede delle prenotazioni e finestre di conferma
# --------------------------------------------------------------------------- #
def contatta(v: pr.Voce, chiave: str) -> None:
    """Pulsanti Chiama e Scrivi (email da Outlook con la casella di alpesdoc.com)."""
    chiama = pr.link_chiama(v.telefono)
    programma, _ = posta()
    scrivi = pr.link_scrivi(v, programma=programma)
    if not (chiama or scrivi):
        return
    with st.container(horizontal=True, wrap=False, key=f"azioni-contatti-{chiave}"):
        if chiama:
            st.link_button("Chiama", chiama, icon=":material/call:", width="stretch", help=f"Chiama {v.telefono}")
        if scrivi:
            st.link_button("Scrivi", scrivi, icon=":material/mail:", width="stretch", help=aiuto_posta())


def pulsante_modifica(v: pr.Voce, chiave: str) -> None:
    """Modifica (giallo ocra), sempre tra l'azione verde e quella rossa: richiesta di Ed del 7/12/2026."""
    if st.button("Modifica", key=f"modifica-{chiave}", icon=":material/edit:", width="stretch",
                 help="Cambia date, alloggio o dati dell'ospite (es. accordi presi in chat)"):
        dialogo_modifica(v)


def occupanti_confermati(v: pr.Voce) -> list[pr.Voce]:
    """Prenotazioni confermate che occupano già alloggio e date di `v`, lette al momento da Google."""
    alloggio = pr.alloggio_per_nome(CTX.config, v.alloggio)
    if alloggio is None:
        return occupato(v.alloggio, v.inizio, v.fine, escludi=v)
    try:
        return pr.libero(CTX.google, alloggio, v.inizio, v.fine, CTX.tz, escludi_id=v.evento["id"])
    except Exception:  # noqa: BLE001  (se Google non risponde uso i dati già letti)
        return occupato(v.alloggio, v.inizio, v.fine, escludi=v)


def conferma_richiesta(v: pr.Voce, forza: bool = False) -> None:
    def controlli() -> bool:
        if not invariata(v):
            return False
        if not forza and (occupanti := occupanti_confermati(v)):
            dialogo_conferma(v, occupanti)
            return False
        return True

    if prova(pr.conferma, CTX.google, v, CTX.config, prima=controlli):
        fatto(f"Prenotazione confermata: {riassunto(v)}. Da adesso le date sono chiuse sul sito e sui portali.",
              v, True)


def scheda(v: pr.Voce, azioni: str, sezione: str) -> None:
    """Una prenotazione in un riquadro. azioni: "decidi" (conferma/rifiuta), "annulla", "riattiva" o ""."""
    chiave = f"{sezione}-{v.evento['id']}"
    with st.container(key=f"card-{chiave}"):
        st.markdown(scheda_html(v), unsafe_allow_html=True)
        if v.stato != STATO_RIFIUTATA and v.fine > CTX.oggi:
            if prese := occupato(v.alloggio, v.inizio, v.fine, escludi=v):
                st.warning("Date già occupate da una prenotazione confermata: " + "; ".join(
                    f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in prese))
            elif v.stato == STATO_IN_ATTESA and (altre := richieste_concorrenti(v)):
                st.caption(":material/info: Per queste date c'è anche la richiesta di " + ", ".join(
                    o.ospite or "un altro ospite" for o in altre) + ": vince chi confermi per primo.")
        contatta(v, chiave)
        if azioni == "decidi":      # semaforo: Conferma (verde) · Modifica (ocra) · Rifiuta (rosso)
            with st.container(horizontal=True, wrap=False, key=f"azioni-decidi-{chiave}"):
                if st.button("Conferma", key=f"conferma-{chiave}", icon=":material/check:", type="primary",
                             width="stretch"):
                    conferma_richiesta(v)
                pulsante_modifica(v, chiave)
                if st.button("Rifiuta", key=f"cancella-{chiave}", icon=":material/close:", width="stretch"):
                    dialogo_rifiuta(v)
        elif azioni == "annulla":   # Modifica (ocra) · Annulla (rosso)
            with st.container(horizontal=True, wrap=False, key=f"azioni-annulla-{chiave}"):
                pulsante_modifica(v, chiave)
                if st.button("Annulla", key=f"cancella-an-{chiave}", icon=":material/event_busy:", width="stretch",
                             help="Annulla la prenotazione: le date tornano libere ovunque"):
                    dialogo_annulla(v)
        elif azioni == "riattiva":  # Ed (10/12/2026): un'annullata si può riattivare per 7 giorni
            quando = pr.chiusa_il(v, CTX.tz)
            entro = quando + dt.timedelta(days=pr.GIORNI_RIATTIVA)
            st.caption(f":material/history: Annullata il {stile.data_breve(quando.date())}: puoi riattivarla fino a "
                       f"{stile.data_breve(entro.date())} alle {entro:%H:%M}.")
            if st.button("Riattiva", key=f"conferma-ri-{chiave}", icon=":material/restore:", type="primary",
                         width="stretch", help="La prenotazione torna confermata e le date si richiudono ovunque"):
                dialogo_riattiva(v)


@st.dialog("Date già occupate")
def dialogo_conferma(v: pr.Voce, occupanti: list[pr.Voce]) -> None:
    riepilogo_dialogo(v)
    st.warning(f"{nome_breve(v.alloggio)} è già prenotato in queste date: " + "; ".join(
        f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in occupanti)
        + ". Se confermi, nello stesso alloggio ci saranno due prenotazioni.")
    st.markdown("Puoi anche premere **Modifica** sulla richiesta e spostarla in un altro alloggio.")
    with st.container(horizontal=True, wrap=False, key="scelta-conferma"):
        si = st.button("Conferma lo stesso", key="conferma-forza", icon=":material/check:", width="stretch")
        if st.button("No, indietro", key="torna-conferma", width="stretch"):
            st.rerun()
    if si:
        conferma_richiesta(v, forza=True)


@st.dialog("Modifica la prenotazione", width="medium")
def dialogo_modifica(v: pr.Voce) -> None:
    """Date, alloggio e dati dell'ospite, per quando qualcosa cambia dopo (es. accordi presi in chat)."""
    k = v.evento["id"]
    dal_portale = v.origine == ORIGINE_AGRI      # date e alloggio li decide agriturismo.it
    nomi = [a["nome"] for a in CTX.alloggi]
    alloggio = st.selectbox("Alloggio", nomi, index=nomi.index(v.alloggio) if v.alloggio in nomi else 0,
                            key=f"mod-alloggio-{k}", disabled=dal_portale)
    with st.container(horizontal=True, wrap=False, key=f"azioni-mod-date-{k}", vertical_alignment="bottom"):
        arrivo = st.date_input("Arrivo", v.inizio, format="DD/MM/YYYY", key=f"mod-arrivo-{k}", disabled=dal_portale)
        quante = st.number_input("Notti", min_value=1, max_value=120, value=max(v.notti, 1), step=1,
                                 key=f"mod-notti-{k}", disabled=dal_portale)
    partenza = arrivo + dt.timedelta(days=int(quante))
    st.markdown(f'<div class="sc-dettaglio">Riparte {stile.data_lunga(partenza)}</div>', unsafe_allow_html=True)
    if dal_portale:
        st.caption("Date e alloggio di questa prenotazione li decide agriturismo.it: se cambiano, cambiali sul "
                   "portale e qui si aggiornano da soli.")
    nome = st.text_input("Nome e cognome", v.ospite, key=f"mod-nome-{k}")
    persone_prima = int(v.ospiti) if v.ospiti.strip().isdigit() else None
    with st.container(horizontal=True, wrap=False, key=f"azioni-mod-chi-{k}", vertical_alignment="bottom"):
        telefono = st.text_input("Telefono", v.telefono, key=f"mod-telefono-{k}")
        persone = st.number_input("Persone", min_value=1, max_value=40, value=persone_prima, step=1,
                                  key=f"mod-persone-{k}", placeholder="–")
    email = st.text_input("Email", v.email, key=f"mod-email-{k}")
    prezzo = st.text_input("Prezzo", v.prezzo, key=f"mod-prezzo-{k}", placeholder="es. 450 €")
    note = st.text_area("Note", v.note, key=f"mod-note-{k}", height=110)

    campi = {chiave: nuovo.strip() for chiave, prima, nuovo in (
        ("Nome", v.ospite, nome), ("Telefono", v.telefono, telefono), ("Email", v.email, email),
        ("Prezzo", v.prezzo, prezzo), ("Note", v.note, note)) if nuovo.strip() != prima.strip()}
    if persone != persone_prima:
        campi["Ospiti"] = str(persone) if persone else ""
    cambia_date = (alloggio, arrivo, partenza) != (v.alloggio, v.inizio, v.fine)
    blocca = cambia_date and v.stato == STATO_CONFERMATA          # solo le confermate chiudono le date
    prese = occupato(alloggio, arrivo, partenza, escludi=v) if blocca else []
    forza = True
    if prese:
        st.warning(f"{nome_breve(alloggio)} è già occupato in queste date: " + "; ".join(
            f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in prese))
        forza = st.checkbox("Lo so, salva lo stesso", key=f"mod-forza-{k}")
    if not nome.strip():
        st.caption(":material/info: Scrivi il nome dell'ospite.")
    with st.container(horizontal=True, wrap=False, key=f"scelta-modifica-{k}"):
        salva = st.button("Salva le modifiche", key=f"mod-salva-{k}", icon=":material/save:", type="primary",
                          width="stretch", disabled=not nome.strip() or not forza or not (campi or cambia_date))
        if st.button("Esci senza salvare", key=f"mod-esci-{k}", width="stretch"):
            st.rerun()
    if salva and prova(pr.modifica, CTX.google, v, CTX.config, alloggio=alloggio, inizio=arrivo, fine=partenza,
                       campi=campi, prima=lambda: invariata(v) and (
                           not blocca or bool(prese) or ancora_libero([alloggio], arrivo, partenza, escludi=v))):
        cambiato = dataclasses.replace(v, alloggio=alloggio, inizio=arrivo, fine=partenza, ospite=nome.strip())
        fatto(f"Modifiche salvate: {riassunto(cambiato)}.")


def riepilogo_dialogo(v: pr.Voce, dove: str = "") -> None:
    st.markdown(f'<div class="nome-ospite">{e(v.ospite or v.titolo)}</div>'
                f'<div class="sc-alloggio">{e(dove or v.alloggio)}</div>'
                f'<div class="sc-quando">{stile.periodo(v.inizio, v.fine, v.inizio.year != CTX.oggi.year)}'
                f' · {stile.notti(v.notti)}</div>', unsafe_allow_html=True)


def pulsanti_dialogo(si: str, no: str, verde: bool = False) -> bool:
    """Pulsante rosso per l'azione definitiva (verde se `verde`, es. Riattiva) e uno neutro per tornare indietro.
    True = confermato. Chiave "dialogo-no": "indietro" è già la freccia in alto della pagina."""
    with st.container(horizontal=True, wrap=False, key="scelta-dialogo"):
        conferma = st.button(si, key="conferma-dialogo" if verde else "definitivo", width="stretch")
        if st.button(no, key="dialogo-no", width="stretch"):
            st.rerun()
    return conferma


@st.dialog("Rifiutare la richiesta?")
def dialogo_rifiuta(v: pr.Voce) -> None:
    riepilogo_dialogo(v)
    st.markdown("La richiesta esce dall'elenco e resta nell'archivio. Le date sono già **libere** "
                "(una richiesta non le blocca finché non la confermi).")
    if pulsanti_dialogo("Sì, rifiuta", "No, indietro"):
        if prova(pr.rifiuta, CTX.google, v, archivio=pr.calendario_archivio(CTX.config),
                 prima=lambda: invariata(v)):
            fatto(f"Richiesta rifiutata: {riassunto(v)}.", v, False)


@st.dialog("Annullare la prenotazione?")
def dialogo_annulla(v: pr.Voce) -> None:
    riepilogo_dialogo(v)
    st.markdown("La prenotazione verrà annullata e le date torneranno **libere** sul sito e sui portali.")
    if pulsanti_dialogo("Sì, annulla", "No, tienila"):
        if prova(pr.rifiuta, CTX.google, v, annullata=True, archivio=pr.calendario_archivio(CTX.config),
                 prima=lambda: invariata(v)):
            fatto(f"Prenotazione annullata: {riassunto(v)}. Le date sono di nuovo libere.", v)


@st.dialog("Riattivare la prenotazione?")
def dialogo_riattiva(v: pr.Voce) -> None:
    riepilogo_dialogo(v)
    if occupanti := occupanti_confermati(v):
        st.error(f"Non si può riattivare: {nome_breve(v.alloggio)} nel frattempo è stato prenotato in queste date ("
                 + "; ".join(f"{o.ospite} {stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)}" for o in occupanti)
                 + "). Puoi inserirla di nuovo con «Nuova prenotazione» in un altro alloggio.")
        return
    st.markdown("La prenotazione torna **confermata** e le date si **richiudono** sul sito e sui portali.")
    if pulsanti_dialogo("Sì, riattiva", "No, indietro", verde=True):
        if prova(pr.riattiva, CTX.google, v, CTX.config,
                 prima=lambda: invariata(v) and not occupanti_confermati(v)):
            fatto(f"Prenotazione riattivata: {riassunto(v)}. Le date sono di nuovo chiuse sul sito e sui portali.",
                  v, True)


@st.dialog("Scartare la richiesta?")
def dialogo_scarta(r: pr.Voce) -> None:
    riepilogo_dialogo(r, "Richiesta YesAlps senza alloggio")
    st.markdown("La richiesta esce dall'elenco e non blocca nessuna data.")
    if pulsanti_dialogo("Sì, scarta", "No, indietro"):
        if prova(pr.scarta, CTX.google, r, prima=lambda: invariata(r)):
            per_messaggio = dataclasses.replace(r, alloggio="Port Grimaud", origine=ORIGINE_YESALPS)
            fatto(f"Richiesta scartata: {r.ospite}, {stile.data_breve(r.inizio)} → {stile.data_breve(r.fine)}.",
                  per_messaggio, False)


def scheda_da_assegnare(r: pr.Voce) -> None:
    """Richiesta YesAlps senza alloggio: si sceglie in una finestra a quali alloggi assegnarla."""
    k = r.evento["id"]
    with st.container(key=f"card-yes-{k}"):
        st.markdown(scheda_html(r, stile.etichetta("Da assegnare", "attesa"), con_alloggio=False),
                    unsafe_allow_html=True)
        contatta(r, f"yes-{k}")
        with st.container(horizontal=True, wrap=False, key=f"azioni-yes-{k}"):
            if st.button("Scegli l'alloggio", key=f"scegli-{k}", icon=":material/bed:", type="primary",
                         width="stretch"):
                dialogo_assegna(r)
            if st.button("Scarta", key=f"cancella-scarta-{k}", icon=":material/delete:", width="stretch"):
                dialogo_scarta(r)


@st.dialog("A quali alloggi la assegni?")
def dialogo_assegna(r: pr.Voce) -> None:
    k = r.evento["id"]
    riepilogo_dialogo(r, "Richiesta YesAlps senza alloggio")
    nomi = [a["nome"] for a in CTX.alloggi]
    occupati = {n: occupato(n, r.inizio, r.fine) for n in nomi}
    scelti = st.pills("Alloggi", nomi, selection_mode="multi", key=f"all-{k}", label_visibility="collapsed",
                      format_func=lambda n: (OCCUPATO if occupati[n] else LIBERO) + nome_breve(n))
    st.caption(LEGENDA_LIBERO)
    presi = [n for n in scelti if occupati[n]]
    forza = False
    if presi:
        st.warning("Già occupati in queste date: " + "; ".join(
            f"{nome_breve(n)} ({', '.join(o.ospite for o in occupati[n])})" for n in presi))
        forza = st.checkbox("Assegna lo stesso", key=f"forza-{k}")
    stato = st.segmented_control("Come la segno?", ["Da confermare", "Confermata"], default="Da confermare",
                                 key=f"stato-{k}")
    st.caption("Da confermare: le date restano libere finché non confermi. Confermata: le date si chiudono subito.")
    if st.button("Assegna", key=f"blocca-{k}", icon=":material/bed:", type="primary", width="stretch",
                 disabled=not scelti or (bool(presi) and not forza)):
        confermata = stato == "Confermata"
        alloggi = [a for a in CTX.alloggi if a["nome"] in scelti]
        if prova(pr.assegna, CTX.google, r, alloggi, confermata, prima=lambda: invariata(r) and (
                not confermata or bool(presi) or ancora_libero(scelti, r.inizio, r.fine))):
            per_messaggio = dataclasses.replace(r, alloggio=", ".join(scelti), origine=ORIGINE_YESALPS)
            fatto(f"Richiesta di {r.ospite} assegnata: {', '.join(nome_breve(n) for n in scelti)}, "
                  f"{stile.data_breve(r.inizio)} → {stile.data_breve(r.fine)} "
                  f"({'confermata: date chiuse' if confermata else 'da confermare'}).",
                  per_messaggio, True if confermata else None)


# --------------------------------------------------------------------------- #
# Pagina: Oggi
# --------------------------------------------------------------------------- #
def riquadro(colonna, titolo: str, valore, chiave: str, sotto: str = "") -> None:
    with colonna.container(key=f"card-{chiave}"):
        st.markdown(f'<div class="sopratitolo">{titolo}</div><div class="numero-grande">{valore}</div>{sotto}',
                    unsafe_allow_html=True)


def mini_elenco(righe: list[str], vuoto: str) -> str:
    if not righe:
        return f'<div class="mini-elenco"><span class="vuoto">{vuoto}</span></div>'
    return '<div class="mini-elenco">' + "".join(f"<div>{r}</div>" for r in righe) + "</div>"


def riga_arrivo(v: pr.Voce) -> str:
    quando = "Domani" if v.inizio == CTX.oggi + UN_GIORNO else stile.data_breve(v.inizio).capitalize()
    attesa = stile.etichetta("Da confermare", "attesa") if v.stato == STATO_IN_ATTESA else ""
    persone = f" · {e(ospiti_testo(v))}" if v.ospiti else ""
    return (f'<div class="riga-elenco"><div class="quando">{quando}</div>'
            f'<div><b>{e(nome_breve(v.alloggio))}</b> · {e(v.ospite or v.titolo)} '
            f'<span class="dettaglio">· {stile.notti(v.notti)}{persone}</span> {attesa}</div></div>')


def riepilogo_oggi() -> None:
    """Arrivi, partenze e alloggi occupati di oggi, poi i prossimi arrivi."""
    oggi, attive = CTX.oggi, CTX.attive
    arrivi = [v for v in attive if v.inizio == oggi]
    partenze = [v for v in attive if v.fine == oggi]
    occupati = {v.alloggio for v in attive if v.stato == STATO_CONFERMATA and v.inizio <= oggi < v.fine}
    liberi = [nome_breve(a["nome"]) for a in CTX.alloggi if a["nome"] not in occupati]
    st.subheader("Oggi")
    c1, c2, c3 = st.columns(3)
    riquadro(c1, "Arrivano oggi", len(arrivi), "arrivi",
             mini_elenco([f"<b>{e(nome_breve(v.alloggio))}</b> · {e(v.ospite)}" for v in arrivi], "Nessuno"))
    riquadro(c2, "Partono oggi", len(partenze), "partenze",
             mini_elenco([f"<b>{e(nome_breve(v.alloggio))}</b> · {e(v.ospite)}" for v in partenze], "Nessuno"))
    riquadro(c3, "Occupati stanotte", f"{len(occupati)} <small>su {len(CTX.alloggi)}</small>", "occupati",
             mini_elenco([f"Liberi: {e(', '.join(liberi))}"] if liberi else [], "Tutto pieno!"))

    st.subheader("Prossimi arrivi")
    prossimi = [v for v in attive if oggi < v.inizio <= oggi + dt.timedelta(days=14)]
    if prossimi:
        st.html('<div class="elenco-giorni">' + "".join(riga_arrivo(v) for v in prossimi) + "</div>")
    else:
        st.markdown("Nessun arrivo nelle prossime due settimane.")


# --------------------------------------------------------------------------- #
# Pagina: Richieste
# --------------------------------------------------------------------------- #
ORDINI = {"recenti": "Più recenti", "vecchie": "Più vecchie", "arrivo": "Per arrivo"}


def ordina(voci: list[pr.Voce], ordine: str) -> list[pr.Voce]:
    """Richieste per data di ricezione (le più recenti o le più vecchie prima) o per data di arrivo dell'ospite.
    Quelle senza data di ricezione vanno sempre in fondo."""
    if ordine == "arrivo":
        return sorted(voci, key=lambda v: (v.inizio, v.alloggio))
    con = sorted((v for v in voci if v.ricevuta), key=lambda v: v.ricevuta, reverse=ordine == "recenti")
    return con + sorted((v for v in voci if not v.ricevuta), key=lambda v: (v.inizio, v.alloggio))


def vista_da_gestire() -> None:
    attesa, richieste = CTX.in_attesa, CTX.richieste
    ordine = "recenti"
    if not attesa and not richieste:
        with st.container(key="card-vuoto"):
            st.markdown("### :material/task_alt: Tutto in ordine\nNessuna richiesta da decidere. Quando ne arriva "
                        "una dal sito, da agriturismo.it o da YesAlps la trovi qui.")
    else:
        st.html(stile.info("Finché non confermi, le date restano <b>libere</b> sul sito e sui portali. Arrivata "
                           "la caparra, premi <b>Conferma</b>: le date si chiudono ovunque.", "lock_open"))
        if scadute := CTX.scadute:
            n = len(scadute)
            st.html(stile.allerta(f"<b>{n} richiest{'a aspetta' if n == 1 else 'e aspettano'}</b> una risposta da "
                                  f"più di {pr.GIORNI_SCADENZA} giorni: rispondi o rifiutala"
                                  f"{'' if n == 1 else 'e'}.", "alarm"))
        ordine = st.segmented_control("Ordina per data di ricezione o di arrivo", list(ORDINI),
                                      format_func=ORDINI.get, default="recenti", key="vista_ordine_richieste",
                                      width="stretch") or "recenti"
    for v in ordina(attesa, ordine):
        scheda(v, "decidi", "attesa")
    if richieste:
        st.subheader("Da assegnare a un alloggio")
        st.caption("Chi ha scritto da YesAlps non ha scelto l'alloggio. Finché non lo scegli, nessuna data è bloccata.")
        for r in ordina(richieste, ordine):
            scheda_da_assegnare(r)
    riepilogo_oggi()


# --------------------------------------------------------------------------- #
# Pagina: Calendario
# --------------------------------------------------------------------------- #
def confermate() -> list[pr.Voce]:
    """Le prenotazioni che occupano davvero l'alloggio: solo quelle confermate (Ed, 10/12/2026: nel calendario
    le richieste da confermare non devono comparire)."""
    return [v for v in CTX.attive if v.stato == STATO_CONFERMATA]


def cambia_mese(passo: int) -> None:
    if passo == 0:
        oggi = dt.date.today()
        st.session_state["cal_mese"] = (oggi.year, oggi.month)
        return
    anno, mese = st.session_state["cal_mese"]
    indice = anno * 12 + (mese - 1) + passo
    st.session_state["cal_mese"] = (indice // 12, indice % 12 + 1)


def segmenti_mese(alloggio: str, primo: dt.date, ultimo: dt.date) -> list[tuple[int, int, pr.Voce]]:
    """Prenotazioni CONFERMATE dell'alloggio nel mese come (primo giorno, notti nel mese, voce); giorni da 0.
    Ed (10/12/2026): le richieste da confermare non compaiono nel calendario."""
    attive = [v for v in confermate() if v.alloggio == alloggio and v.inizio < ultimo and v.fine > primo]
    segmenti, giorno = [], primo
    while giorno < ultimo:
        v = next((x for x in attive if x.inizio <= giorno < x.fine), None)
        if v is None:
            giorno += UN_GIORNO
            continue
        fine = min(v.fine, ultimo)
        segmenti.append(((giorno - primo).days, (fine - giorno).days, v))
        giorno = fine
    return segmenti


def corsie_settimana(voci: list[pr.Voce], inizio: dt.date) -> dict[int, int]:
    """Riga (corsia) di ogni prenotazione nella settimana: la prima libera, così la barra resta dritta.
    Due prenotazioni attaccate non condividono la corsia, così si vede dove finisce una e inizia l'altra."""
    corsie: list[dt.date] = []          # per corsia: il giorno da cui è libera
    posto: dict[int, int] = {}
    for v in voci:
        da = max(v.inizio, inizio)
        k = next((k for k, libera in enumerate(corsie) if libera < da), len(corsie))
        if k == len(corsie):
            corsie.append(v.fine)
        else:
            corsie[k] = v.fine
        posto[id(v)] = k
    return posto


def mese_html(primo: dt.date, ultimo: dt.date, alloggio: str | None = None) -> str:
    """Il mese come il calendario del telefono: numeri grandi, oggi nel cerchio e sotto ogni giorno una barra
    per prenotazione confermata, nel colore dell'alloggio (Ed, 10/12/2026; le richieste da confermare non ci
    sono). Sul computer le barre sono più alte e portano il nome dell'alloggio, o dell'ospite nel calendario
    di un solo alloggio (`alloggio`)."""
    voci = sorted((v for v in confermate() if v.inizio < ultimo and v.fine > primo
                   and (alloggio is None or v.alloggio == alloggio)),
                  key=lambda v: (v.inizio, -v.notti, v.alloggio))
    testa = "".join(f'<div class="cm-gs{" we" if i >= 5 else ""}">{l}</div>' for i, l in enumerate("LMMGVSD"))
    settimane, inizio = [], primo - dt.timedelta(days=primo.weekday())
    while inizio < ultimo:
        fine = inizio + dt.timedelta(days=7)
        nella = [v for v in voci if v.inizio < fine and v.fine > inizio]
        posto = corsie_settimana(nella, inizio)
        n_corsie = max(posto.values(), default=-1) + 1
        celle = []
        for g in (inizio + dt.timedelta(days=i) for i in range(7)):
            if not primo <= g < ultimo:
                celle.append('<div class="cm-giorno vuoto"></div>')
                continue
            barre = []
            for k in range(n_corsie):
                v = next((x for x in nella if posto[id(x)] == k and x.inizio <= g < x.fine), None)
                if v is None:
                    barre.append('<span class="cm-barra"></span>')
                    continue
                classi = ["col"]
                if g == v.inizio:
                    classi.append("ini")
                if g + UN_GIORNO == v.fine:
                    classi.append("fin")
                etichetta = ""
                if g in (v.inizio, primo) or g.weekday() == 0:      # il nome all'inizio di ogni tratto
                    tratto = (min(v.fine, fine, ultimo) - g).days    # giorni della barra in questa riga
                    nome = (v.ospite or v.titolo) if alloggio else nome_breve(v.alloggio)
                    etichetta = (f'<em style="width: calc({tratto} * 100% - 0.5rem)">{e(nome)}</em>')
                titolo = (f"{nome_breve(v.alloggio)} · {v.ospite} · {stile.data_breve(v.inizio)} → "
                          f"{stile.data_breve(v.fine)} · {stato_leggibile(v)}")
                barre.append(f'<span class="cm-barra {" ".join(classi)}" style="--c: {colore_alloggio(v.alloggio)}; '
                             f'--t: {testo_alloggio(v.alloggio)}" '
                             f'title="{e(titolo)}">{etichetta}</span>')
            classi_giorno = " ".join(c for c in ("we" if g.weekday() >= 5 else "",
                                                 "oggi" if g == CTX.oggi else "") if c)
            celle.append(f'<div class="cm-giorno {classi_giorno}"><div class="cm-num">{g.day}</div>'
                         f'<div class="cm-barre">{"".join(barre)}</div></div>')
        settimane.append(f'<div class="cm-settimana">{"".join(celle)}</div>')
        inizio = fine
    return f'<div class="cal-mese"><div class="cm-testa">{testa}</div>{"".join(settimane)}</div>'


def griglia_tabella(giorni: list[dt.date], righe: list[tuple[str, list]]) -> pd.DataFrame:
    """Il mese per Excel: una riga per alloggio, in ogni notte occupata il nome dell'ospite."""
    dati = {}
    for nome, segmenti in righe:
        riga = [""] * len(giorni)
        for inizio, n, v in segmenti:
            for j in range(inizio, inizio + n):
                riga[j] = v.ospite + ("" if v.stato == STATO_CONFERMATA else " (da confermare)")
        dati[nome_breve(nome)] = riga
    colonne = [f"{stile.GIORNI_BREVI[g.weekday()][:2]} {g.day}" for g in giorni]
    return pd.DataFrame.from_dict(dati, orient="index", columns=colonne).reset_index(names="Alloggio")


def elenco_mese_html(voci: list[pr.Voce]) -> str:
    """Prenotazioni del mese come elenco a righe: quando, alloggio, ospite, notti e stato a semaforo."""
    righe = []
    for v in sorted(voci, key=lambda x: (x.inizio, x.alloggio)):
        stato = stile.etichetta(stato_leggibile(v), TIPO_STATO.get(v.stato, "origine"))
        righe.append(f'<div class="riga-elenco"><div class="quando">{stile.periodo(v.inizio, v.fine)}</div>'
                     f'<div><b>{e(nome_breve(v.alloggio))}</b> · {e(v.ospite or v.titolo)} '
                     f'<span class="dettaglio">· {stile.notti(v.notti)}</span> {stato}</div></div>')
    return '<div class="elenco-giorni">' + "".join(righe) + "</div>"


def navigazione_mese() -> tuple[int, int]:
    """Mese prima / mese dopo (lo stesso mese nel Calendario e nelle Camere)."""
    anno, mese = st.session_state.setdefault("cal_mese", (CTX.oggi.year, CTX.oggi.month))
    with st.container(horizontal=True, wrap=False, vertical_alignment="center", key="nav-mese"):
        st.button("Mese prima", key="mese-prima", icon=":material/chevron_left:", on_click=cambia_mese, args=(-1,),
                  help="Mese prima")
        st.markdown(f'<div class="titolo-mese">{stile.MESI[mese - 1].capitalize()} '
                    f'<span class="anno">{anno}</span></div>', unsafe_allow_html=True)
        st.button("Mese dopo", key="mese-dopo", icon=":material/chevron_right:", on_click=cambia_mese, args=(1,),
                  help="Mese dopo")
    if (anno, mese) != (CTX.oggi.year, CTX.oggi.month):
        st.button("Torna al mese di oggi", icon=":material/today:", on_click=cambia_mese, args=(0,), width="stretch")
    return anno, mese


def legenda_alloggi(nomi: list[str]) -> str:
    voci = "".join(f'<div><span class="l-col" style="--c: {colore_alloggio(n)}"></span>{e(nome_breve(n))}</div>'
                   for n in nomi)
    return f'<div class="legenda alloggi">{voci}<div><span class="l-oggi"></span>Oggi</div></div>'


def vista_calendario() -> None:
    """Calendario riepilogativo di tutti gli alloggi (Ed, 10/12/2026): solo le prenotazioni confermate, una barra
    per prenotazione nel colore dell'alloggio."""
    anno, mese = navigazione_mese()
    nome_mese = f"{stile.MESI[mese - 1]} {anno}"
    primo = dt.date(anno, mese, 1)
    giorni = [primo + dt.timedelta(days=i) for i in range(calendar.monthrange(anno, mese)[1])]
    ultimo = giorni[-1] + UN_GIORNO
    righe = [(a["nome"], segmenti_mese(a["nome"], primo, ultimo)) for a in CTX.alloggi]
    st.html(mese_html(primo, ultimo) + legenda_alloggi([a["nome"] for a in CTX.alloggi]))
    st.caption("Nel calendario solo le prenotazioni confermate; nell'elenco qui sotto anche quelle da confermare.")

    nel_mese = [v for v in CTX.attive if v.inizio < ultimo and v.fine > primo]      # confermate e da confermare
    st.subheader(f"Prenotazioni di {nome_mese}")
    elenco = tabella_prenotazioni(nel_mese, ["Alloggio", "Ospite", "Arrivo", "Partenza", "Notti", "Stato"])
    if nel_mese:
        st.html(elenco_mese_html(nel_mese))
    else:
        st.markdown("Nessuna prenotazione in questo mese.")
    documento = esporta.pdf_calendario(
        f"Calendario {nome_mese}", giorni,
        [(nome_breve(n), [(i, k, v.ospite, v.stato == STATO_CONFERMATA) for i, k, v in s]) for n, s in righe],
        elenco)
    esporta.barra(f"Calendario {nome_mese}", [("Calendario", griglia_tabella(giorni, righe)), ("Prenotazioni", elenco)],
                  chiave="calendario", pdf_pronto=documento,
                  tabelle_whatsapp=[("Prenotazioni", elenco[["Ospite", "Alloggio", "Arrivo", "Partenza", "Notti",
                                                              "Stato"]])])


# --------------------------------------------------------------------------- #
# Pagina: Nuova prenotazione
# --------------------------------------------------------------------------- #
def passo(numero: int, titolo: str) -> None:
    """Titolo di un passo del modulo, con il numero in un cerchio."""
    st.html(f'<div class="passo"><span class="passo-num">{numero}</span>{e(titolo)}</div>')


CONTATTI = ["Telefono", "WhatsApp", "Email", "Di persona", "Altro"]


def pagina_nuova() -> None:
    indietro(PAGINE["prenotazioni"], "Prenotazioni")
    stile.fascia("Nuova prenotazione", "prenotazioni")
    if not dati_pronti():
        return
    modulo_nuova("nuova", CTX.oggi)


@st.dialog("Nuova prenotazione", width="large")
def dialogo_nuova(arrivo: dt.date) -> None:
    """La mascherina del Calendario (richiesta di Ed, 9/12/2026): per le prenotazioni arrivate fuori dalle
    piattaforme (telefono, di persona…). Stesso modulo e stesso salvataggio della pagina Nuova prenotazione."""
    modulo_nuova("cal", arrivo)


def modulo_nuova(prefisso: str, arrivo_iniziale: dt.date) -> None:
    """Modulo a 4 passi per inserire una prenotazione a mano. `prefisso` tiene separati i campi della pagina
    Nuova prenotazione da quelli della mascherina del Calendario."""
    versione = st.session_state.get(f"{prefisso}_versione", 0)      # cambia dopo il salvataggio: campi vuoti

    def k(nome: str) -> str:
        return f"{prefisso}-{nome}-{versione}"

    with st.container(key="card-passo-quando"):
        passo(1, "Quando arriva?")
        with st.container(horizontal=True, wrap=False, key="azioni-quando", vertical_alignment="bottom"):
            arrivo = st.date_input("Arrivo", arrivo_iniziale, format="DD/MM/YYYY", key=k("arrivo"))
            quante = st.number_input("Notti", min_value=1, max_value=120, value=2, step=1, key=k("notti"))
        partenza = arrivo + dt.timedelta(days=int(quante))
        st.markdown(f'<div class="sc-quando">Riparte {stile.data_lunga(partenza)}</div>'
                    f'<div class="sc-dettaglio">{stile.periodo(arrivo, partenza, partenza.year != CTX.oggi.year)}'
                    f' · {stile.notti(int(quante))}</div>', unsafe_allow_html=True)

    with st.container(key="card-passo-dove"):
        passo(2, "In quale alloggio?")
        nomi = [a["nome"] for a in CTX.alloggi]
        occupati = {n: occupato(n, arrivo, partenza) for n in nomi}
        scelto = st.pills("Alloggio", nomi, key=k("alloggio"), label_visibility="collapsed",
                          format_func=lambda n: (OCCUPATO if occupati[n] else LIBERO) + nome_breve(n))
        st.caption(LEGENDA_LIBERO)
        forza = False
        if scelto and occupati[scelto]:
            st.warning(f"{nome_breve(scelto)} è già occupato in queste date: " + "; ".join(
                f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in occupati[scelto]))
            forza = st.checkbox("Lo so, inseriscila lo stesso", key=k("forza"))

    with st.container(key="card-passo-chi"):
        passo(3, "Chi arriva?")
        nome = st.text_input("Nome e cognome", key=k("nome"), placeholder="es. Mario Rossi")
        with st.container(horizontal=True, wrap=False, key="azioni-chi", vertical_alignment="bottom"):
            telefono = st.text_input("Telefono", key=k("telefono"), placeholder="facoltativo")
            persone = st.number_input("Persone", min_value=1, max_value=40, value=2, step=1, key=k("persone"))
        email = st.text_input("Email", key=k("email"), placeholder="facoltativa")
        contatto = st.pills("Come ti ha contattato?", CONTATTI, default="Telefono", key=k("contatto"))
        with st.expander("Altri dettagli (facoltativi)", icon=":material/edit_note:"):
            prezzo = st.text_input("Prezzo", key=k("prezzo"), placeholder="es. 450 €")
            note = st.text_area("Note", key=k("note"), height=90)

    with st.container(key="card-passo-stato"):
        passo(4, "È già confermata?")
        stato = st.segmented_control("Stato", ["Confermata", "Da confermare"], default="Confermata",
                                     key=k("stato"), label_visibility="collapsed", width="stretch")
        confermata = stato != "Da confermare"
        st.caption("Confermata: le date si chiudono subito ovunque (Google, sito, agriturismo.it, YesAlps). "
                   "Da confermare: le date restano libere finché non la confermi (la trovi in «Da gestire»).")

    mancano = [x for x, ok in (("l'alloggio (punto 2)", scelto), ("il nome dell'ospite (punto 3)", nome.strip()))
               if not ok]
    if mancano:
        st.caption(":material/info: Per salvare manca " + " e ".join(mancano) + ".")
    else:
        riepilogo_nuova(nome.strip(), scelto, arrivo, partenza, int(persone), confermata)
    if not st.button("Salva la prenotazione", icon=":material/save:", type="primary", width="stretch", key=k("salva")):
        return
    if not scelto:
        st.error("Scegli l'alloggio (punto 2).")
        return
    if not nome.strip():
        st.error("Scrivi il nome dell'ospite (punto 3).")
        return

    def svuota() -> None:
        st.session_state[f"{prefisso}_versione"] = versione + 1

    salva_nuova(scelto, arrivo, partenza, nome.strip(), email.strip(), telefono.strip(), int(persone),
                prezzo.strip(), note.strip(), confermata, forza, contatto or "", dopo=svuota)


def riepilogo_nuova(nome: str, alloggio: str, arrivo: dt.date, partenza: dt.date, persone: int | None,
                    confermata: bool) -> None:
    with st.container(key="card-riepilogo-nuova"):
        st.markdown(
            f'<div class="sc-testa"><div><div class="nome-ospite">{e(nome)}</div>'
            f'<div class="sc-alloggio">{e(alloggio)}</div></div><div class="sc-stato">'
            + stile.etichetta("Confermata" if confermata else "Da confermare", "confermata" if confermata else "attesa")
            + f'</div></div><div class="sc-quando">{stile.periodo(arrivo, partenza, partenza.year != CTX.oggi.year)}'
            f' · {stile.notti((partenza - arrivo).days)}</div>'
            + (f'<div class="sc-dettaglio">{persone} person{"a" if persone == 1 else "e"}</div>' if persone else ""),
            unsafe_allow_html=True)


def salva_nuova(nome_alloggio: str, arrivo: dt.date, partenza: dt.date, nome: str, email: str = "",
                telefono: str = "", persone: int | str = "", prezzo: str = "", note: str = "",
                confermata: bool = True, forza: bool = False, contatto: str = "", dopo=None) -> bool:
    """Salva una prenotazione inserita a mano (pagina, mascherina del Calendario, assistente). Controlla di
    nuovo che l'alloggio sia libero; se è confermata le date si chiudono su tutti i calendari al prossimo giro
    della sincronizzazione (lanciata subito, se possibile). `dopo` si chiama solo se il salvataggio riesce."""
    alloggio = next(a for a in CTX.alloggi if a["nome"] == nome_alloggio)

    def controlli() -> bool:      # dentro il turno di scrittura: due persone non prendono le stesse date
        try:
            occupanti = pr.libero(CTX.google, alloggio, arrivo, partenza, CTX.tz)   # aggiornato al secondo
        except Exception as errore:  # noqa: BLE001
            st.error(f"Non riesco a controllare il calendario ({errore}). Riprova tra poco.")
            return False
        if occupanti and not forza:
            st.error(f"{nome_breve(nome_alloggio)} è già occupato in quelle date: " + "; ".join(
                f"{o.ospite} ({stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)})" for o in occupanti)
                + ". Scegli un altro alloggio o altre date.")
            return False
        return True

    creato = prova(pr.nuova, CTX.google, alloggio, arrivo, partenza, nome, email, telefono, persone, prezzo, note,
                   confermata=confermata, richieste=pr.calendario_richieste(CTX.config), contatto=contatto,
                   prima=controlli)
    if not creato:
        return False
    if dopo:
        dopo()
    voce = pr.voce_da_evento(alloggio, creato, CTX.tz) if isinstance(creato, dict) else None
    fatto(f"Prenotazione salvata: {nome} – {nome_breve(nome_alloggio)}, {stile.data_breve(arrivo)} → "
          f"{stile.data_breve(partenza)} "
          f"({'confermata: date chiuse' if confermata else 'da confermare: date libere finché non la confermi'}).",
          voce, True if confermata and voce else None)
    return True


# --------------------------------------------------------------------------- #
# Pagina: Assistente (chat, anche a voce)
# --------------------------------------------------------------------------- #
def alloggi_liberi(arrivo: dt.date, partenza: dt.date) -> list[str]:
    return [a["nome"] for a in CTX.alloggi if not occupato(a["nome"], arrivo, partenza)]


def capito_md(b: dict) -> str:
    """Cosa ha capito l'assistente, in un elenco puntato."""
    righe = []
    if b.get("nome"):
        righe.append(f"- **Ospite:** {b['nome']}")
    if b.get("alloggio"):
        righe.append(f"- **Alloggio:** {nome_breve(b['alloggio'])}")
    if b.get("arrivo"):
        fine = (f" al {stile.data_breve(b['partenza'])} ({stile.notti(b['notti'])})" if b.get("partenza") else "")
        righe.append(f"- **Date:** dal {stile.data_breve(b['arrivo'])}{fine}")
    if b.get("persone"):
        righe.append(f"- **Persone:** {b['persone']}"
                     + (f" ({b['dettaglio_persone']})" if b.get("dettaglio_persone") else ""))
    for campo, nome in (("telefono", "Telefono"), ("email", "Email"), ("prezzo", "Prezzo"), ("contatto", "Contatto"),
                        ("note", "Note")):
        if b.get(campo):
            righe.append(f"- **{nome}:** {b[campo]}")
    if "confermata" in b:
        righe.append(f"- **Stato:** {'confermata' if b['confermata'] else 'da confermare'}")
    return "\n".join(righe)


def risposta_assistente(testo: str) -> str:
    """Aggiorna la bozza con il messaggio e prepara la risposta (in Markdown)."""
    stato = st.session_state["assistente"]
    if assistente.risposta_ricomincia(testo):
        stato.update(bozza={}, attesa="")
        return "Va bene, ricominciamo. Dimmi la prenotazione: nome, alloggio, date e persone."
    if not assistente.mancanti(stato["bozza"]) and assistente.risposta_si(testo):
        stato["salva"] = True
        return "Salvo la prenotazione…"
    nuovi = assistente.interpreta(testo, [a["nome"] for a in CTX.alloggi], CTX.oggi, stato.get("attesa", ""))
    if not nuovi:
        attesa, domanda = assistente.prossima_domanda(stato["bozza"])
        return ("Non ho capito. " + (domanda if domanda else "Puoi ripetere con altre parole?")
                + "\n\nPuoi dire tutto in una frase, per esempio: *«Mario Rossi, Panorama dal 24 al 27 dicembre, "
                "4 persone, telefono 333 1234567»*.")
    stato["bozza"] = assistente.unisci(stato["bozza"], nuovi)
    b = stato["bozza"]
    attesa, domanda = assistente.prossima_domanda(b)
    stato["attesa"] = attesa
    risposta = "Ho capito:\n\n" + capito_md(b)
    if attesa == "alloggio" and b.get("arrivo") and b.get("partenza"):
        liberi = alloggi_liberi(b["arrivo"], b["partenza"])
        domanda += (" Liberi in quelle date: " + ", ".join(f"**{nome_breve(n)}**" for n in liberi) + "."
                    if liberi else " In quelle date sono tutti occupati.")
    if domanda:
        return risposta + "\n\n" + domanda
    occupanti = occupato(b["alloggio"], b["arrivo"], b["partenza"])
    if occupanti:
        liberi = alloggi_liberi(b["arrivo"], b["partenza"])
        return (risposta + f"\n\n**Attenzione:** {nome_breve(b['alloggio'])} è già occupato in quelle date ("
                + "; ".join(f"{o.ospite}, {stile.data_breve(o.inizio)} → {stile.data_breve(o.fine)}" for o in occupanti)
                + "). " + ("Liberi: " + ", ".join(f"**{nome_breve(n)}**" for n in liberi) + ". Dimmi quale scelgo."
                           if liberi else "Gli altri alloggi sono occupati: cambia le date."))
    return (risposta + f"\n\n{nome_breve(b['alloggio'])} è libero. Controlla e premi **Salva e blocca le date** "
            "qui sotto (o rispondi «sì»). Per cambiare qualcosa, scrivilo (es. «4 notti», «Isotta»).")


def microfono() -> None:
    """Pulsante "Parla": dettatura con il riconoscimento vocale del browser (gratis, in italiano). Il testo
    finisce nella casella della chat e viene inviato. Dove il browser non lo permette resta il microfono
    della tastiera del telefono."""
    st.html("""
<button id="assistente-parla" class="parla" type="button">
  <span class="ico" aria-hidden="true">mic</span><span class="parla-testo">Tocca e parla</span></button>
<div id="assistente-parla-nota" class="parla-nota"></div>
<script>
(() => {
  const b = document.getElementById("assistente-parla");
  if (!b || b.dataset.pronto) return;
  b.dataset.pronto = "1";
  const nota = document.getElementById("assistente-parla-nota");
  const R = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!R) {
    b.disabled = true;
    nota.textContent = "Questo browser non ascolta: usa il microfono della tastiera del telefono.";
    return;
  }
  const scrivi = (testo) => {
    const area = document.querySelector('[data-testid="stChatInputTextArea"]');
    if (!area) return;
    Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, "value").set.call(area, testo);
    area.dispatchEvent(new Event("input", {bubbles: true}));
  };
  b.addEventListener("click", () => {
    const r = new R();
    r.lang = "it-IT"; r.interimResults = true; r.continuous = false;
    let finale = "";
    b.classList.add("ascolta"); b.querySelector(".parla-testo").textContent = "Ti ascolto…";
    nota.textContent = "";
    r.onresult = (ev) => {
      let testo = "";
      for (const ris of ev.results) testo += ris[0].transcript;
      finale = testo; scrivi(testo);
    };
    r.onerror = (ev) => {
      nota.textContent = ev.error === "not-allowed"
        ? "Il microfono non è permesso: consentilo nelle impostazioni del browser, o usa quello della tastiera."
        : "Non ho sentito bene: riprova.";
    };
    r.onend = () => {
      b.classList.remove("ascolta"); b.querySelector(".parla-testo").textContent = "Tocca e parla";
      if (finale.trim()) setTimeout(() => {
        const invia = document.querySelector('[data-testid="stChatInputSubmitButton"]');
        if (invia) invia.click();
      }, 300);
    };
    r.start();
  });
})();
</script>""", unsafe_allow_javascript=True)


def pagina_assistente() -> None:
    """Chat per creare una prenotazione con una frase, scritta o detta a voce (richiesta di Ed, 9/12/2026).
    Capisce con regole fisse (assistente.py, gratis): mostra sempre cosa ha capito e chiede quello che manca."""
    indietro(PAGINE["prenotazioni"], "Prenotazioni")
    stile.fascia("Assistente", "prenotazioni")
    if not dati_pronti():
        return
    stato = st.session_state.setdefault("assistente", {"bozza": {}, "attesa": "", "messaggi": []})
    if not stato["messaggi"]:
        stato["messaggi"].append(("assistant", (
            "Ciao! Dimmi la prenotazione in una frase, scrivendo o toccando **Tocca e parla**. Per esempio:\n\n"
            "*«Mario Rossi, Panorama dal 24 al 27 dicembre, 4 persone, telefono 333 1234567»*\n\n"
            "Ti chiedo io quello che manca, e prima di salvare ti mostro cosa ho capito.")))
    for ruolo, testo in stato["messaggi"]:
        with st.chat_message(ruolo, avatar=":material/support_agent:" if ruolo == "assistant" else ":material/person:"):
            st.markdown(testo)

    b = stato["bozza"]
    completa = not assistente.mancanti(b)
    if completa:
        confermata = b.get("confermata", True)
        riepilogo_nuova(b["nome"], b["alloggio"], b["arrivo"], b["partenza"], b.get("persone"), confermata)
        salva = st.button("Salva e blocca le date" if confermata else "Salva da confermare",   # uno sotto l'altro:
                          icon=":material/check:", key="conferma-assistente", width="stretch")  # testo mai tagliato
        if st.button("Ricomincia", icon=":material/restart_alt:", key="assistente-ricomincia", width="stretch"):
            st.session_state.pop("assistente", None)
            st.rerun()
        if salva or stato.pop("salva", False):
            note = "; ".join(x for x in (b.get("dettaglio_persone", ""), b.get("note", "")) if x)
            salva_nuova(b["alloggio"], b["arrivo"], b["partenza"], b["nome"], b.get("email", ""),
                        b.get("telefono", ""), b.get("persone") or "", b.get("prezzo", ""), note, confermata,
                        contatto=b.get("contatto") or "Telefono",
                        dopo=lambda: st.session_state.pop("assistente", None))

    microfono()
    with st.container(key="assistente-scrivi"):      # dentro un contenitore: resta qui, non sotto la barra in basso
        testo = st.chat_input("Oppure scrivi qui la prenotazione…", key="assistente-chat")
    if testo:
        stato["messaggi"].append(("user", testo))
        stato["messaggi"].append(("assistant", risposta_assistente(testo)))
        st.rerun()
    st.caption("Esempi: «Isotta dal 30 dicembre al 2 gennaio per la signora Bianchi, 2 adulti e 1 bambino» · "
               "«domani per 3 notti al Bucaneve a nome di Luca Verdi, da confermare» · «ricomincia».")


# --------------------------------------------------------------------------- #
# Pagina: Prenotazioni
# --------------------------------------------------------------------------- #
FILTRI = {"Attive": {STATO_CONFERMATA, STATO_IN_ATTESA}, "Da confermare": {STATO_IN_ATTESA},
          "Confermate": {STATO_CONFERMATA}, "Annullate": {STATO_RIFIUTATA}}   # Annullate = anche le rifiutate
QUANTE_SCHEDE = 30


def vista_tutte() -> None:
    cerca = st.text_input("Cerca", icon=":material/search:", placeholder="Nome, telefono o email…", key="el_cerca",
                          label_visibility="collapsed")
    quali = st.pills("Quali prenotazioni?", list(FILTRI), default="Attive", key="el_quali",
                     label_visibility="collapsed") or "Attive"
    tutti = "Tutti gli alloggi"
    alloggio = st.session_state.get("el_alloggio", tutti)
    passate = st.session_state.get("el_passate", False)
    attivi = [nome_breve(alloggio) if alloggio != tutti else "", "anche quelle finite" if passate else ""]
    titolo = "Altri filtri" + (" · " + ", ".join(x for x in attivi if x) if any(attivi) else "")
    with st.expander(titolo, icon=":material/filter_list:"):
        alloggio = st.selectbox("Alloggio", [tutti] + [a["nome"] for a in CTX.alloggi], key="el_alloggio")
        passate = st.toggle("Mostra anche quelle già finite (ultimo anno)", key="el_passate")

    testo = cerca.strip().lower()
    scelte = [v for v in CTX.voci if v.stato in FILTRI[quali]
              and (passate or v.fine > CTX.oggi)
              and (alloggio == tutti or v.alloggio == alloggio)
              and (not testo or testo in " ".join((v.ospite, v.titolo, v.email, v.telefono)).lower())]

    # Ed (10/12/2026): annullate e rifiutate restano nell'elenco un mese, poi solo nell'Excel (e nell'archivio)
    tutte_scelte = scelte
    scelte = [v for v in scelte if v.stato != STATO_RIFIUTATA or pr.tra_le_annullate(v, CTX.adesso, CTX.tz)]
    st.markdown(f'<div class="conteggio">{len(scelte)} prenotazion{"e" if len(scelte) == 1 else "i"}</div>',
                unsafe_allow_html=True)
    if quali == "Annullate":
        st.caption(f"Restano qui per un mese; nei primi {pr.GIORNI_RIATTIVA} giorni un'annullata si può "
                   "**riattivare**. Dopo il mese non si vedono più qui, ma restano nell'**Excel** qui sotto"
                   + (f" ({len(tutte_scelte) - len(scelte)} più vecchie)" if len(tutte_scelte) > len(scelte) else "")
                   + " e nell'archivio di Google Calendar.")
    if tutte_scelte and not scelte:
        st.caption("Nessuna nell'ultimo mese: le più vecchie sono nell'Excel qui sotto.")
    if not tutte_scelte:
        st.caption("Nessuna prenotazione con questi filtri: prova a cambiarli o a svuotare la ricerca.")
        scarica_contatti()
        return
    mostra_tutte = st.session_state.get("el_tutte", False)
    mese_prima = None
    for v in scelte if mostra_tutte else scelte[:QUANTE_SCHEDE]:
        if (v.inizio.year, v.inizio.month) != mese_prima:       # un titolo per ogni mese di arrivo
            mese_prima = (v.inizio.year, v.inizio.month)
            st.markdown(f'<div class="titolo-gruppo">{stile.MESI[v.inizio.month - 1].capitalize()} '
                        f'{v.inizio.year}</div>', unsafe_allow_html=True)
        azioni = {STATO_IN_ATTESA: "decidi", STATO_CONFERMATA: "annulla"}.get(v.stato, "")
        if pr.riattivabile(v, CTX.adesso, CTX.tz):
            azioni = "riattiva"
        scheda(v, azioni if v.fine > CTX.oggi else "", "elenco")
    if not mostra_tutte and len(scelte) > QUANTE_SCHEDE:
        if st.button(f"Mostra le altre {len(scelte) - QUANTE_SCHEDE}", icon=":material/expand_more:",
                     width="stretch"):
            st.session_state["el_tutte"] = True
            st.rerun()

    st.write("")
    sottotitolo = " - ".join(x for x in (quali, alloggio, "comprese le passate" if passate else "da oggi in poi",
                                         f"ricerca: {cerca.strip()}" if testo else "") if x)
    tabella = tabella_prenotazioni(tutte_scelte)        # nell'Excel anche le annullate di più di un mese fa
    esporta.barra("Prenotazioni Port Grimaud", [("Prenotazioni", tabella)], sottotitolo=sottotitolo, chiave="elenco",
                  tabelle_whatsapp=[("Prenotazioni", tabella[["Ospite", "Alloggio", "Arrivo", "Partenza", "Notti", "Ospiti",
                                                              "Stato", "Telefono"]])])
    scarica_contatti()


def scarica_contatti() -> None:
    """Rubrica in Excel di tutti quelli che hanno scritto per prenotare (anche rifiutate e da assegnare),
    indipendente dai filtri: nome, cognome, città, cellulare, email e la loro ultima richiesta."""
    righe = pr.contatti(CTX.voci, CTX.richieste)
    with st.container(key="card-contatti"):
        st.markdown("**Contatti degli ospiti**")
        st.caption(f"{len(righe)} person{'a' if len(righe) == 1 else 'e'} che hanno chiesto di prenotare "
                   "nell'ultimo anno: nome, cognome, città, cellulare ed email in un file Excel. "
                   "La città non la indicano né il sito né YesAlps.")
        if not righe:
            return
        tabella = pd.DataFrame(righe)
        tabella["Ultima richiesta ricevuta"] = [f"{x:%d/%m/%Y %H:%M}" if x else "" for x in
                                                tabella["Ultima richiesta ricevuta"]]
        for colonna in ("Arrivo", "Partenza"):
            tabella[colonna] = [f"{x:%d/%m/%Y}" for x in tabella[colonna]]
        st.download_button("Scarica contatti (Excel)", esporta.excel([("Contatti", tabella)]),
                           file_name=f"contatti-ospiti-{CTX.oggi:%Y%m%d}.xlsx", key="xls-contatti",
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                           on_click="ignore", icon=":material/contacts:", width="stretch")


# --------------------------------------------------------------------------- #
# Pagina: Contrassegni
# --------------------------------------------------------------------------- #
def pagina_contrassegni() -> None:
    import vista_contrassegni
    indietro(PAGINE["home"], "Home")
    stile.fascia("Contrassegni", "contrassegni")
    if CTX.config is None and not DEMO:     # senza configurazione non so dove sono i dati: meglio non scrivere
        st.error(CTX.errore or "Configurazione mancante.")
        return
    config = CTX.config or {}
    vista_contrassegni.mostra(config.get("contrassegni", {}).get("drive_id") or None,
                              config.get("generale", {}).get("credenziali_google"),
                              config.get("contrassegni", {}).get("copia_excel") or None)


# --------------------------------------------------------------------------- #
# --------------------------------------------------------------------------- #
# Struttura dell'app: le sezioni
# --------------------------------------------------------------------------- #
# Libero / occupato negli elenchi degli alloggi: icone a tinta unica, niente pallini colorati
LIBERO, OCCUPATO = ":material/check: ", ":material/block: "
LEGENDA_LIBERO = ":material/check: libero in queste date · :material/block: già occupato"
NOME_PREDEFINITO = "Paolo"      # chi usa il cruscotto; si cambia con [cruscotto] nome = "..."


@dataclass
class Sezione:
    """Una grande categoria dell'app: un blocco colorato nella home e una voce nella barra in basso.
    Per aggiungerne una basta una voce in sezioni(): `chiave` è anche il nome del suo colore in tema.py."""
    chiave: str
    nome: str
    icona: str
    pagina: st.Page
    # bollini sul blocco della home, uno sotto l'altro: (testo, "attesa" | "scaduta" | "ok")
    stato: list[tuple[str, str]] = field(default_factory=list)


SEZIONI: list[Sezione] = []


def stato_contrassegni() -> tuple[str, str] | None:
    if CTX.config is None and not DEMO:
        return None
    import vista_contrassegni
    config = CTX.config or {}
    n = vista_contrassegni.da_verificare(config.get("contrassegni", {}).get("drive_id") or None,
                                         config.get("generale", {}).get("credenziali_google"))
    if n is None:
        return None
    return (f"{n} da verificare", "attesa") if n else ("Tutto in regola", "ok")


def sezioni() -> list[Sezione]:
    n, k = CTX.da_decidere, len(CTX.scadute)
    if CTX.errore:
        stato_pren = []
    elif n or k:     # le richieste in ritardo in un bollino rosso a parte, sotto quello ambra
        stato_pren = [(f"{n} da confermare", "attesa")] + ([(f"{k} in ritardo", "scaduta")] if k else [])
    else:
        stato_pren = [("Niente da decidere", "ok")]
    contrassegni = stato_contrassegni()
    return [
        Sezione("prenotazioni", "Prenotazioni", ":material/calendar_month:", PAGINE["prenotazioni"], stato_pren),
        Sezione("contrassegni", "Contrassegni", ":material/liquor:", PAGINE["contrassegni"],
                [contrassegni] if contrassegni else []),
    ]


def pagina_home() -> None:
    tz = CTX.tz or ZoneInfo("Europe/Rome")
    adesso = dt.datetime.now(tz)
    nome = ((CTX.config or {}).get("cruscotto", {}).get("nome") or NOME_PREDEFINITO).strip()
    stile.fascia(f"<em>Benvenuto, {e(nome)}!</em>", sotto=stile.data_lunga(adesso.date(), anno=False).capitalize(),
                 logo=True)
    if CTX.errore:
        st.error(CTX.errore + " Riprova tra qualche minuto.")
    colonne = st.columns(len(SEZIONI), gap="medium")
    for colonna, sez in zip(colonne, SEZIONI):
        with colonna.container(key=f"blocco-{sez.chiave}"):
            stile.colore_sezione(sez.chiave)
            if sez.stato:
                st.html('<div class="distintivi">' + "".join(
                    f'<div class="distintivo d-{tipo}">{e(testo)}</div>' for testo, tipo in sez.stato) + "</div>")
            st.page_link(sez.pagina, label=sez.nome, icon=sez.icona, width="stretch")
    if not CTX.errore:
        stato_sincronizzazione()
    dimentica_telefono()


def gruppi_alloggi() -> list[tuple[str, list[str]]]:
    """Appartamenti e camere (dal nome), poi gli eventuali altri alloggi."""
    nomi = [a["nome"] for a in CTX.alloggi]
    appartamenti = [n for n in nomi if n.startswith("Appartamento ")]
    camere = [n for n in nomi if n.startswith("Camera ")]
    altri = [n for n in nomi if n not in appartamenti + camere]
    return [(titolo, elenco) for titolo, elenco in (("Appartamenti", appartamenti), ("Camere", camere),
                                                    ("Altri alloggi", altri)) if elenco]


def stato_oggi(alloggio: str) -> str:
    """"occupato fino al …" / "libero · prossimo arrivo …" (solo prenotazioni confermate)."""
    sue = sorted((v for v in confermate() if v.alloggio == alloggio and v.fine > CTX.oggi), key=lambda v: v.inizio)
    if sue and sue[0].inizio <= CTX.oggi:
        return f"occupato fino al {stile.data_breve(sue[0].fine)}"
    if sue:
        return f"libero · prossimo arrivo {stile.data_breve(sue[0].inizio)}"
    return "libero"


def apri_camera(nome: str | None) -> None:
    if nome:
        st.session_state["camera_scelta"] = nome
    else:
        st.session_state.pop("camera_scelta", None)


def vista_camere() -> None:
    """Ed (10/12/2026): l'elenco di appartamenti e camere, ognuno col suo colore; toccandone uno si apre il suo
    calendario."""
    nomi = [a["nome"] for a in CTX.alloggi]
    scelta = st.session_state.get("camera_scelta")
    if scelta in nomi:
        vista_camera(scelta)
        return
    for titolo, elenco in gruppi_alloggi():
        st.html(f'<div class="camere-gruppo">{e(titolo)}</div>')
        for nome in elenco:
            i = nomi.index(nome)
            st.html(f"<style>.st-key-camera-{i} {{ --c: {colore_alloggio(nome)}; }}</style>")
            with st.container(key=f"camera-{i}"):
                st.button(f"**{nome_breve(nome)}** — {stato_oggi(nome)}", key=f"apri-camera-{i}", width="stretch",
                          icon=":material/calendar_month:", on_click=apri_camera, args=(nome,))


def vista_camera(nome: str) -> None:
    """Il calendario di un solo alloggio, con il nome dell'ospite nelle barre e le sue prenotazioni del mese."""
    # Ed (10/12/2026): per tornare all'elenco un «← Indietro» come il «← Home» in alto
    with st.container(key="indietro-camera"):
        st.button("Indietro", icon=":material/arrow_back:", key="torna-camere", on_click=apri_camera, args=(None,))
    tipo = "Appartamento" if nome.startswith("Appartamento ") else "Camera" if nome.startswith("Camera ") else ""
    st.html(f'<div class="titolo-camera" style="--c: {colore_alloggio(nome)}"><span></span>'
            f'{e(nome_breve(nome))}</div>' + (f'<div class="dettaglio">{tipo} · {e(stato_oggi(nome))}</div>'
                                               if tipo else ""))
    anno, mese = navigazione_mese()
    nome_mese = f"{stile.MESI[mese - 1]} {anno}"
    primo = dt.date(anno, mese, 1)
    giorni = [primo + dt.timedelta(days=i) for i in range(calendar.monthrange(anno, mese)[1])]
    ultimo = giorni[-1] + UN_GIORNO
    st.html(mese_html(primo, ultimo, alloggio=nome) + '<div class="legenda"><span class="l-col" style="--c: '
            f'{colore_alloggio(nome)}"></span>Prenotazione confermata<span class="l-oggi"></span>Oggi</div>')
    st.caption("Nel calendario solo le prenotazioni confermate; nell'elenco qui sotto anche quelle da confermare.")
    nel_mese = [v for v in CTX.attive if v.alloggio == nome and v.inizio < ultimo and v.fine > primo]
    st.subheader(f"{nome_breve(nome)} · {nome_mese}")
    elenco = tabella_prenotazioni(nel_mese, ["Ospite", "Arrivo", "Partenza", "Notti", "Ospiti", "Stato", "Telefono"])
    if nel_mese:
        st.html(elenco_mese_html(nel_mese))
    else:
        st.markdown("Nessuna prenotazione in questo mese.")
    righe = [(nome, segmenti_mese(nome, primo, ultimo))]
    documento = esporta.pdf_calendario(
        f"{nome_breve(nome)} – {nome_mese}", giorni,
        [(nome_breve(n), [(i, k, v.ospite, True) for i, k, v in s]) for n, s in righe], elenco)
    esporta.barra(f"{nome_breve(nome)} – {nome_mese}", [("Calendario", griglia_tabella(giorni, righe)),
                                                       ("Prenotazioni", elenco)],
                  chiave="camera", pdf_pronto=documento,
                  tabelle_whatsapp=[("Prenotazioni", elenco[["Ospite", "Arrivo", "Partenza", "Notti"]])])


# Ed (10/12/2026): Camere tra Calendario e Tutte
VISTE_PRENOTAZIONI = {"gestire": vista_da_gestire, "calendario": vista_calendario, "camere": vista_camere,
                      "tutte": vista_tutte}


def riga_nuova(vista: str) -> None:
    """In cima a ogni vista delle Prenotazioni: "Nuova prenotazione" e, accanto, l'assistente vocale con il solo
    simbolo del microfono (Ed, 9/12/2026; la scritta è nascosta dal CSS ma resta per i lettori di schermo).
    Nel Calendario "Nuova prenotazione" apre la mascherina, nelle altre viste la pagina."""
    with st.container(horizontal=True, wrap=False, vertical_alignment="center", key="riga-cal-nuova"):
        with st.container(key="azione-principale"):
            if vista != "calendario":
                st.page_link(PAGINE["nuova"], label="Nuova prenotazione", icon=":material/add:", width="stretch")
            elif st.button("Nuova prenotazione", icon=":material/add:", key="cal-nuova", width="stretch"):
                anno, mese = st.session_state.get("cal_mese", (CTX.oggi.year, CTX.oggi.month))
                primo_mese = dt.date(anno, mese, 1)
                dialogo_nuova(primo_mese if primo_mese > CTX.oggi else CTX.oggi)
        if st.button("Assistente vocale", icon=":material/mic:", key="cal-assistente",
                     help="Assistente vocale: dimmi la prenotazione a voce o per iscritto"):
            st.switch_page(PAGINE["assistente"])


def indietro(pagina: st.Page, testo: str = "Indietro") -> None:
    """Freccia per tornare alla pagina precedente, in alto a sinistra in ogni pagina interna. Verso la Home
    (Ed, 10/12/2026) al posto della freccia c'è la casetta della Home."""
    if pagina is PAGINE["home"]:
        with st.container(key="casa-home"):
            st.page_link(pagina, label="Home", icon=":material/home:", help="Torna alla Home")
        return
    with st.container(key="indietro"):
        st.page_link(pagina, label=testo, icon=":material/arrow_back:")


def pagina_prenotazioni() -> None:
    indietro(PAGINE["home"], "Home")
    stile.fascia("Prenotazioni", "prenotazioni")
    if not dati_pronti():
        return
    n = CTX.da_decidere
    nomi = {"gestire": f"Da gestire · {n}" if n else "Da gestire", "calendario": "Calendario", "camere": "Camere",
            "tutte": "Tutte"}
    st.session_state.setdefault("vista_prenotazioni", "gestire")
    vista = st.segmented_control("Cosa vuoi vedere", list(VISTE_PRENOTAZIONI), format_func=nomi.get,
                                 key="vista_prenotazioni", label_visibility="collapsed", width="stretch",
                                 on_change=apri_camera, args=(None,)) or "gestire"
    # Ed (10/12/2026): rientrando in Camere si vede sempre l'elenco, non l'ultima camera aperta
    if vista != "camere":
        st.session_state.pop("camera_scelta", None)
    riga_nuova(vista)
    VISTE_PRENOTAZIONI[vista]()
    st.write("")
    if st.button("Aggiorna i dati", icon=":material/refresh:"):
        leggi_calendari.clear()
        ultima_sincronizzazione.clear()
        st.rerun()


def barra_sezioni() -> None:
    """Barra fissa in basso: Home più una voce per sezione (si allunga da sola con nuove sezioni)."""
    with st.container(key="barra-sezioni"):
        voci = [(PAGINE["home"], "Home", ":material/home:")] + [(z.pagina, z.nome, z.icona) for z in SEZIONI]
        for colonna, (pagina, nome, icona) in zip(st.columns(len(voci)), voci):
            colonna.page_link(pagina, label=nome, icon=icona, width="stretch")


def registra_iscrizione() -> None:
    """L'app installabile (docs/app) passa l'iscrizione alle notifiche del telefono in ?iscrizione=...:
    dopo la password la salvo nel file dei dati su Drive, dove la legge la sincronizzazione."""
    testo = st.query_params.get("iscrizione")
    if not testo:
        return
    del st.query_params["iscrizione"]
    import contrassegni
    import notifiche
    config = CTX.config or {}
    id_drive = config.get("contrassegni", {}).get("drive_id")
    if CTX.config is None and not DEMO:
        return
    try:
        iscrizione = notifiche.leggi_iscrizione(testo)
        archivio = (contrassegni.ArchivioDrive(id_drive, config.get("generale", {}).get("credenziali_google"))
                    if id_drive else contrassegni.Archivio())
        with contrassegni.SCRITTURA:      # un salvataggio alla volta sul file dei dati (più persone insieme)
            dati = archivio.carica()
            nuova = notifiche.aggiungi_iscrizione(dati, iscrizione, dt.datetime.now().isoformat(timespec="minutes"))
            if nuova:
                archivio.salva(dati)
        if nuova:
            st.toast(f"Notifiche attivate su {questo_dispositivo()}. Il primo avviso arriva entro una ventina "
                     "di minuti.", icon=":material/notifications_active:")
    except Exception as errore:  # noqa: BLE001
        st.toast(f"Non sono riuscito ad attivare le notifiche ({type(errore).__name__}).", icon=":material/error:")


def consegna_gettone() -> None:
    """Dopo l'accesso dall'app con "Ricordami": passo all'app un gettone nuovo (una volta per sessione)."""
    password = os.environ.get("CRUSCOTTO_PASSWORD", "")
    if not (st.session_state.pop("ricordami", False) and st.session_state.get("da_app") and password):
        return
    with st.container(key="gettone"):
        st.html(accesso.script_consegna(accesso.crea_gettone(password)), unsafe_allow_javascript=True)


def dimentica_telefono() -> None:
    """In fondo alla Home, solo nell'app: smette di ricordare la password su questo telefono (o computer)."""
    if not st.session_state.get("da_app") or senza_password():
        return
    if st.button(f"Esci e non ricordarmi su {questo_dispositivo()}", icon=":material/logout:", type="tertiary",
                 key="dimentica-telefono"):
        st.session_state["entrato"] = False
        st.session_state["dimentica"] = True
        st.rerun()


def main() -> None:
    global CTX
    controlla_password()
    consegna_gettone()
    CTX = prepara()
    registra_iscrizione()
    PAGINE.update(
        home=st.Page(pagina_home, title="Home", icon=":material/home:", default=True),
        prenotazioni=st.Page(pagina_prenotazioni, title="Prenotazioni", icon=":material/calendar_month:",
                             url_path="prenotazioni"),
        nuova=st.Page(pagina_nuova, title="Nuova prenotazione", icon=":material/add:", url_path="nuova"),
        assistente=st.Page(pagina_assistente, title="Assistente", icon=":material/mic:", url_path="assistente"),
        contrassegni=st.Page(pagina_contrassegni, title="Contrassegni", icon=":material/liquor:",
                             url_path="contrassegni"),
    )
    pagina = st.navigation(list(PAGINE.values()), position="hidden")
    if pagina is not PAGINE["prenotazioni"]:     # uscendo dalle Prenotazioni, Camere riparte dall'elenco
        st.session_state.pop("camera_scelta", None)
    SEZIONI[:] = sezioni()
    notifiche_iniziali()
    mostra_avviso()
    barra_sezioni()
    pagina.run()


main()
