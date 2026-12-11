"""Chiamate a Google (Calendar, Drive) sicure quando più persone usano il cruscotto insieme e quando la linea cade.

Due problemi trovati il 9/12/2026:
1. **Più persone insieme → il cruscotto crollava** ("Error running app" online). Un collegamento con Google
   (httplib2) NON si può usare da più richieste nello stesso momento: lo dice la documentazione della libreria di
   Google. Il cruscotto ne teneva uno solo, condiviso da tutti; quando due persone lavoravano insieme (es. una salva
   mentre l'altra apre una pagina) il programma moriva di colpo ("Segmentation fault": provato, 3 volte su 3, con 8
   letture contemporanee). Ora c'è una piccola scorta di collegamenti (`Collegamenti`): ogni richiesta ne prende
   uno tutto per sé e lo restituisce alla fine. Fino a COLLEGAMENTI_MASSIMI richieste vanno in parallelo, le altre
   aspettano il loro turno (pochi decimi di secondo). Richiesta di Ed: deve reggere anche 10 persone insieme.
2. **Linea caduta dopo una pausa → "si piantava" dopo una modifica.** Dopo qualche minuto senza uso la rete,
   Windows o Google chiudono la linea senza avvisare e la richiesta successiva falliva ("ConnectionAbortedError:
   [WinError 10053]"). Ora il collegamento caduto si butta e si riprova con uno nuovo, in silenzio.
"""
from __future__ import annotations

import errno
import http.client
import logging
import socket
import ssl
import threading
import time
from typing import Any, Callable

log = logging.getLogger("rete_google")

COLLEGAMENTI_MASSIMI = 4  # richieste a Google in parallelo per servizio (calendario, Drive)
TENTATIVI = 3             # prima prova + 2 ripetizioni con un collegamento nuovo
PAUSA = 0.6               # secondi, moltiplicati per il numero del tentativo
RIPROVE_GOOGLE = 1        # ripetizioni della libreria di Google (errori 429/5xx e di rete), con attesa crescente
ATTESA_MASSIMA = 20       # secondi di attesa di una risposta (la libreria di Google ne darebbe 60)


def http_autorizzato(credenziali):
    """Collegamento nuovo con Google, fatto come lo fa la libreria di Google ma con ATTESA_MASSIMA."""
    import google_auth_httplib2
    from googleapiclient.http import build_http

    http = build_http()
    http.timeout = ATTESA_MASSIMA
    return google_auth_httplib2.AuthorizedHttp(credenziali, http=http)


def errori_linea() -> tuple[type[BaseException], ...]:
    """Errori di rete (linea chiusa, interrotta, scaduta), non risposte di Google come 403 o 404."""
    errori: list[type[BaseException]] = [ConnectionError, TimeoutError, socket.timeout, ssl.SSLError,
                                         http.client.HTTPException]
    try:
        import httplib2
        errori.append(httplib2.HttpLib2Error)
    except ImportError:   # pragma: no cover
        pass
    return tuple(errori)


def e_linea_caduta(errore: BaseException) -> bool:
    if isinstance(errore, errori_linea()):
        return True
    # Alcune interruzioni arrivano come OSError generico: su Windows con il codice WinError (10038 linea già
    # chiusa, 10053 interrotta dal computer, 10054 chiusa da Google, 10057/10058 non collegata, 10060 scaduta)
    if not isinstance(errore, OSError):
        return False
    return (getattr(errore, "winerror", None) in (10038, 10053, 10054, 10057, 10058, 10060)
            or errore.errno in (errno.EBADF, errno.EPIPE, errno.ECONNRESET, errno.ECONNABORTED, errno.ETIMEDOUT,
                                errno.ENOTCONN))


def e_attesa_scaduta(errore: BaseException) -> bool:
    """Google non ha risposto in tempo (e la sua libreria ha già riprovato): riprovare ancora farebbe solo aspettare
    di più chi sta usando il cruscotto, quindi l'errore arriva subito."""
    return (isinstance(errore, (TimeoutError, socket.timeout)) or getattr(errore, "winerror", None) == 10060
            or getattr(errore, "errno", None) == errno.ETIMEDOUT)


class Collegamenti:
    """Scorta di collegamenti a un servizio Google: ognuno è usato da UNA richiesta alla volta.

    `crea()` prepara un collegamento nuovo (con le sue credenziali). Se ne aprono al massimo `massimo`; chi arriva
    quando sono tutti occupati aspetta che uno si liberi."""

    def __init__(self, crea: Callable[[], Any], massimo: int = COLLEGAMENTI_MASSIMI):
        self._crea = crea
        self._massimo = massimo
        self._liberi: list[Any] = []
        self._aperti = 0                     # liberi + in uso
        self._condizione = threading.Condition()

    @property
    def aperti(self) -> int:
        return self._aperti

    def prendi(self) -> Any:
        with self._condizione:
            scadenza = time.monotonic() + 3 * ATTESA_MASSIMA
            while not self._liberi and self._aperti >= self._massimo:
                resta = scadenza - time.monotonic()
                if resta <= 0:               # tutti occupati troppo a lungo: meglio uno in più che restare fermi
                    log.warning("Tutti i collegamenti a Google sono occupati da troppo: ne apro uno in più.")
                    break
                self._condizione.wait(resta)
            if self._liberi:
                return self._liberi.pop()
            self._aperti += 1
        try:
            return self._crea()
        except BaseException:
            with self._condizione:
                self._aperti -= 1
                self._condizione.notify()
            raise

    def rendi(self, collegamento: Any, buono: bool = True) -> None:
        """Restituisce il collegamento; se non è più buono (linea caduta) lo butta: al bisogno se ne crea uno nuovo."""
        with self._condizione:
            if buono and len(self._liberi) < self._massimo:
                self._liberi.append(collegamento)
            else:
                self._aperti -= 1
            self._condizione.notify()


def esegui(collegamenti: Collegamenti, richiesta: Callable[[Any], Any],
           attendi: Callable[[float], None] = time.sleep):
    """Esegue `richiesta(collegamento)` con un collegamento tutto per sé e ne restituisce il risultato. Se la
    linea è caduta butta il collegamento e riprova con uno nuovo (fino a TENTATIVI volte); gli altri errori
    (es. 403, 404) arrivano subito a chi ha chiamato."""
    for tentativo in range(1, TENTATIVI + 1):
        collegamento = collegamenti.prendi()
        buono = False
        try:
            risultato = richiesta(collegamento).execute(num_retries=RIPROVE_GOOGLE)
            buono = True
            return risultato
        except Exception as errore:  # noqa: BLE001
            buono = not e_linea_caduta(errore)     # una risposta di Google (es. 404): il collegamento è sano
            if buono or e_attesa_scaduta(errore) or tentativo == TENTATIVI:
                raise
        finally:
            collegamenti.rendi(collegamento, buono)
        attendi(PAUSA * tentativo)
