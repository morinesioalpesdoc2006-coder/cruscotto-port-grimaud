"""
Tema grafico del cruscotto: colori e font definiti UNA SOLA VOLTA e riusati ovunque
(stile.py per le schermate, esporta.py per Excel e PDF, .streamlit/config.toml per Streamlit).

Colori e font sono quelli del sito www.alpesdoc.com (colore tema #3A2516, titoli in Playfair Display,
testi in Geist). Eccezione voluta: lo stato di una prenotazione o di un contrassegno, e le azioni di
conferma o cancellazione, usano i classici colori a semaforo (verde, ambra, rosso), e SOLO per quello.
Tutte le coppie testo/sfondo usate superano il contrasto 4,5:1 (test_tema.py lo controlla).
"""

COLORI: dict[str, str] = {
    # Identità Alpes d'OC (dal sito)
    "marrone": "#3A2516",       # colore tema del sito: titoli, testo, fascia in alto
    "prenotazioni": "#593F28",  # colore della sezione Prenotazioni e dei pulsanti principali
    "contrassegni": "#737153",  # colore della sezione Contrassegni (oliva scuro)
    "terra": "#5E5142",         # testo secondario
    "crema": "#F6F2EA",         # sfondo della pagina
    "crema_chiara": "#FAF8F5",  # sfondo di schede e campi
    "bianco": "#FFFFFF",
    "pietra": "#E4E0D8",        # bordi e divisori
    "sabbia": "#D0B796",        # evidenze tenui, bordi dei pulsanti secondari
    "oro": "#EED89B",           # dettagli su fondo marrone
    "festivo": "#7F7262",       # numeri del sabato e della domenica nel calendario
    # Semaforo: solo per stati e per le azioni Conferma / Cancella
    "verde": "#3B7A2A", "verde_chiaro": "#E3F1DF", "verde_scuro": "#1E4620",
    "ambra": "#E8A317", "ambra_chiaro": "#FFF1CC", "ambra_scuro": "#5C3D00",
    "rosso": "#A61B1B", "rosso_chiaro": "#FBE3E1", "rosso_scuro": "#7A1010",
    # Pulsante Modifica, tra Conferma e Rifiuta (richiesta di Ed, 7/12/2026): giallo ocra
    "ocra": "#946B00",          # scuro abbastanza per la scritta bianca (Ed, 10/12/2026: bianca come Conferma)
    # Un colore per alloggio (Ed, 10/12/2026: camere e appartamenti facili da distinguere nel calendario; vuole
    # colori vivi, anche rosso, giallo e arancione: nel calendario ci sono solo le confermate, niente semaforo).
    # Seguono l'ordine degli alloggi nella configurazione. Sui chiari il nome è scritto in marrone (TESTO_ALLOGGI).
    "alloggio_1": "#C62828",    # rosso           – Regina delle Alpi
    "alloggio_2": "#1565C0",    # blu             – Annalisa
    "alloggio_3": "#FDD835",    # giallo          – Isotta
    "alloggio_4": "#2E7D32",    # verde           – Isabella
    "alloggio_5": "#FB8C00",    # arancione       – Panorama
    "alloggio_6": "#6A1B9A",    # viola           – Anemone
    "alloggio_7": "#D81B60",    # rosa            – Rododendro
    "alloggio_8": "#4FC3F7",    # azzurro         – Bucaneve
    "alloggio_9": "#6D4C41",    # marrone
    "alloggio_10": "#546E7A",   # grigio ardesia
    # Marchio di WhatsApp (solo per il suo pulsante)
    "whatsapp": "#25D366", "whatsapp_scuro": "#0B3D1E",
}

FONT_TITOLI = "Playfair Display"
FONT_TESTO = "Geist"

# Coppie (testo, sfondo) che le schermate usano: devono restare leggibili.
# Alloggi dal colore chiaro: il nome sulla barra in marrone invece che in bianco
TESTO_ALLOGGI = {"alloggio_3": "marrone", "alloggio_5": "marrone", "alloggio_8": "marrone"}

COPPIE_LEGGIBILI = [
    ("marrone", "crema"), ("terra", "crema"), ("marrone", "crema_chiara"), ("terra", "bianco"),
    ("bianco", "prenotazioni"), ("bianco", "contrassegni"), ("crema", "marrone"), ("oro", "marrone"),
    ("bianco", "verde"), ("verde_scuro", "verde_chiaro"), ("marrone", "ambra"), ("ambra_scuro", "ambra_chiaro"),
    ("bianco", "rosso"), ("rosso_scuro", "rosso_chiaro"), ("rosso", "bianco"), ("prenotazioni", "bianco"),
    ("whatsapp_scuro", "whatsapp"),
    # Fasce della gradazione nei Contrassegni (dalla più chiara alla più scura)
    ("marrone", "pietra"), ("marrone", "sabbia"),
    # Calendario (sabato e domenica) e provenienza delle richieste
    ("festivo", "bianco"), ("marrone", "bianco"),
    ("bianco", "ocra"),
    # Barre del calendario: il nome dell'alloggio o dell'ospite in bianco sul colore dell'alloggio
    *[(TESTO_ALLOGGI.get(f"alloggio_{i}", "bianco"), f"alloggio_{i}") for i in range(1, 11)],
]

COLORI_ALLOGGI = [f"alloggio_{i}" for i in range(1, 11)]


def contrasto(testo: str, sfondo: str) -> float:
    """Rapporto di contrasto WCAG tra due colori del tema (per nome)."""
    def luminanza(esadecimale: str) -> float:
        canali = [int(esadecimale[i:i + 2], 16) / 255 for i in (1, 3, 5)]
        r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in canali]
        return 0.2126 * r + 0.7152 * g + 0.0722 * b
    chiaro, scuro = sorted((luminanza(COLORI[testo]), luminanza(COLORI[sfondo])), reverse=True)
    return (chiaro + 0.05) / (scuro + 0.05)
