"""
"Ricordami su questo telefono" – Port Grimaud.

Dopo la password, il cruscotto aperto dall'app installabile (docs/app) consegna all'app un gettone firmato;
l'app lo conserva sul telefono e lo ripresenta alle aperture successive, così la password non serve più.

Il gettone non contiene la password né dati personali: solo una scadenza e un numero a caso, firmati
(HMAC-SHA256) con una chiave ricavata da CRUSCOTTO_PASSWORD. Niente da salvare sul server, e per
disattivare tutti i "ricordami" basta cambiare la password del cruscotto.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

DURATA_GIORNI = 90           # ogni accesso dall'app lo rinnova: scade solo se l'app non si apre per 90 giorni
# Dove sta l'app installabile; ALPESDOC_ORIGINE_APP serve solo per le prove sul computer.
ORIGINE_APP = os.environ.get("ALPESDOC_ORIGINE_APP", "https://morinesioalpesdoc2006-coder.github.io")


def _b64(dati: bytes) -> str:
    return base64.urlsafe_b64encode(dati).rstrip(b"=").decode()


def _da_b64(testo: str) -> bytes:
    return base64.urlsafe_b64decode(testo + "=" * (-len(testo) % 4))


def _chiave(password: str) -> bytes:
    return hmac.new(password.encode(), b"alpesdoc-ricordami-v1", hashlib.sha256).digest()


def crea_gettone(password: str, adesso: float | None = None) -> str:
    adesso = time.time() if adesso is None else adesso
    corpo = _b64(json.dumps({"s": int(adesso + DURATA_GIORNI * 86400), "n": secrets.token_hex(8)},
                            separators=(",", ":")).encode())
    firma = _b64(hmac.new(_chiave(password), corpo.encode(), hashlib.sha256).digest())
    return f"{corpo}.{firma}"


def gettone_valido(gettone: str, password: str, adesso: float | None = None) -> bool:
    if not gettone or not password or gettone.count(".") != 1 or len(gettone) > 300:
        return False
    corpo, firma = gettone.split(".")
    attesa = _b64(hmac.new(_chiave(password), corpo.encode(), hashlib.sha256).digest())
    if not hmac.compare_digest(firma, attesa):
        return False
    try:
        scadenza = int(json.loads(_da_b64(corpo))["s"])
    except Exception:  # noqa: BLE001
        return False
    return (time.time() if adesso is None else adesso) < scadenza


def script_consegna(gettone: str) -> str:
    """JavaScript che passa il gettone all'app (solo se il cruscotto è dentro l'app: l'origine è controllata)."""
    messaggio = json.dumps({"tipo": "alpesdoc-ricordami", "gettone": gettone})
    return (f"<script>try {{ window.top.postMessage({messaggio}, {json.dumps(ORIGINE_APP)}); }}"
            f" catch (e) {{}}</script>")


def script_dimentica() -> str:
    """JavaScript che chiede all'app di cancellare il gettone ("Esci da questo telefono")."""
    return (f"<script>try {{ window.top.postMessage({{\"tipo\": \"alpesdoc-esci\"}}, {json.dumps(ORIGINE_APP)}); }}"
            f" catch (e) {{}}</script>")
