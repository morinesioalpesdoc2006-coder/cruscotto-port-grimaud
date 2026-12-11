"""
Notifiche sul telefono – Alpes d'OC.

Come funziona (tutto gratuito, senza app di terzi):
  * docs/app/ (pubblicata da GitHub Pages) è l'app installabile ("Aggiungi alla schermata Home"): mostra il
    cruscotto e chiede il permesso per le notifiche. L'iscrizione del telefono arriva al cruscotto nel
    parametro ?iscrizione=..., e il cruscotto la salva – solo dopo la password – nel file dei dati su
    Google Drive (lo stesso dei Contrassegni), sotto la chiave "notifiche".
  * La sincronizzazione (sync_calendari.py) cerca le prenotazioni nuove, le confronta con quelle già
    segnalate (stato.json, chiave "_notifiche": solo id, niente nomi) e manda la notifica (Web Push) a
    ogni telefono iscritto. Il servizio di notifiche del telefono (Apple o Google) riceve il testo cifrato:
    lo legge solo il telefono.

Il repository è pubblico: nei log e in stato.json non si scrivono nomi di ospiti.
"""
from __future__ import annotations

import base64
import datetime as dt
import hashlib
import json
import logging
import os
from dataclasses import dataclass

log = logging.getLogger("sync.notifiche")

APP_URL = "https://morinesioalpesdoc2006-coder.github.io/sync-calendari/app/"
SOGGETTO_VAPID = "https://morinesioalpesdoc2006-coder.github.io"   # contatto chiesto da Apple e Google
CHIAVE_DATI = "notifiche"           # nel file dei dati su Drive
CHIAVE_STATO = "_notifiche"         # in stato.json
MAX_ISCRIZIONI = 10
MAX_SINGOLE = 3                     # oltre, una notifica sola che le riassume
ORIGINI_DA_SEGNALARE = {"sito", "agriturismo.it", "yesalps"}

GIORNI = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
MESI = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]


# --------------------------------------------------------------------------- #
# Iscrizioni dei telefoni
# --------------------------------------------------------------------------- #
def leggi_iscrizione(testo: str) -> dict:
    """Decodifica il parametro ?iscrizione= (JSON in base64url) mandato dall'app. Solleva ValueError se non va."""
    try:
        grezzo = base64.urlsafe_b64decode(testo + "=" * (-len(testo) % 4))
        dati = json.loads(grezzo.decode("utf-8"))
    except Exception as errore:  # noqa: BLE001
        raise ValueError("iscrizione illeggibile") from errore
    if not isinstance(dati, dict):
        raise ValueError("iscrizione illeggibile")
    endpoint, p256dh, auth = (str(dati.get(k, "")) for k in ("e", "k", "a"))
    if not endpoint.startswith("https://") or len(endpoint) > 1000 or not p256dh or not auth:
        raise ValueError("iscrizione incompleta")
    if len(p256dh) > 200 or len(auth) > 100:
        raise ValueError("iscrizione non valida")
    return {"endpoint": endpoint, "p256dh": p256dh, "auth": auth,
            "dispositivo": str(dati.get("d", ""))[:64], "nome": str(dati.get("n", ""))[:40]}


def aggiungi_iscrizione(dati: dict, iscrizione: dict, quando: str) -> bool:
    """Aggiunge il telefono ai dati; se lo stesso telefono aveva un'iscrizione vecchia, la sostituisce.

    Restituisce False se l'iscrizione c'era già (niente da salvare)."""
    sezione = dati.setdefault(CHIAVE_DATI, {})
    elenco = sezione.setdefault("iscrizioni", [])
    if any(i.get("endpoint") == iscrizione["endpoint"] for i in elenco):
        return False
    stesso = iscrizione.get("dispositivo")
    elenco = [i for i in elenco if not (stesso and i.get("dispositivo") == stesso)]
    elenco.append({**iscrizione, "aggiunta": quando})
    sezione["iscrizioni"] = elenco[-MAX_ISCRIZIONI:]
    return True


def impronta(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode()).hexdigest()[:16]


# --------------------------------------------------------------------------- #
# Novità
# --------------------------------------------------------------------------- #
@dataclass
class Novita:
    chiave: str
    titolo: str
    testo: str


def periodo_breve(inizio: dt.date, fine: dt.date) -> str:
    """'sab 12 → lun 14 dic' (il mese una volta sola se è lo stesso)."""
    primo = f"{GIORNI[inizio.weekday()]} {inizio.day}"
    if inizio.month != fine.month:
        primo += f" {MESI[inizio.month - 1]}"
    return f"{primo} → {GIORNI[fine.weekday()]} {fine.day} {MESI[fine.month - 1]}"


def chiave_voce(voce) -> str:
    """Identità di una prenotazione. Per YesAlps il numero della prenotazione: così, quando Ed assegna una
    richiesta a un alloggio, il nuovo evento non risulta una novità. Per le altre l'evento di partenza
    (`sync_origine_id`): una richiesta spostata tra quelle da confermare, o confermata, resta la stessa."""
    privato = voce.evento.get("extendedProperties", {}).get("private", {})
    if voce.origine == "yesalps" and privato.get("sync_res"):
        return f"ya:{privato['sync_res']}"
    return f"ev:{privato.get('sync_origine_id') or voce.evento.get('id', '')}"


def descrivi(voce, da_assegnare: bool = False) -> Novita:
    notti = f"{voce.notti} nott{'e' if voce.notti == 1 else 'i'}"
    chi = voce.ospite or "Ospite"
    if da_assegnare:
        return Novita(chiave_voce(voce), "Nuova richiesta da YesAlps",
                      f"{chi} · {periodo_breve(voce.inizio, voce.fine)} · {notti}. Scegli l'alloggio.")
    dove = voce.alloggio.replace("Appartamento ", "").replace("Camera ", "")
    da = {"sito": "dal sito", "agriturismo.it": "da agriturismo.it", "yesalps": "da YesAlps"}.get(voce.origine, "")
    if voce.stato == "in_attesa":
        titolo = "Nuova richiesta da confermare"
    else:
        titolo = "Nuova prenotazione"
    return Novita(chiave_voce(voce), titolo,
                  f"{chi} · {dove} · {periodo_breve(voce.inizio, voce.fine)} · {notti} {da}".strip())


def trova_novita(voci: list, richieste: list, stato: dict, completo: bool = True) -> list[Novita]:
    """Prenotazioni arrivate da fuori (sito, portali) mai segnalate prima.

    La prima volta segna tutto come già visto, senza notificare (niente valanga di vecchie richieste).
    `completo` = tutti i calendari letti: solo allora si dimenticano gli id che non ci sono più."""
    candidate = [descrivi(v) for v in voci
                 if v.origine in ORIGINI_DA_SEGNALARE and v.stato != "rifiutata"]
    candidate += [descrivi(r, da_assegnare=True) for r in richieste]
    chiavi = {n.chiave for n in candidate}
    memoria = stato.get(CHIAVE_STATO)
    if memoria is None:
        stato[CHIAVE_STATO] = {"viste": sorted(chiavi), "salutati": []}
        return []
    viste = set(memoria.get("viste", []))
    nuove, gia = [], set()
    for n in candidate:
        if n.chiave not in viste and n.chiave not in gia:
            nuove.append(n)
            gia.add(n.chiave)
    memoria["viste"] = sorted(chiavi if completo else chiavi | viste)
    return nuove


def trova_scadute(voci: list, richieste: list, stato: dict, adesso: dt.datetime,
                  giorni: int = 7) -> list[Novita]:
    """Richieste ancora da confermare dopo `giorni` giorni dall'arrivo: un promemoria per ciascuna, una
    volta sola (chiavi in stato["_notifiche"]["scadute"]). Anche la prima volta: sono proprio quelle
    rimaste indietro."""
    memoria = stato.setdefault(CHIAVE_STATO, {"viste": [], "salutati": []})
    gia = set(memoria.get("scadute", []))
    in_attesa = [(v, False) for v in voci if v.stato == "in_attesa"] + [(r, True) for r in richieste]
    in_attesa = [(v, assegnare) for v, assegnare in in_attesa if v.fine > adesso.date()]
    scadute, chiavi = [], set()
    for v, assegnare in in_attesa:
        chiave = chiave_voce(v)
        chiavi.add(chiave)
        ricevuta = getattr(v, "ricevuta", None)
        if not ricevuta or adesso - ricevuta < dt.timedelta(days=giorni) or chiave in gia:
            continue
        gia.add(chiave)
        dove = "alloggio da scegliere" if assegnare else v.alloggio.replace("Appartamento ", "").replace("Camera ", "")
        attesa = (adesso - ricevuta).days
        scadute.append(Novita(chiave, f"Richiesta in attesa da {attesa} giorni",
                              f"{v.ospite or 'Ospite'} · {dove} · {periodo_breve(v.inizio, v.fine)}. "
                              "Confermala o rifiutala."))
    memoria["scadute"] = sorted(gia & chiavi)      # dimentica quelle già gestite
    return scadute


def messaggi_da_inviare(novita: list[Novita], riepilogo: str = "novità da gestire") -> list[dict]:
    if len(novita) <= MAX_SINGOLE:
        return [{"titolo": n.titolo, "testo": n.testo, "tag": n.chiave} for n in novita]
    return [{"titolo": f"{len(novita)} {riepilogo}",
             "testo": "\n".join(n.testo for n in novita[:MAX_SINGOLE]) + f"\n… e altre {len(novita) - MAX_SINGOLE}",
             "tag": "riepilogo-" + riepilogo.split()[0]}]


# --------------------------------------------------------------------------- #
# Invio
# --------------------------------------------------------------------------- #
def invia(iscrizione: dict, messaggio: dict, chiave_privata: str) -> str:
    """Manda una notifica a un telefono. Restituisce 'ok', 'scaduta' (telefono disiscritto) o 'errore'."""
    from pywebpush import WebPushException, webpush

    try:
        webpush(subscription_info={"endpoint": iscrizione["endpoint"],
                                   "keys": {"p256dh": iscrizione["p256dh"], "auth": iscrizione["auth"]}},
                data=json.dumps(messaggio, ensure_ascii=False),
                vapid_private_key=chiave_privata, vapid_claims={"sub": SOGGETTO_VAPID},
                ttl=24 * 3600, headers={"Urgency": "high"}, timeout=20)
        return "ok"
    except WebPushException as errore:
        codice = getattr(errore.response, "status_code", None)
        if codice in (404, 410):
            return "scaduta"
        log.warning("Notifica non inviata (codice %s).", codice)
        return "errore"
    except Exception as errore:  # noqa: BLE001
        log.warning("Notifica non inviata (%s).", type(errore).__name__)
        return "errore"


def chiave_privata(config: dict) -> str:
    return os.environ.get("VAPID_PRIVATE_KEY") or config.get(CHIAVE_DATI, {}).get("vapid_privata", "")


def leggi_iscrizioni(config: dict) -> list[dict]:
    import contrassegni

    id_drive = os.environ.get("NOTIFICHE_DRIVE_ID") or config.get("contrassegni", {}).get("drive_id")
    if not id_drive:
        log.warning("Notifiche: manca l'id del file su Drive (NOTIFICHE_DRIVE_ID o [contrassegni] drive_id).")
        return []
    dati = contrassegni.ArchivioDrive(id_drive, config.get("generale", {}).get("credenziali_google")).carica()
    return list(dati.get(CHIAVE_DATI, {}).get("iscrizioni", []))


def controlla_e_invia(google, config: dict, stato: dict, oggi: dt.date, tz, dry_run: bool = False) -> list[str]:
    """Passo della sincronizzazione: trova le novità e le manda ai telefoni iscritti. Righe di log senza nomi."""
    privata = chiave_privata(config)
    if not privata:
        return []                       # notifiche non attivate
    import prenotazioni as pr

    mesi = int(config.get("generale", {}).get("mesi_avanti", 18))
    fino = oggi + dt.timedelta(days=31 * mesi)
    voci, errori = pr.elenca(google, config, oggi, fino, tz)
    try:
        richieste = pr.richieste_da_assegnare(google, config, oggi, fino, tz)
    except Exception:  # noqa: BLE001
        richieste, errori = [], errori + ["richieste"]
    novita = trova_novita(voci, richieste, stato, completo=not errori)
    giorni = pr.GIORNI_SCADENZA
    promemoria = [] if errori else trova_scadute(voci, richieste, stato, dt.datetime.now(tz), giorni)
    da_gestire = sum(1 for v in voci if v.stato == "in_attesa") + len(richieste)

    iscrizioni = leggi_iscrizioni(config)
    memoria = stato[CHIAVE_STATO]
    salutati = set(memoria.get("salutati", []))
    righe: list[str] = []
    if dry_run:
        return [f"Notifiche (prova): {len(novita)} novità, {len(promemoria)} richieste in attesa da "
                f"{giorni} giorni, {len(iscrizioni)} telefoni iscritti."]

    inviate = scadute = 0
    for iscrizione in iscrizioni:
        messaggi = messaggi_da_inviare(novita) + messaggi_da_inviare(promemoria, "richieste in attesa da tempo")
        if impronta(iscrizione["endpoint"]) not in salutati:
            messaggi.insert(0, {"titolo": "Notifiche attive",
                                "testo": "Da ora ti avviso qui quando arriva una nuova prenotazione o richiesta.",
                                "tag": "benvenuto"})
        for messaggio in messaggi:
            esito = invia(iscrizione, {**messaggio, "conteggio": da_gestire, "apri": "prenotazioni"}, privata)
            if esito == "scaduta":
                scadute += 1
                break
            inviate += esito == "ok"
        else:
            salutati.add(impronta(iscrizione["endpoint"]))
    memoria["salutati"] = sorted(salutati & {impronta(i["endpoint"]) for i in iscrizioni})

    if novita or promemoria or inviate or scadute:
        righe.append(f"🔔 Notifiche: {len(novita)} novità, {len(promemoria)} promemoria (attesa oltre {giorni} "
                     f"giorni), {inviate} inviate a {len(iscrizioni)} telefoni"
                     + (f", {scadute} iscrizioni scadute" if scadute else "") + ".")
    return righe
