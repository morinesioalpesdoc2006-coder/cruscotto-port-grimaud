"""
Aspetto del cruscotto, ispirato a www.alpesdoc.com: crema, marrone e oliva, titoli in Playfair Display,
logo con la croce occitana. Pensato per una lettura comoda: testo grande, pulsanti alti, contrasto forte.
Colori e font sono definiti una sola volta in tema.py: qui diventano variabili CSS (--marrone, --verde, ...)
e ogni regola usa quelle, mai un colore scritto a mano.
"""
from __future__ import annotations

import base64
import datetime as dt
import html
from pathlib import Path

import streamlit as st

import tema

STATIC = Path(__file__).with_name("static")
LOGO = STATIC / "logo.png"
FAVICON = STATIC / "favicon.png"

T = tema.COLORI
# Ogni colore del tema diventa una variabile CSS: --marrone, --prenotazioni, --verde-chiaro, ...
VARIABILI = "".join(f"--{nome.replace('_', '-')}: {valore}; " for nome, valore in T.items())

GIORNI = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
GIORNI_BREVI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre",
        "ottobre", "novembre", "dicembre"]

CSS = f"""
<style>
:root {{ {VARIABILI} --font-titoli: "{tema.FONT_TITOLI}", Georgia, serif; --font-testo: "{tema.FONT_TESTO}", system-ui, sans-serif; }}

/* Pagina: pensata prima di tutto per il telefono; in basso lo spazio per la barra delle sezioni */
.block-container {{ max-width: 1180px; padding-top: 1.2rem; padding-bottom: 8rem; }}
header[data-testid="stHeader"] {{ background: transparent; height: 2.4rem; }}
h1, h2, h3 {{ color: var(--marrone); font-family: var(--font-titoli); }}
h1 {{ font-size: 2.3rem !important; }}

/* Pulsanti alti e facili da premere */
.stButton button, .stDownloadButton button, .stLinkButton a, .stFormSubmitButton button,
.stPageLink a {{ min-height: 3.2rem; font-weight: 600; font-size: 1.05rem; }}
.stButton button[kind="secondary"], .stDownloadButton button[kind="secondary"], .stLinkButton a[kind="secondary"] {{
  background: var(--bianco); border: 2px solid var(--sabbia); color: var(--marrone); }}
.stButton button[kind="secondary"]:hover, .stDownloadButton button:hover, .stLinkButton a:hover {{
  border-color: var(--prenotazioni); color: var(--prenotazioni); }}
.stPageLink a {{ background: var(--bianco); border: 2px solid var(--sabbia); border-radius: 0.8rem; padding: 0.4rem 1rem; }}
.stPageLink a:hover {{ border-color: var(--prenotazioni); }}

/* Semaforo sui pulsanti: contenitori con chiave "conferma-..." (verde) e "cancella-..." (rosso) */
[class*="st-key-conferma"] button {{ background: var(--verde) !important; border: 2px solid var(--verde) !important;
  color: var(--bianco) !important; }}
[class*="st-key-cancella"] button {{ background: var(--rosso) !important; border: 2px solid var(--rosso) !important;
  color: var(--bianco) !important; }}
/* Modifica, sempre tra Conferma e Rifiuta (o Annulla): ocra con scritta bianca come gli altri due */
[class*="st-key-modifica"] button {{ background: var(--ocra) !important; border: 2px solid var(--ocra) !important;
  color: var(--bianco) !important; }}
[class*="st-key-conferma"] button:hover, [class*="st-key-cancella"] button:hover,
[class*="st-key-modifica"] button:hover {{ filter: brightness(1.12); }}
[class*="st-key-conferma"] button *, [class*="st-key-cancella"] button *,
[class*="st-key-modifica"] button * {{ color: inherit !important; }}
/* Telefono: schede meno imbottite; i tre pulsanti Conferma · Modifica · Rifiuta (e Scegli l'alloggio ·
   Scarta) stanno affiancati con l'icona sopra la scritta, così la scritta non viene tagliata */
@media (max-width: 640px) {{
  [class*="st-key-card"] {{ padding: 1.1rem 1rem 1.2rem 1rem !important; }}
  [class*="st-key-azioni-decidi-"], [class*="st-key-azioni-annulla-"] {{ gap: 0.5rem !important; }}
  [class*="st-key-azioni-decidi-"] button, [class*="st-key-azioni-yes-"] button {{ padding: 0.35rem 0.3rem; }}
  [class*="st-key-azioni-decidi-"] button span:has(> span > [data-testid="stIconMaterial"]),
  [class*="st-key-azioni-yes-"] button span:has(> span > [data-testid="stIconMaterial"]) {{
    flex-direction: column; gap: 0.05rem; }}
  /* Data d'arrivo e telefono interi: più larghi del numero accanto (notti, persone) */
  [class*="st-key-azioni-mod-date-"] > :first-child, [class*="st-key-azioni-mod-chi-"] > :first-child,
  .st-key-azioni-quando > :first-child {{ flex-grow: 1.6; }}
  [data-testid="stDialog"] [role="dialog"] > * {{ padding-left: 1rem; padding-right: 1rem; }}
}}
/* Pulsanti affiancati della stessa larghezza (schede e finestre di conferma) */
[class*="st-key-azioni-"] > *, [class*="st-key-scelta-"] > * {{ flex: 1 1 0; min-width: 0; }}
/* Azione definitiva nelle finestre di conferma (Sì, rifiuta / annulla / scarta): rosso pieno */
[class*="st-key-definitivo"] button {{ background: var(--rosso) !important; border: 2px solid var(--rosso) !important;
  color: var(--bianco) !important; }}
[class*="st-key-definitivo"] button * {{ color: inherit !important; }}

/* Etichette dei campi ben visibili */
[data-testid="stWidgetLabel"] p {{ font-weight: 600; font-size: 1.05rem; }}

/* Freccia "Indietro" in alto: un collegamento semplice, non un pulsante grande */
.st-key-indietro .stPageLink a {{ min-height: 2.4rem; border: none; background: transparent; padding: 0.2rem 0.1rem;
  width: auto; }}
.st-key-indietro .stPageLink a p, .st-key-indietro .stPageLink a [data-testid="stIconMaterial"] {{
  color: var(--prenotazioni); font-weight: 700; font-size: 1.1rem; }}
.st-key-indietro {{ margin-bottom: -0.6rem; }}
/* Verso la Home (Ed, 10/12/2026): casetta grande + "Home", stesso colore della freccia, zona da toccare ampia */
.st-key-casa-home .stPageLink a {{ min-height: 3rem; border: none; background: transparent; padding: 0.2rem 0.6rem 0.2rem 0;
  width: auto; gap: 0.45rem; align-items: center; }}
.st-key-casa-home .stPageLink a p {{ color: var(--prenotazioni); font-weight: 700; font-size: 1.15rem; }}
.st-key-casa-home .stPageLink a [data-testid="stIconMaterial"] {{ color: var(--prenotazioni); font-size: 1.9rem; }}
.st-key-casa-home .stPageLink a:hover p {{ text-decoration: underline; }}
.st-key-casa-home {{ margin-bottom: -0.6rem; }}
/* Lo stesso «← Indietro» come pulsante (dal calendario di una camera all'elenco delle camere; nei Contrassegni
   da Registra / Modifica / Rimanenza iniziale ai registri): contenitori con chiave "indietro-…" */
[class*="st-key-indietro-"] .stButton button[kind="secondary"] {{ min-height: 2.4rem; border: none;
  background: transparent; padding: 0.2rem 0.1rem; width: auto; box-shadow: none; }}
[class*="st-key-indietro-"] .stButton button p,
[class*="st-key-indietro-"] .stButton button [data-testid="stIconMaterial"] {{
  color: var(--prenotazioni); font-weight: 700; font-size: 1.1rem; }}
[class*="st-key-indietro-"] .stButton button:hover p {{ text-decoration: underline; }}

/* Fascia in alto di ogni sezione e saluto della home */
.fascia {{ background: var(--marrone); color: var(--crema); border-radius: 1.3rem; padding: 1.4rem 1.4rem;
  display: flex; align-items: center; justify-content: space-between; gap: 1rem; margin-bottom: 0.4rem; }}
.fascia h1 {{ color: var(--crema) !important; margin: 0; padding: 0; font-size: 2.1rem !important; line-height: 1.15; }}
.fascia .sotto {{ color: var(--oro); font-size: 1.05rem; margin-top: 0.25rem; }}
.fascia img {{ flex-shrink: 0; }}
.fascia.f-prenotazioni {{ background: var(--prenotazioni); }}
.fascia.f-contrassegni {{ background: var(--contrassegni); }}
.fascia.f-contrassegni .sotto {{ color: var(--bianco); }}

/* Home: le sezioni come grandi blocchi colorati (tutto il blocco si tocca) */
[class*="st-key-blocco-"] {{ position: relative; gap: 0; }}
[class*="st-key-blocco-"] .stPageLink a {{ min-height: 11.5rem; border: 0; border-radius: 1.4rem; padding: 1.6rem 1.7rem;
  display: flex; flex-direction: column; align-items: flex-start; justify-content: space-between; gap: 1rem; }}
[class*="st-key-blocco-"] .stPageLink a p {{ font-family: var(--font-titoli); font-size: 2.1rem; font-weight: 700;
  color: var(--bianco) !important; line-height: 1.1; }}
[class*="st-key-blocco-"] .stPageLink a span:has(> [data-testid="stIconMaterial"]) {{ width: auto; height: auto; }}
[class*="st-key-blocco-"] .stPageLink a [data-testid="stIconMaterial"] {{ font-size: 3.4rem; color: var(--oro);
  width: 1em; height: 1em; line-height: 1; display: block; }}

/* Viste di una sezione (Da gestire / Calendario / Tutte): sempre su una riga, anche sul telefono */
[class*="st-key-vista_"] [role="radiogroup"] , [class*="st-key-nuova-stato"] [role="radiogroup"] {{ flex-wrap: nowrap !important; width: 100%; }}
[class*="st-key-vista_"] [role="radiogroup"] button , [class*="st-key-nuova-stato"] [role="radiogroup"] button {{ flex: 1 1 auto; min-width: 0; padding: 0.3rem 0.5rem; }}
[class*="st-key-vista_"] [role="radiogroup"] button p , [class*="st-key-nuova-stato"] [role="radiogroup"] button p {{ white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
/* Ordine delle richieste: tre scelte su una riga anche a 375 px, senza puntini */
.st-key-vista_ordine_richieste [role="radiogroup"] button {{ padding: 0.3rem 0.3rem; }}

/* Azione principale di una sezione (es. Nuova prenotazione) */
.st-key-azione-principale .stPageLink a {{ background: var(--prenotazioni); border-color: var(--prenotazioni);
  justify-content: center; }}
.st-key-azione-principale .stPageLink a p, .st-key-azione-principale .stPageLink a span {{ color: var(--bianco) !important;
  font-size: 1.1rem; }}
.st-key-azione-principale .stButton button {{ background: var(--prenotazioni) !important;
  border: 2px solid var(--prenotazioni) !important; border-radius: 0.8rem; }}
.st-key-azione-principale .stButton button * {{ color: var(--bianco) !important; font-size: 1.1rem; }}
/* Calendario: "Nuova prenotazione" larga e, accanto, l'assistente vocale con il solo microfono */
.st-key-riga-cal-nuova {{ gap: 0.6rem; }}
.st-key-riga-cal-nuova > .st-key-azione-principale {{ flex: 1 1 auto; min-width: 0; }}
.st-key-cal-assistente {{ flex: 0 0 auto; }}
.st-key-cal-assistente button {{ width: 3.6rem; min-width: 3.6rem; padding: 0 !important; border-radius: 0.8rem;
  border-color: var(--prenotazioni) !important; }}
.st-key-cal-assistente button p {{ display: none; }}
.st-key-cal-assistente button [data-testid="stIconMaterial"] {{ font-size: 1.9rem; color: var(--prenotazioni);
  margin: 0; }}
[class*="st-key-blocco-"] .stPageLink a:hover {{ filter: brightness(1.08); }}
/* Bollini in alto a destra, uno sotto l'altro (es. "4 da confermare" e, in rosso, "1 in ritardo") */
.distintivi {{ position: absolute; top: 1.6rem; right: 1.6rem; z-index: 2; pointer-events: none;
  display: flex; flex-direction: column; align-items: flex-end; gap: 0.4rem; }}
.distintivo {{ border-radius: 999px; padding: 0.4rem 0.9rem; font-weight: 600; font-size: 1.05rem; }}
/* Riquadri stretti (tablet, finestra piccola): distintivo più piccolo, non tocca l'icona */
@media (min-width: 641px) and (max-width: 960px) {{
  .distintivi {{ top: 1.3rem; right: 1.3rem; }}
  .distintivo {{ font-size: 0.88rem; padding: 0.3rem 0.7rem; }}
  [class*="st-key-blocco-"] .stPageLink a [data-testid="stIconMaterial"] {{ font-size: 2.8rem; }}
}}
.distintivo.d-attesa {{ background: var(--ambra-chiaro); color: var(--ambra-scuro); }}
.distintivo.d-scaduta {{ background: var(--rosso-chiaro); color: var(--rosso-scuro); }}
.distintivo.d-ok {{ background: var(--crema); color: var(--marrone); }}

.st-key-gettone, .st-key-contr-in-cima {{ display: none !important; }}
/* Barra delle sezioni, fissa in basso (come nelle app delle banche) */
.st-key-barra-sezioni {{ position: fixed; left: 0; right: 0; bottom: 0; z-index: 990; background: var(--bianco);
  border-top: 1px solid var(--pietra); padding: 0.35rem 0.6rem 0.9rem; }}
.st-key-barra-sezioni [data-testid="stHorizontalBlock"] {{ flex-wrap: nowrap !important; gap: 0.3rem; max-width: 640px;
  margin: 0 auto; }}
.st-key-barra-sezioni [data-testid="stColumn"] {{ min-width: 0 !important; width: auto !important; flex: 1 1 0 !important; }}
.st-key-barra-sezioni .stPageLink a {{ border: 0; background: transparent; flex-direction: column; gap: 0.1rem;
  min-height: 3.6rem; padding: 0.3rem 0; justify-content: center; }}
.st-key-barra-sezioni .stPageLink a p {{ font-size: 0.85rem; color: var(--terra); }}
.st-key-barra-sezioni .stPageLink a [data-testid="stIconMaterial"] {{ font-size: 1.8rem; color: var(--terra); }}
.st-key-barra-sezioni .stPageLink a[aria-current="page"] p,
.st-key-barra-sezioni .stPageLink a[aria-current="page"] [data-testid="stIconMaterial"] {{ color: var(--marrone);
  font-weight: 700; }}

/* Didascalie leggibili (non grigio chiaro) */
[data-testid="stCaptionContainer"], [data-testid="stCaptionContainer"] p {{ color: var(--terra) !important;
  font-size: 1rem; }}
/* Nota informativa in evidenza (es. "Finché non decidi, le date restano bloccate") */
.info {{ display: flex; align-items: flex-start; gap: 0.6rem; background: var(--ambra-chiaro);
  border: 1px solid var(--ambra); border-radius: 0.8rem; padding: 0.75rem 1rem; font-size: 1.05rem;
  font-weight: 500; color: var(--ambra-scuro); line-height: 1.4; }}
.info .ico {{ font-size: 1.35rem; color: var(--ambra-scuro); flex-shrink: 0; }}
/* Avviso urgente (es. richieste che aspettano una risposta da più di 7 giorni) */
.info.allerta {{ background: var(--rosso-chiaro); border: 2px solid var(--rosso); color: var(--rosso-scuro); }}
.info.allerta .ico {{ color: var(--rosso-scuro); }}

/* Schede (riquadri) */
[class*="st-key-card"] {{ background: var(--bianco); border: 1px solid var(--pietra); border-radius: 1rem;
  padding: 1.3rem 1.5rem 1.4rem 1.5rem; }}
[class*="st-key-card"] [class*="st-key-azioni-"] {{ margin-top: 0.7rem; }}
[class*="st-key-avviso"] {{ background: var(--ambra-chiaro); border: 2px solid var(--ambra); border-radius: 1rem;
  padding: 1.1rem 1.3rem; }}
[class*="st-key-avviso"] * {{ color: var(--ambra-scuro); }}
[class*="st-key-fatto"] {{ background: var(--verde-chiaro); border: 2px solid var(--verde); border-radius: 1rem;
  padding: 1.1rem 1.3rem; }}
[class*="st-key-barra-"]:not(.st-key-barra-sezioni) {{ background: var(--crema-chiara); border: 1px dashed var(--sabbia);
  border-radius: 1rem; padding: 0.8rem 1rem; }}

/* Linguette più grandi (Contrassegni) */
.stTabs [data-baseweb="tab"] {{ font-size: 1.08rem; padding: 0.7rem 1rem; }}
.stTabs [data-baseweb="tab"] p {{ font-size: 1.08rem; font-weight: 600; }}

/* Pulsante WhatsApp (HTML) con lo stesso aspetto degli altri */
.pulsante-whatsapp {{ width: 100%; min-height: 3.2rem; border-radius: 0.6rem; border: 2px solid var(--whatsapp);
  background: var(--whatsapp); color: var(--whatsapp-scuro); font: inherit; font-weight: 700; font-size: 1.05rem;
  cursor: pointer; }}
.pulsante-whatsapp:hover {{ filter: brightness(0.95); }}

/* Etichette di stato: semaforo */
.etichetta {{ display: inline-block; padding: 0.15rem 0.7rem; border-radius: 999px; font-size: 0.9rem;
  font-weight: 600; margin-right: 0.35rem; border: 1px solid transparent; }}
.e-confermata {{ background: var(--verde-chiaro); color: var(--verde-scuro); border-color: var(--verde); }}
.e-attesa {{ background: var(--ambra-chiaro); color: var(--ambra-scuro); border-color: var(--ambra); }}
.e-rifiutata {{ background: var(--rosso-chiaro); color: var(--rosso-scuro); border-color: var(--rosso); }}
.e-origine {{ background: var(--crema); color: var(--terra); border-color: var(--pietra); }}
.riga-info {{ font-size: 1.05rem; line-height: 1.7; margin: 0.15rem 0; }}
.riga-info a {{ color: var(--prenotazioni); font-weight: 600; }}
/* Icone a tinta unica (Material Symbols, lo stesso carattere delle icone di Streamlit) */
.ico {{ font-family: "Material Symbols Rounded"; font-weight: 400; font-style: normal; font-size: 1.25em;
  line-height: 1; vertical-align: -0.22em; margin-right: 0.3rem; color: var(--terra); display: inline-block;
  font-feature-settings: "liga"; -webkit-font-smoothing: antialiased; user-select: none; }}
.pulsante-whatsapp .ico {{ color: inherit; }}
/* Scheda di una prenotazione: da dove arriva, stato e gestione (ricevuta il, da gestire entro), chi e dove,
   poi i dati della prenotazione */
.nome-ospite {{ font-family: var(--font-testo); font-size: 1.3rem; font-weight: 700; color: var(--marrone);
  line-height: 1.25; }}
/* Intestazione. Telefono: provenienza, stato con ricevuta e scadenza, poi chi e dove (tutto in colonna).
   Computer: provenienza e chi a sinistra; stato, ricevuta e scadenza in alto a destra. */
.sc-intesta {{ display: grid; grid-template-columns: minmax(0, 1fr); grid-template-areas: "origine" "stato" "chi";
  gap: 0.55rem; align-items: start; }}
.sc-intesta > .sc-origine {{ grid-area: origine; justify-self: start; }}
.sc-intesta > .sc-stato {{ grid-area: stato; display: flex; flex-direction: column; align-items: flex-start;
  gap: 0.35rem; min-width: 0; }}
.sc-intesta > .sc-chi {{ grid-area: chi; min-width: 0; }}
@media (min-width: 641px) {{
  .sc-intesta {{ grid-template-columns: minmax(0, 1fr) auto; grid-template-rows: auto 1fr;
    grid-template-areas: "origine stato" "chi stato"; column-gap: 1.5rem; row-gap: 0.6rem; }}
  .sc-intesta > .sc-stato {{ align-items: flex-end; text-align: right; max-width: 26rem; }}
}}
.sc-testa {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 0.6rem; }}
.sc-testa > div:first-child {{ min-width: 0; }}
.sc-stato {{ flex-shrink: 0; }}
.sc-stato .etichetta {{ margin-right: 0; }}
/* Provenienza: un colore del sito per ogni canale (non il semaforo, che resta per gli stati) */
.sc-origine {{ display: inline-flex; align-items: center; gap: 0.35rem; max-width: 100%; border-radius: 999px;
  padding: 0.3rem 0.85rem 0.3rem 0.7rem; font-weight: 700; font-size: 1rem; line-height: 1.2;
  border: 1px solid transparent; }}
.sc-origine .ico {{ color: inherit; margin: 0; font-size: 1.3rem; vertical-align: 0; flex-shrink: 0; }}
.sc-origine.o-sito {{ background: var(--marrone); color: var(--crema); }}
.sc-origine.o-yesalps {{ background: var(--contrassegni); color: var(--bianco); }}
.sc-origine.o-agri {{ background: var(--sabbia); color: var(--marrone); }}
.sc-origine.o-mano {{ background: var(--crema); color: var(--terra); border-color: var(--pietra); }}
.sc-alloggio {{ color: var(--terra); font-size: 1.02rem; margin-top: 0.1rem; }}
.sc-quando {{ font-size: 1.1rem; font-weight: 600; color: var(--marrone); margin-top: 0.7rem; }}
.sc-dettaglio {{ color: var(--terra); font-size: 1.02rem; }}
/* Gestione della richiesta, sotto lo stato: quando è arrivata e entro quando rispondere */
.sc-ricevuta, .sc-scadenza {{ display: inline-flex; align-items: flex-start; gap: 0.35rem; max-width: 100%;
  font-size: 1rem; line-height: 1.35; }}
.sc-ricevuta {{ font-weight: 600; color: var(--marrone); }}
.sc-ricevuta .ico, .sc-scadenza .ico {{ margin: 0; flex-shrink: 0; vertical-align: 0; color: inherit; }}
.sc-scadenza {{ padding: 0.25rem 0.7rem; border-radius: 0.5rem; font-weight: 700; }}
.sc-scadenza.s-attesa {{ background: var(--ambra-chiaro); color: var(--ambra-scuro); }}
.sc-scadenza.s-scaduta {{ background: var(--rosso-chiaro); color: var(--rosso-scuro); }}
.sc-contatti {{ display: flex; flex-wrap: wrap; gap: 0.2rem 1.2rem; margin-top: 0.45rem; font-size: 1.02rem; }}
.sc-contatti a, .sc-contatti > span {{ display: inline-flex; align-items: flex-start; gap: 0.3rem; min-width: 0;
  max-width: 100%; }}
.sc-contatti a {{ color: var(--prenotazioni); font-weight: 600; text-decoration: none; }}
.sc-contatti .ico {{ margin: 0; flex-shrink: 0; vertical-align: 0; }}
.sc-contatti a .ico {{ color: inherit; }}
/* I dati dell'ospite (email lunghe, nomi doppi, note) vanno a capo: non escono mai dalla scheda */
.nome-ospite, .sc-alloggio, .sc-dettaglio, .sc-contatti span, .sc-ricevuta span, .sc-scadenza span, .nota {{
  overflow-wrap: anywhere; min-width: 0; }}
[class*="st-key-card"] {{ min-width: 0; }}
.sopratitolo {{ font-size: 1rem; color: var(--terra); font-weight: 600; }}
.numero-grande {{ font-family: var(--font-titoli); font-size: 2.6rem; font-weight: 700;
  color: var(--marrone); line-height: 1.1; }}

/* Scelte a pulsante (pillole e pulsanti affiancati) più grandi */
[data-testid="stButtonGroup"] button {{ min-height: 3rem; padding: 0.3rem 1.05rem; }}
[data-testid="stButtonGroup"] button p, [data-testid="stButtonGroup"] button span {{ font-size: 1.05rem;
  font-weight: 600; }}
[data-testid="stButtonGroup"] button[data-selected="true"],
[data-testid="stButtonGroup"] button[aria-checked="true"], [data-testid="stButtonGroup"] button[aria-pressed="true"] {{
  background: var(--marrone) !important; border-color: var(--marrone) !important; color: var(--crema) !important; }}
[data-testid="stButtonGroup"] button[data-selected="true"] *, [data-testid="stButtonGroup"] button[aria-checked="true"] *,
[data-testid="stButtonGroup"] button[aria-pressed="true"] * {{ color: var(--crema) !important; }}

/* Tabelle dei registri: stanno nello schermo; solo le più larghe (carico dell'alcol, 10 colonne come il registro
   ufficiale) sul telefono scorrono di lato dentro il loro riquadro invece di venire tagliate */
.tabella-box {{ background: var(--bianco); border: 1px solid var(--pietra); border-radius: 0.9rem; overflow-x: auto; }}
.tabella {{ width: 100%; border-collapse: collapse; font-size: 1rem; line-height: 1.35; }}
.tabella th, .tabella td {{ padding: 0.5rem 0.65rem; border-bottom: 1px solid var(--pietra); text-align: left;
  vertical-align: top; overflow-wrap: anywhere; color: var(--marrone); }}
.tabella thead th {{ background: var(--crema); font-size: 0.9rem; font-weight: 700; color: var(--terra);
  overflow-wrap: normal; }}
.tabella tbody th {{ font-weight: 500; overflow-wrap: normal; }}
.tabella .num {{ text-align: right; white-space: nowrap; font-variant-numeric: tabular-nums; }}
.tabella thead th.num {{ white-space: nowrap; }}
.tabella tr.forte {{ background: var(--crema-chiara); }}
.tabella tr.forte > * {{ font-weight: 700; }}
/* Ed (10/12/2026): riga "di cui" (parte della riga sopra, fuori dal totale): rientrata, corsiva, più piccola */
.tabella tr.dicui > * {{ font-style: italic; font-size: 0.9em; color: var(--terra); border-top: 1px dashed var(--pietra); }}
.tabella tr.dicui > th {{ padding-left: 1.6rem; }}
.tabella .neg {{ color: var(--rosso); font-weight: 700; }}
/* Ed (10/12/2026): ogni cella su una riga sola, con i puntini se il testo non ci sta */
.tabella th, .tabella td {{ white-space: nowrap; }}
.tabella .r1 {{ display: inline-block; max-width: 11rem; overflow: hidden; text-overflow: ellipsis;
  white-space: nowrap; vertical-align: bottom; }}
@media (max-width: 640px) {{ .tabella .r1 {{ max-width: 6rem; }} .tabella.densa .r1 {{ max-width: 4.2rem; }}
  .tabella tbody th .r1, .tabella.densa tbody th .r1 {{ max-width: 8.5rem; }} }}   /* il nome della riga si legge intero */
/* Ed (10/12/2026): celle calcolate dal cruscotto = grigie, bloccate, col lucchetto; da scrivere a mano = bianche */
.tabella .auto {{ background: var(--pietra); color: var(--terra); cursor: not-allowed; }}
.tabella tr.forte > .auto {{ background: var(--pietra); color: var(--marrone); }}
.tabella thead th.auto {{ background: var(--pietra); }}
.tabella th.mano {{ background: var(--bianco); box-shadow: inset 4px 0 0 var(--contrassegni); }}
.tabella .lucchetto, .tabella .matita {{ font-size: 0.95em; margin-left: 0.3rem; vertical-align: -0.12em; }}
.tabella .lucchetto {{ color: var(--terra); }}
.tabella .matita {{ color: var(--contrassegni); }}
.legenda-celle {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin: 0.2rem 0 0.4rem; font-size: 0.9rem; }}
.legenda-celle > span {{ display: inline-flex; align-items: center; gap: 0.3rem; padding: 0.25rem 0.6rem;
  border-radius: 0.5rem; border: 1px solid var(--pietra); }}
.legenda-celle .lc-mano {{ background: var(--bianco); box-shadow: inset 4px 0 0 var(--contrassegni); }}
.legenda-celle .lc-mano .ico {{ color: var(--contrassegni); }}
.legenda-celle .lc-auto {{ background: var(--pietra); color: var(--terra); }}
.tabella tr:last-child > * {{ border-bottom: none; }}
/* Colonne di larghezza fissa: tabelle una sotto l'altra con le colonne allineate (Scarichi) */
.tabella.fisse {{ table-layout: fixed; }}
.tabella-box:has(> .tabella.fisse) {{ overflow-x: hidden; }}   /* stanno nello schermo: niente scorrimento */
.tabella.fisse thead th:first-child {{ width: 7.5rem; }}
@media (max-width: 640px) {{
  .tabella {{ font-size: 0.9rem; }}
  .tabella th, .tabella td {{ padding: 0.45rem 0.4rem; }}
  .tabella thead th {{ font-size: 0.8rem; }}
  .tabella.densa {{ font-size: 0.8rem; }}
  .tabella.densa th, .tabella.densa td {{ padding: 0.4rem 0.25rem; }}
  .tabella.fisse thead th:first-child {{ width: 3.3rem; }}
  .tabella.fisse th, .tabella.fisse td {{ padding-left: 0.15rem; padding-right: 0.2rem; }}
  .tabella.densa thead th {{ font-size: 0.72rem; }}
}}

/* Contrassegni: rimanenze a oggi in grande */
/* Contrassegni (struttura ispirata alle app di Ed: scheda grande, griglia a due colonne, righe con icona) */
.cs-titolo {{ font-family: var(--font-titoli); font-size: 1.6rem; font-weight: 700; color: var(--marrone);
  margin-top: 0.2rem; }}
.cs-hero {{ background: var(--contrassegni); border-radius: 1.3rem; padding: 1.3rem 1.5rem 1.4rem 1.5rem;
  color: var(--bianco); }}
.cs-hero.neg {{ background: var(--rosso); }}
.cs-hero-testa {{ display: flex; justify-content: space-between; align-items: center; gap: 0.6rem; }}
.cs-hero-et {{ font-size: 0.92rem; font-weight: 600; letter-spacing: 0.05em; text-transform: uppercase;
  white-space: nowrap; }}
.cs-hero-num {{ font-family: var(--font-titoli); font-size: 3.2rem; font-weight: 700; line-height: 1.1;
  margin-top: 0.5rem; }}
.cs-hero-num small {{ font-family: var(--font-testo); font-size: 0.4em; font-weight: 600; }}
.cs-hero-sotto {{ font-size: 1rem; opacity: 0.92; margin-top: 0.3rem; }}
.cs-chip {{ display: inline-flex; align-items: center; gap: 0.3rem; border-radius: 999px; padding: 0.3rem 0.8rem;
  font-weight: 600; font-size: 0.95rem; white-space: nowrap; }}
.cs-chip .ico {{ font-size: 1.1rem; }}
.cs-chip.c-ok {{ background: var(--verde-chiaro); color: var(--verde-scuro); }}
.cs-chip.c-att {{ background: var(--ambra-chiaro); color: var(--ambra-scuro); }}
.cs-chip.c-neg {{ background: var(--bianco); color: var(--rosso-scuro); }}
.cs-sezione {{ font-family: var(--font-titoli); font-size: 1.35rem; font-weight: 700; color: var(--marrone);
  margin: 0.9rem 0 0.5rem 0; }}
/* Rimanenze a fasce: una riga per formato di bottiglia, gradazioni sempre nella stessa colonna */
.cs-matrice {{ display: flex; flex-direction: column; gap: 0.5rem; max-width: 46rem; }}
.cs-intest, .cs-fascia {{ display: grid; column-gap: 0.4rem; align-items: center; padding: 0 0.7rem; }}
.cs-intest {{ row-gap: 0.15rem; color: var(--terra); font-size: 0.95rem; font-weight: 600; text-align: center;
  align-items: end; }}
.cs-int-gruppo {{ border-bottom: 1px solid var(--sabbia); padding-bottom: 0.15rem; }}
/* Ed (9/12/2026): "Bottiglie" sulla stessa riga di "Contrassegni", alla stessa altezza (bordo invisibile) */
.cs-int-bott {{ border-bottom: 1px solid transparent; padding-bottom: 0.15rem; }}
.cs-int-grado {{ display: flex; align-items: center; justify-content: center; gap: 0.15rem; color: var(--marrone);
  font-weight: 700; font-size: 1.05rem; }}
.cs-int-grado .ico {{ margin: 0; font-size: 1.25rem; color: var(--contrassegni); }}
.cs-fascia {{ background: var(--bianco); border-radius: 1rem; padding: 0.7rem;
  box-shadow: 0 1px 3px rgba(58, 37, 22, 0.08); }}
.cs-fascia.cs-prodotto {{ margin-top: 0.4rem; }}
.cs-formato {{ display: flex; flex-direction: column; align-items: flex-start; justify-content: flex-end;
  font-weight: 700; font-size: 1.05rem; line-height: 1.2; color: var(--marrone); overflow-wrap: anywhere; }}
.cs-formato .ico {{ color: var(--contrassegni); margin: 0 0 0.1rem 0; vertical-align: 0; font-size: 1.5rem; }}
.cs-cella {{ text-align: center; min-width: 0; border-left: 1px solid var(--pietra); padding: 0.1rem 0; }}
.cs-vuota {{ border-left: 1px solid var(--pietra); align-self: stretch; }}
.cs-num {{ font-family: var(--font-titoli); font-size: 1.75rem; font-weight: 700; color: var(--contrassegni);
  line-height: 1.15; overflow-wrap: anywhere; }}
.cs-nota {{ font-size: 0.85rem; color: var(--terra); }}
.cs-cella.zero .cs-num {{ color: var(--terra); opacity: 0.75; }}
.cs-cella.neg {{ background: var(--rosso-chiaro); border-radius: 0.5rem; }}
.cs-cella.neg .cs-num, .cs-cella.neg .cs-nota {{ color: var(--rosso-scuro); }}
@media (max-width: 640px) {{
  .cs-intest, .cs-fascia {{ column-gap: 0.25rem; padding-left: 0.55rem; padding-right: 0.55rem; }}
  .cs-num {{ font-size: 1.4rem; }}
  .cs-nota, .cs-intest {{ font-size: 0.8rem; }}
  .cs-int-grado {{ font-size: 0.95rem; }}
  .cs-formato {{ font-size: 0.95rem; }}
}}
/* Rimanenze iniziali: ogni sezione (alcol, bottiglie, ...) in un riquadro con icona e titolo */
[class*="st-key-ini-sez-"] {{ background: var(--bianco); border: 1px solid var(--pietra); border-radius: 1rem;
  padding: 1rem 1.1rem 1.1rem 1.1rem; margin-bottom: 0.4rem; }}
.ini-tit {{ display: flex; align-items: center; gap: 0.5rem; font-family: var(--font-titoli); font-size: 1.35rem;
  font-weight: 700; color: var(--marrone); }}
.ini-tit .ico {{ font-size: 1.6rem; color: var(--contrassegni); margin: 0; }}
/* Lotti dei contrassegni in rimanenza (Ed: la tabella "non sembrava modificabile"): un riquadro crema per lotto */
[class*="st-key-lotto-"] {{ background: var(--crema-chiara); border-color: var(--sabbia) !important; }}
.lotto-tit {{ font-weight: 700; color: var(--marrone); font-size: 1.05rem; }}
.ini-sotto {{ font-size: 0.98rem; color: var(--terra); margin: 0.1rem 0 0.2rem 0; }}
.note-impostazioni {{ background: var(--bianco); border: 1px solid var(--pietra); border-left: 4px solid var(--contrassegni);
  border-radius: 0.8rem; padding: 0.8rem 1rem; margin-top: 1rem; color: var(--marrone); }}
.note-impostazioni ul {{ margin: 0.3rem 0 0 0; padding-left: 1.2rem; }}
.note-impostazioni li {{ margin-bottom: 0.35rem; }}
.ini-grado {{ display: flex; align-items: center; gap: 0.25rem; font-weight: 700; font-size: 1.05rem;
  color: var(--marrone); border-top: 1px solid var(--pietra); padding-top: 0.5rem; margin-top: 0.3rem; }}
.ini-grado .ico {{ font-size: 1.3rem; color: var(--contrassegni); margin: 0; }}
/* Assistente: pulsante grande per dettare a voce */
.parla {{ display: flex; align-items: center; justify-content: center; gap: 0.6rem; width: 100%; min-height: 3.6rem;
  border-radius: 0.9rem; border: 2px solid var(--prenotazioni); background: var(--bianco); color: var(--prenotazioni);
  font-family: var(--font-testo); font-size: 1.15rem; font-weight: 700; cursor: pointer; }}
.parla .ico {{ font-size: 1.7rem; margin: 0; }}
.parla.ascolta {{ background: var(--prenotazioni); color: var(--bianco); }}
.parla:disabled {{ opacity: 0.5; cursor: default; }}
.parla-nota {{ font-size: 0.95rem; color: var(--terra); margin-top: 0.3rem; }}
.cs-card-tit {{ font-weight: 700; font-size: 1.15rem; }}
/* Ed (10/12/2026): quadretto "Modifica o Rettifica?" nelle note di ogni registro */
.cs-quadretto {{ background: var(--crema); border: 1px solid var(--pietra); border-radius: 0.9rem;
  padding: 0.8rem 1rem; margin: 0.1rem 0 0.4rem; }}
.cs-quadretto-tit {{ font-weight: 700; color: var(--marrone); }}
.cs-card-tit.t-att {{ color: var(--ambra-scuro); }}
.cs-card-tit.t-neg {{ color: var(--rosso); }}
.cs-card-testo {{ font-size: 1.02rem; color: var(--marrone); margin-top: 0.2rem; }}
.cs-elenco {{ margin: 0.3rem 0 0.2rem 1.1rem; padding: 0; font-size: 1.02rem; color: var(--marrone); }}
.cs-ok {{ display: flex; align-items: center; gap: 0.4rem; color: var(--verde-scuro); font-weight: 600; }}
.cs-ok .ico {{ color: var(--verde); }}
/* Movimenti: mesi in maiuscoletto, righe con icona a sinistra e valore a destra (come gli ordini) */
.cs-mese {{ font-size: 0.92rem; font-weight: 700; letter-spacing: 0.08em; color: var(--terra); margin: 1rem 0 0.45rem 0.2rem; }}
.cs-lista {{ background: var(--bianco); border-radius: 1.1rem; overflow: hidden;
  box-shadow: 0 1px 3px rgba(58, 37, 22, 0.08); }}
.cs-riga {{ display: flex; align-items: center; gap: 0.85rem; padding: 0.9rem 1.1rem;
  border-bottom: 1px solid var(--pietra); }}
.cs-riga:last-child {{ border-bottom: 0; }}
.cs-ico {{ flex-shrink: 0; width: 2.9rem; height: 2.9rem; border-radius: 0.8rem; background: var(--crema);
  display: flex; align-items: center; justify-content: center; }}
.cs-ico .ico {{ font-size: 1.5rem; color: var(--contrassegni); }}
.cs-riga-testo {{ flex: 1 1 auto; min-width: 0; }}
.cs-riga-tit {{ font-weight: 700; font-size: 1.05rem; color: var(--marrone); }}
.cs-riga-sotto {{ font-size: 0.98rem; color: var(--marrone); overflow: hidden; display: -webkit-box;
  -webkit-line-clamp: 2; -webkit-box-orient: vertical; }}
.cs-riga-meta {{ font-size: 0.9rem; color: var(--terra); }}
.cs-riga-val {{ flex-shrink: 0; font-family: var(--font-titoli); font-weight: 700; font-size: 1.25rem;
  color: var(--marrone); text-align: right; }}
.cs-riga-val.att {{ font-family: var(--font-testo); font-size: 0.95rem; color: var(--ambra-scuro); }}
/* Pillole dei tipi di movimento: vanno a capo, così si leggono tutte per intero (Ed, 9/12/2026: prima
   stavano su una riga che scorreva e l'ultima restava tagliata) */
.st-key-contr_tipo [data-testid="stButtonGroup"] > div {{ flex-wrap: wrap !important; overflow: visible !important;
  gap: 0.5rem !important; }}
.st-key-contr_tipo button {{ flex-shrink: 1; max-width: 100%; border-radius: 999px !important;
  padding: 0.35rem 1rem !important; background: var(--bianco) !important; border: 1px solid var(--pietra) !important; }}
.st-key-contr_tipo button p {{ white-space: normal !important; overflow: visible !important; text-overflow: clip !important;
  text-align: left; }}
.st-key-contr_tipo button[kind="pillsActive"], .st-key-contr_tipo button[aria-checked="true"] {{
  background: var(--marrone) !important; border-color: var(--marrone) !important; color: var(--bianco) !important; }}
.st-key-contr_tipo button[kind="pillsActive"] *, .st-key-contr_tipo button[aria-checked="true"] * {{ color: inherit !important; }}
/* Registri: ogni registro è una scheda bianca con icona in un quadratino e freccia */
.st-key-schede-registri [data-testid="stExpander"] details {{ background: var(--bianco); border: 0 !important;
  border-radius: 1.1rem; box-shadow: 0 1px 3px rgba(58, 37, 22, 0.08); }}
.st-key-schede-registri [data-testid="stExpander"] summary {{ padding: 0.9rem 1.1rem; font-size: 1.05rem; }}
.st-key-schede-registri summary span:has(> [data-testid="stExpanderIcon"]) {{ width: auto; height: auto; }}
.st-key-schede-registri summary [data-testid="stExpanderIcon"] {{ background: var(--crema); color: var(--contrassegni);
  border-radius: 0.7rem; padding: 0.45rem; font-size: 1.45rem; width: auto; height: auto; line-height: 1;
  margin-right: 0.4rem; }}
.st-key-schede-registri .cs-sezione {{ margin-bottom: 0; }}
/* Ed (10/12/2026): il registro aperto si riconosce a colpo d'occhio: intestazione piena oliva con scritta bianca
   più grande e bordo oliva attorno a tutta la scheda, così non resta "affogato" nel testo */
.st-key-schede-registri [data-testid="stExpander"] details[open] {{ border: 2px solid var(--contrassegni) !important;
  box-shadow: 0 4px 14px rgba(58, 37, 22, 0.16); overflow: hidden; }}
.st-key-schede-registri [data-testid="stExpander"] details[open] > summary {{ background: var(--contrassegni);
  font-size: 1.2rem; }}
.st-key-schede-registri [data-testid="stExpander"] details[open] > summary *:not([data-testid="stExpanderIcon"]) {{
  color: var(--bianco) !important; }}
.st-key-schede-registri [data-testid="stExpander"] details[open] > summary:hover {{ background: var(--contrassegni); }}

/* Modulo a passi (Nuova prenotazione) */
.passo {{ display: flex; align-items: center; gap: 0.6rem; font-family: var(--font-titoli); font-size: 1.35rem;
  font-weight: 700; color: var(--marrone); margin-bottom: 0.2rem; }}
.passo-num {{ flex-shrink: 0; width: 2rem; height: 2rem; border-radius: 50%; background: var(--prenotazioni);
  color: var(--bianco); font-family: var(--font-testo); font-size: 1rem; display: inline-flex; align-items: center;
  justify-content: center; }}
/* Stato della nuova prenotazione: il semaforo anche sulla scelta */
[class*="st-key-nuova-stato"] button:first-child:is([aria-checked="true"], [aria-pressed="true"], [data-selected="true"]),
[class*="st-key-nuova-stato"] button[kind$="Active"]:first-child {{
  background: var(--verde) !important; border-color: var(--verde) !important; }}
[class*="st-key-nuova-stato"] button:last-child:is([aria-checked="true"], [aria-pressed="true"], [data-selected="true"]),
[class*="st-key-nuova-stato"] button[kind$="Active"]:last-child {{
  background: var(--ambra) !important; border-color: var(--ambra) !important; }}
[class*="st-key-nuova-stato"] button:last-child:is([aria-checked="true"], [aria-pressed="true"], [data-selected="true"]) *,
[class*="st-key-nuova-stato"] button[kind$="Active"]:last-child * {{ color: var(--marrone) !important; }}
[class*="st-key-nuova-stato"] button:first-child:is([aria-checked="true"], [aria-pressed="true"], [data-selected="true"]) *,
[class*="st-key-nuova-stato"] button[kind$="Active"]:first-child * {{ color: var(--bianco) !important; }}

/* Elenco di tutte le prenotazioni: conteggio e titoli dei mesi */
.conteggio {{ font-weight: 700; color: var(--terra); font-size: 1.05rem; margin: 0.2rem 0; }}
.titolo-gruppo {{ font-family: var(--font-titoli); font-size: 1.45rem; font-weight: 700; color: var(--marrone);
  margin: 0.8rem 0 0.1rem 0; border-bottom: 2px solid var(--pietra); padding-bottom: 0.2rem; }}

/* Elenchi brevi */
.mini-elenco {{ margin-top: 0.55rem; font-size: 1rem; line-height: 1.65; }}
.mini-elenco .vuoto {{ color: var(--terra); }}
.numero-grande small {{ font-size: 1.15rem; font-weight: 600; color: var(--terra); }}
.elenco-giorni {{ background: var(--bianco); border: 1px solid var(--pietra); border-radius: 1rem; overflow: hidden; }}
.riga-elenco {{ display: flex; gap: 0.4rem 1.2rem; padding: 0.75rem 1.1rem; border-bottom: 1px solid var(--pietra);
  font-size: 1.05rem; align-items: baseline; flex-wrap: wrap; }}
.riga-elenco:last-child {{ border-bottom: none; }}
.riga-elenco .quando {{ min-width: 7.5rem; font-weight: 700; color: var(--prenotazioni); }}
.riga-elenco .dettaglio {{ color: var(--terra); }}
.nota {{ background: var(--crema-chiara); border-left: 3px solid var(--sabbia); padding: 0.3rem 0.7rem;
  border-radius: 0; margin-top: 0.4rem; }}
.titolo-mese {{ font-family: var(--font-titoli); font-size: 2rem; font-weight: 700;
  text-align: center; color: var(--marrone); line-height: 1.2; }}
.centrato {{ text-align: center; }}

/* Calendario del mese, come quello del telefono: numeri grandi, oggi nel cerchio, sotto ogni giorno le
   prenotazioni confermate come strisce nel colore dell'alloggio, con il nome (Ed, 10/12/2026: nel riepilogo
   l'alloggio, nel calendario di una camera l'ospite; sempre dentro il calendario, i puntini se non ci sta). */
.cal-mese {{ background: var(--bianco); border: 1px solid var(--pietra); border-radius: 1rem; padding: 0.5rem 0.25rem;
  overflow: hidden; }}
.cm-testa, .cm-settimana {{ display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); }}
.cm-testa {{ border-bottom: 1px solid var(--pietra); padding: 0.1rem 0 0.4rem 0; }}
.cm-gs {{ text-align: center; font-size: 0.85rem; font-weight: 600; color: var(--terra); }}
.cm-settimana {{ border-bottom: 1px solid var(--pietra); padding: 0.45rem 0 0.6rem 0; min-height: 3.4rem; }}
.cm-settimana:last-child {{ border-bottom: 0; padding-bottom: 0.2rem; }}
.cm-giorno {{ min-width: 0; display: flex; flex-direction: column; gap: 0.3rem; }}
.cm-num {{ align-self: center; width: 2.3rem; height: 2.3rem; line-height: 2.3rem; text-align: center;
  border-radius: 50%; font-size: 1.25rem; font-weight: 600; color: var(--marrone); }}
.cm-giorno.we .cm-num {{ color: var(--festivo); }}
.cm-giorno.oggi .cm-num {{ background: var(--marrone); color: var(--bianco); font-weight: 700; }}
.cm-barre {{ display: flex; flex-direction: column; gap: 3px; }}
.cm-barra {{ display: block; height: 1.1rem; margin: 0; }}
.cm-barra.conf {{ background: var(--verde); color: var(--bianco); }}
.cm-barra.col {{ background: var(--c); color: var(--t, var(--bianco)); }}   /* colore dell'alloggio (style="--c: ...") */
.cm-barra.att {{ background: var(--ambra); color: var(--marrone); }}
.cm-barra.ini {{ margin-left: 3px; border-top-left-radius: 4px; border-bottom-left-radius: 4px; }}
.cm-barra.fin {{ margin-right: 3px; border-top-right-radius: 4px; border-bottom-right-radius: 4px; }}
.cm-barra em {{ display: block; position: relative; z-index: 1; font-style: normal; font-weight: 700;
  font-size: 0.68rem; line-height: 1.1rem; padding: 0 0.2rem; white-space: nowrap; overflow: hidden;
  text-overflow: ellipsis; box-sizing: border-box; max-width: calc(100% * 7); }}
/* Sul computer c'è spazio: barre più alte con il nome dell'alloggio */
@media (min-width: 641px) {{
  .cal-mese {{ padding: 0.6rem 0.5rem; }}
  .cm-settimana {{ min-height: 6.2rem; }}
  .cm-barre {{ gap: 4px; }}
  .cm-barra {{ height: 1.45rem; margin: 0; }}
  .cm-barra.ini {{ margin-left: 5px; }}
  .cm-barra.fin {{ margin-right: 5px; }}
  .cm-barra em {{ font-size: 0.82rem; line-height: 1.45rem; padding: 0 0.3rem 0 0.4rem; }}
}}
/* Navigazione tra i mesi su una riga */
.st-key-nav-mese .stElementContainer:has(.titolo-mese) {{ flex: 1 1 auto; min-width: 0; }}
.st-key-nav-mese .titolo-mese {{ font-family: var(--font-titoli); font-weight: 700; font-size: 1.9rem;
  white-space: nowrap; color: var(--marrone); overflow: hidden; text-overflow: ellipsis; }}
@media (max-width: 640px) {{ .st-key-nav-mese .titolo-mese {{ font-size: 1.5rem; }} }}
.st-key-nav-mese .titolo-mese .anno {{ font-family: var(--font-testo); font-weight: 500; font-size: 1.05rem;
  color: var(--terra); }}
.st-key-nav-mese button p {{ display: none; }}
.legenda {{ margin: 0.6rem 0 0.2rem 0; font-size: 1rem; }}
.legenda span {{ display: inline-block; width: 1.6rem; height: 0.5rem; border-radius: 4px;
  vertical-align: middle; margin: 0 0.4rem 0 1.2rem; }}
.legenda span:first-child {{ margin-left: 0; }}
.legenda .l-conf {{ background: var(--verde); }}
.legenda .l-att {{ background: var(--ambra); }}
.legenda .l-oggi {{ background: var(--marrone); width: 1.1rem; height: 1.1rem; border-radius: 50%; }}
.legenda.alloggi {{ display: flex; flex-wrap: wrap; gap: 0.35rem 1rem; }}
.legenda.alloggi > div {{ display: inline-flex; align-items: center; white-space: nowrap; }}
.legenda.alloggi > div > span {{ margin: 0 0.4rem 0 0; }}
.legenda .l-col {{ background: var(--c); }}
/* Prenotazioni: con Camere le linguette sono 4; sul telefono due per riga, così si leggono intere */
@media (max-width: 640px) {{
  .st-key-vista_prenotazioni [data-testid="stButtonGroup"] > div {{ flex-wrap: wrap !important; gap: 0.35rem;
    overflow: visible !important; }}
  .st-key-vista_prenotazioni [data-testid="stButtonGroup"] > div > button {{ flex: 1 1 calc(50% - 0.35rem);
    border-radius: 0.6rem; border-width: 1px; }}
}}
/* Registri ufficiali con dati mancanti: bordo ambra e segnale di attenzione (si apre l'elenco di cosa manca) */
.st-key-moduli-pulsanti .stButton button {{ border-color: var(--ambra) !important; background: var(--ambra-chiaro); }}
.st-key-moduli-pulsanti .stButton button [data-testid="stIconMaterial"] {{ color: var(--ambra-scuro); }}
/* Registri ufficiali: nomi lunghi come i file Word (Ed, 10/12/2026) → vanno a capo invece dei puntini */
.st-key-moduli-pulsanti button div:has(> p), .st-key-moduli-pulsanti button p {{ white-space: normal !important;
  overflow: visible !important; text-overflow: clip !important; text-align: left; }}
.st-key-moduli-pulsanti button div:has(> p) {{ height: auto !important; }}
/* Pagina Camere: un pulsante per alloggio con il suo colore a sinistra */
.camere-gruppo {{ font-family: var(--font-titoli); font-weight: 700; font-size: 1.3rem; color: var(--marrone);
  margin: 0.6rem 0 0.2rem 0; }}
[class*="st-key-camera-"] .stButton button[kind="secondary"] {{ justify-content: flex-start; text-align: left; min-height: 3.6rem;
  background: var(--bianco); border: 1px solid var(--pietra); border-left: 0.9rem solid var(--c);
  border-radius: 0.8rem; color: var(--marrone); }}
[class*="st-key-camera-"] .stButton button[kind="secondary"]:hover {{ border-left-color: var(--c); }}
[class*="st-key-camera-"] button p {{ font-size: 1.1rem; text-align: left; }}
[class*="st-key-camera-"] button > div {{ justify-content: flex-start; width: 100%; }}
.titolo-camera {{ display: flex; align-items: center; gap: 0.6rem; font-family: var(--font-titoli);
  font-weight: 700; font-size: 1.7rem; color: var(--marrone); margin: 0.2rem 0 0.4rem 0; }}
.titolo-camera span {{ display: inline-block; width: 1.3rem; height: 1.3rem; border-radius: 0.35rem;
  background: var(--c); flex: none; }}
</style>
"""


# Toccando un campo numerico se ne seleziona il contenuto: quello che si scrive sostituisce il numero
# presente (es. 0,00 o le 2 notti proposte) invece di attaccarsi a esso (Ed, 9/12/2026).
SELEZIONA_NUMERI = """<script>
(() => {
  if (window.alpesSelezionaNumeri) return;
  window.alpesSelezionaNumeri = true;
  let appena = null;          // campo appena toccato: il rilascio del dito/clic non deve togliere la selezione
  const seleziona = (campo) => { try { campo.select(); } catch (e) {} };
  document.addEventListener("focusin", (ev) => {
    const campo = ev.target;
    if (!(campo instanceof HTMLInputElement && campo.closest('[data-testid="stNumberInput"]'))) return;
    appena = campo;
    setTimeout(() => seleziona(campo), 0);
    setTimeout(() => seleziona(campo), 120);    // iPhone: la selezione arriva dopo il tocco
  });
  for (const evento of ["mouseup", "touchend"]) document.addEventListener(evento, (ev) => {
    if (ev.target === appena) { ev.preventDefault(); seleziona(appena); appena = null; }
  }, true);
})();
</script>"""


def applica() -> None:
    st.html(CSS)
    st.html(SELEZIONA_NUMERI, unsafe_allow_javascript=True)


def data_lunga(d: dt.date, anno: bool = True) -> str:
    """Es. "venerdì 12 marzo 2027"."""
    return f"{GIORNI[d.weekday()]} {d.day} {MESI[d.month - 1]}" + (f" {d.year}" if anno else "")


def data_breve(d: dt.date) -> str:
    """Es. "ven 12 mar"."""
    return f"{GIORNI_BREVI[d.weekday()]} {d.day} {MESI[d.month - 1][:3]}"


def periodo(inizio: dt.date, fine: dt.date, anno: bool = False) -> str:
    """Es. "sab 12 → lun 14 dicembre"; a cavallo di due mesi "mer 30 dic → sab 2 gen"."""
    fino = f" {fine.year}" if anno else ""
    if (inizio.year, inizio.month) == (fine.year, fine.month):
        return (f"{GIORNI_BREVI[inizio.weekday()]} {inizio.day} → {GIORNI_BREVI[fine.weekday()]} {fine.day} "
                f"{MESI[fine.month - 1]}{fino}")
    dal = f" {inizio.year}" if anno and inizio.year != fine.year else ""
    return f"{data_breve(inizio)}{dal} → {data_breve(fine)}{fino}"


def notti(n: int) -> str:
    return f"{n} nott{'e' if n == 1 else 'i'}"


def etichetta(testo: str, tipo: str) -> str:
    return f'<span class="etichetta e-{tipo}">{html.escape(testo)}</span>'


def sopratitolo(testo: str) -> None:
    st.markdown(f'<div class="sopratitolo">{html.escape(testo)}</div>', unsafe_allow_html=True)




def icona(nome: str) -> str:
    """Icona Material a tinta unica, da usare dentro l'HTML (es. icona("call"))."""
    return f'<span class="ico" aria-hidden="true">{nome}</span>'


def info(testo: str, nome_icona: str = "info") -> str:
    """Nota informativa ben visibile, con icona (`testo` già sicuro per l'HTML)."""
    return f'<div class="info">{icona(nome_icona)}<div>{testo}</div></div>'


def allerta(testo: str, nome_icona: str = "error") -> str:
    """Come info(), ma in rosso: per ciò che è in ritardo e va fatto subito (`testo` già sicuro per l'HTML)."""
    return f'<div class="info allerta">{icona(nome_icona)}<div>{testo}</div></div>'


def fascia(titolo: str, sezione: str | None = None, sotto: str = "", logo: bool = False) -> None:
    """Fascia colorata in alto: titolo grande, una riga sotto (facoltativa) e il logo.
    `titolo` è già HTML sicuro; `sezione` = chiave della sezione (il colore viene da tema.py)."""
    classe = f" f-{sezione}" if sezione else ""
    riga = f'<div class="sotto">{html.escape(sotto)}</div>' if sotto else ""
    st.html(f'<div class="fascia{classe}"><div><h1>{titolo}</h1>{riga}</div>{logo_html(56) if logo else ""}</div>')


def colore_sezione(chiave: str) -> None:
    """Colora il blocco della home di una sezione con il colore omonimo di tema.py."""
    st.html(f"<style>.st-key-blocco-{chiave} .stPageLink a {{ background: var(--{chiave.replace('_', '-')}); }}</style>")


def logo_html(altezza: int = 96) -> str:
    """Il logo come immagine incorporata (per centrarlo dove serve, es. pagina di accesso)."""
    dati = base64.b64encode(LOGO.read_bytes()).decode()
    return f'<img src="data:image/png;base64,{dati}" alt="Alpes d&#39;OC" style="height:{altezza}px">'
