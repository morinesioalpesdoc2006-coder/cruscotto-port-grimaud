"""
Archivio dei dati del cruscotto (oggi: le iscrizioni dei telefoni alle notifiche).

Un file JSON su Google Drive, letto e scritto con il service account della sincronizzazione; senza id del file
su Drive, un file locale (`dati/cruscotto.json`, solo per le prove sul computer).

Nato l'11/12/2026 dalla parte "Archivio" di contrassegni.py del cruscotto di Alpes d'OC, quando la sezione
Contrassegni è stata tolta da questa copia: le notifiche usavano lo stesso file.

Configurazione: `[dati] drive_id = "..."` in config.toml (o il secret NOTIFICHE_DRIVE_ID per la sincronizzazione).
Il file appartiene all'account Google della struttura ed è condiviso con il service account come editor
(un service account non ha spazio suo su Drive, quindi non può crearlo, solo aggiornarlo).
"""
from __future__ import annotations

import io
import json
import os
import tempfile
import threading
from pathlib import Path

# Un salvataggio alla volta su questo server. `globals().get`: il lucchetto resta lo stesso anche quando il
# cruscotto ricarica questo file dopo un aggiornamento (importlib.reload riusa il dizionario del modulo).
SCRITTURA = globals().get("SCRITTURA") or threading.RLock()


def id_drive(config: dict) -> str:
    """Id del file dei dati su Drive ("" = file locale)."""
    return ((config or {}).get("dati", {}) or {}).get("drive_id", "") or ""


def apri(config: dict):
    """L'archivio indicato dalla configurazione: su Drive se c'è l'id del file, se no il file locale."""
    config = config or {}
    id_file = id_drive(config)
    if id_file:
        return ArchivioDrive(id_file, config.get("generale", {}).get("credenziali_google"))
    return Archivio()


class Archivio:
    """Legge e scrive i dati su un file JSON di questo computer (scrittura atomica)."""

    descrizione = property(lambda self: f"nel file `{self.percorso}` di questo computer")

    def __init__(self, percorso: str | Path | None = None):
        self.percorso = Path(percorso or os.environ.get("CRUSCOTTO_DATI_FILE", "dati/cruscotto.json"))

    def carica(self) -> dict:
        if not self.percorso.exists():
            return {}
        return json.loads(self.percorso.read_text(encoding="utf-8")) or {}

    def salva(self, dati: dict) -> None:
        self.percorso.parent.mkdir(parents=True, exist_ok=True)
        fd, provvisorio = tempfile.mkstemp(dir=self.percorso.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(dati, f, ensure_ascii=False, indent=2)
        os.replace(provvisorio, self.percorso)


class ArchivioDrive:
    """Legge e scrive i dati in un file JSON su Google Drive, con il service account della sincronizzazione."""

    SCOPES = ["https://www.googleapis.com/auth/drive"]
    descrizione = "su Google Drive (file dei dati del cruscotto)"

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

        import rete_google

        info = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        if info:
            cred = service_account.Credentials.from_service_account_info(json.loads(info), scopes=self.SCOPES)
        elif credenziali_file and Path(credenziali_file).exists():
            cred = service_account.Credentials.from_service_account_file(credenziali_file, scopes=self.SCOPES)
        else:
            raise RuntimeError("Credenziali Google mancanti per leggere i dati del cruscotto da Drive.")
        return build("drive", "v3", http=rete_google.http_autorizzato(cred), cache_discovery=False)

    def carica(self) -> dict:
        import rete_google

        testo = rete_google.esegui(self._collegamenti, lambda api: api.files().get_media(fileId=self.id_file))
        testo = testo.decode("utf-8") if isinstance(testo, bytes) else (testo or "")
        return (json.loads(testo) if testo.strip() else {}) or {}

    def salva(self, dati: dict) -> None:
        from googleapiclient.http import MediaIoBaseUpload

        import rete_google

        corpo = json.dumps(dati, ensure_ascii=False, indent=2).encode("utf-8")

        def richiesta(api):   # il contenuto si riprepara a ogni tentativo
            media = MediaIoBaseUpload(io.BytesIO(corpo), mimetype="application/json", resumable=False)
            return api.files().update(fileId=self.id_file, media_body=media)
        rete_google.esegui(self._collegamenti, richiesta)
