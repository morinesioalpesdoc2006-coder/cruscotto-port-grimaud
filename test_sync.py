"""Test offline: python -m unittest test_sync.py"""
import datetime as dt
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from zoneinfo import ZoneInfo

import sync_calendari as s

TZ = ZoneInfo("Europe/Rome")
OGGI = dt.date(2026, 12, 1)


class GoogleFinto:
    def __init__(self, eventi):
        self.eventi = {e["id"]: e for e in eventi}
        self.contatore = 0

    def elenca(self, cal, da, a):
        return list(self.eventi.values())

    def crea(self, cal, corpo):
        self.contatore += 1
        ev = dict(corpo, id=f"nuovo{self.contatore}")
        self.eventi[ev["id"]] = ev
        return ev

    def aggiorna(self, cal, eid, corpo):
        self.eventi[eid].update(corpo)
        return self.eventi[eid]

    def elimina(self, cal, eid):
        del self.eventi[eid]

    def cerca(self, cal, chiave, valore):
        return [e for e in self.eventi.values()
                if e.get("extendedProperties", {}).get("private", {}).get(chiave) == valore]


def ev(eid, inizio, fine, titolo="Rossi"):
    return {"id": eid, "summary": titolo, "start": {"date": inizio}, "end": {"date": fine}}


ICS_AIRBNB = """BEGIN:VCALENDAR\r
VERSION:2.0\r
PRODID:-//Airbnb Inc//Hosting Calendar 1.0//EN\r
BEGIN:VEVENT\r
UID:airbnb-1\r
DTSTART;VALUE=DATE:20261220\r
DTEND;VALUE=DATE:20261223\r
SUMMARY:Reserved\r
DESCRIPTION:Reservation URL: https://www.airbnb.com/hosting/reservations/details/HMABCD1234\\nPhone Number\r
  (Last 4 Digits): 1234\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:airbnb-eco\r
DTSTART;VALUE=DATE:20261205\r
DTEND;VALUE=DATE:20261207\r
SUMMARY:Reserved\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:airbnb-blocco\r
DTSTART;VALUE=DATE:20270115\r
DTEND;VALUE=DATE:20270120\r
SUMMARY:Airbnb (Not available)\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:abc@portgrimaud-sync\r
DTSTART;VALUE=DATE:20270101\r
DTEND;VALUE=DATE:20270103\r
SUMMARY:Non disponibile\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:airbnb-annullata\r
STATUS:CANCELLED\r
DTSTART;VALUE=DATE:20261228\r
DTEND;VALUE=DATE:20261230\r
END:VEVENT\r
END:VCALENDAR\r
"""


class TestSync(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name, "fuso_orario": "Europe/Rome"}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "airbnb_ical_url": "https://x"}

    def tearDown(self):
        self.tmp.cleanup()

    def esegui(self, google, stato, ics=ICS_AIRBNB, **kw):
        return s.sincronizza_alloggio(self.alloggio, google, stato, self.generale, OGGI,
                                      scarica=lambda url: ics, **kw)

    def test_lettura_ics_con_ripiegamento_e_orari_utc(self):
        testo = "BEGIN:VEVENT\nUID:1\nDTSTART:20261210T230000Z\nDTEND:20261212T090000Z\nSUMMARY:Lunga\n  riga\nEND:VEVENT"
        (p,) = s.leggi_ics(testo, "x", TZ)
        self.assertEqual((p.inizio, p.fine, p.titolo), (dt.date(2026, 12, 11), dt.date(2026, 12, 12), "Lunga riga"))

    def test_import_airbnb_gia_confermata(self):
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07"), ev("g2", "2026-12-10", "2026-12-12")])
        esito = self.esegui(google, {})
        importati = [e for e in google.eventi.values() if e.get("extendedProperties")]
        # importa solo airbnb-1: l'eco, la data chiusa a mano, il nostro blocco e l'annullata sono ignorati
        (importato,) = importati
        self.assertEqual((importato["start"]["date"], importato["status"], importato["transparency"]),
                         ("2026-12-20", "confirmed", "opaque"))
        self.assertEqual(importato["summary"], "Airbnb – HMABCD1234")
        privato = importato["extendedProperties"]["private"]
        self.assertEqual((privato["sync_source"], privato["sync_stato"], privato["sync_codice"]),
                         ("airbnb", "confermata", "HMABCD1234"))
        self.assertEqual(len(esito.notti), 2 + 2 + 3)             # Airbnb chiude subito le date
        feed = (Path(self.tmp.name) / "f.ics").read_text()
        self.assertEqual(feed.count("BEGIN:VEVENT"), 2)          # solo prenotazioni native, non quelle di Airbnb
        self.assertNotIn("Rossi", feed)                            # nessun nome ospite nel feed
        self.assertNotIn("HMABCD1234", "\n".join(esito.messaggi))  # registro pubblico: niente codici
        self.assertFalse(esito.errori)

    def test_codice_e_blocchi(self):
        (p,) = [x for x in s.leggi_ics(ICS_AIRBNB, "airbnb", TZ) if x.uid == "airbnb-1"]
        self.assertEqual(p.codice, "HMABCD1234")
        (blocco,) = [x for x in s.leggi_ics(ICS_AIRBNB, "airbnb", TZ) if x.uid == "airbnb-blocco"]
        self.assertTrue(s.solo_blocco(blocco))
        self.assertFalse(s.solo_blocco(p))

    def test_spostamento_e_annullamento(self):
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07")])
        stato = {}
        self.esegui(google, stato)
        # Airbnb sposta la prenotazione
        spostata = ICS_AIRBNB.replace("20261220", "20261221").replace("20261223", "20261224")
        esito = self.esegui(google, stato, ics=spostata)
        self.assertIn("spostata", "\n".join(esito.messaggi))
        (importato,) = [e for e in google.eventi.values() if e.get("extendedProperties")]
        self.assertEqual((importato["start"]["date"], importato["end"]["date"]), ("2026-12-21", "2026-12-24"))
        # poi viene annullata su Airbnb
        parti = ICS_AIRBNB.split("BEGIN:VEVENT")
        vuoto_tranne_eco = parti[0] + "BEGIN:VEVENT" + parti[2]
        esito = self.esegui(google, stato, ics=vuoto_tranne_eco + "END:VCALENDAR\r\n")
        self.assertTrue(any("annullata" in m for m in esito.messaggi))
        self.assertFalse(any(e.get("extendedProperties") for e in google.eventi.values()))

    def test_feed_vuoto_non_cancella_in_blocco(self):
        google = GoogleFinto([])
        stato = {}
        doppio = ICS_AIRBNB.replace("END:VCALENDAR", "BEGIN:VEVENT\r\nUID:airbnb-2\r\nDTSTART;VALUE=DATE:20270201\r\n"
                                  "DTEND;VALUE=DATE:20270205\r\nEND:VEVENT\r\nEND:VCALENDAR")
        self.esegui(google, stato, ics=doppio)
        esito = self.esegui(google, stato, ics="BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n")
        self.assertTrue(esito.errori)
        self.assertEqual(sum(1 for e in google.eventi.values() if e.get("extendedProperties")), 3)

    def test_download_fallito_non_blocca_il_feed(self):
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07")])

        def errore(url):
            raise ValueError("offline")

        esito = s.sincronizza_alloggio(self.alloggio, google, {}, self.generale, OGGI, scarica=errore)
        self.assertTrue(esito.errori)
        self.assertTrue((Path(self.tmp.name) / "f.ics").exists())

    def test_dry_run_non_scrive(self):
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07")])
        self.esegui(google, {}, dry_run=True)
        self.assertEqual(len(google.eventi), 1)
        self.assertFalse((Path(self.tmp.name) / "f.ics").exists())

    def test_eventi_disponibili_e_orari(self):
        trasparente = dict(ev("t", "2026-12-05", "2026-12-06"), transparency="transparent")
        orario = {"id": "o", "start": {"dateTime": "2026-12-08T15:00:00+01:00"},
                  "end": {"dateTime": "2026-12-10T10:00:00+01:00"}}
        self.assertIsNone(s.da_evento_google(trasparente, TZ))
        p = s.da_evento_google(orario, TZ)
        self.assertEqual(list(p.notti()), [dt.date(2026, 12, 8), dt.date(2026, 12, 9)])

    def test_feed_non_riscritto_se_invariato(self):
        percorso = Path(self.tmp.name) / "x.ics"
        p = [s.Prenotazione(dt.date(2026, 12, 5), dt.date(2026, 12, 7), "u", google_id="g")]
        self.assertTrue(s.scrivi_feed_se_cambiato(percorso, s.genera_ics(p, "c")))
        self.assertFalse(s.scrivi_feed_se_cambiato(
            percorso, s.genera_ics(p, "c", adesso=dt.datetime(2030, 1, 1, tzinfo=dt.timezone.utc))))


class TestRichiesteDalSito(unittest.TestCase):
    """Regola di Ed (7/12/2026): una richiesta da confermare non chiude le date da nessuna parte; si
    chiudono solo quando Ed la conferma, dopo l'accredito della caparra."""

    def evento(self, **altro):
        return dict(ev("r1", "2026-12-30", "2027-01-03", "[RICHIESTA] Isabella"), status="tentative",
                    created="2026-11-30T18:05:00.000Z", cal="x",
                    creator={"email": "booking-calendar-bot@alpesdoc-sito.iam.gserviceaccount.com"}, **altro)

    def esegui(self, google, **opzioni):
        with tempfile.TemporaryDirectory() as cartella:
            return s.sincronizza_alloggio(
                {"nome": "Isabella", "google_calendar_id": "x", "feed_file": "f.ics"},
                google, {}, {"cartella_feed": cartella}, OGGI, **opzioni)

    def test_richiesta_in_attesa_non_blocca(self):
        p = s.da_evento_google(self.evento(), TZ)
        self.assertEqual((p.inizio, p.fine, p.stato), (dt.date(2026, 12, 30), dt.date(2027, 1, 3), s.STATO_IN_ATTESA))
        self.assertFalse(p.blocca())
        self.assertEqual(self.esegui(GoogleFinto([self.evento()])).notti, set())

    def test_confermata_blocca(self):
        confermata = self.evento(extendedProperties={"private": {"sync_stato": "confermata"}})
        self.assertEqual(len(self.esegui(GoogleFinto([confermata])).notti), 4)

    def test_rifiutata_non_blocca(self):
        rifiutata = self.evento(transparency="transparent", extendedProperties={"private": {"sync_stato": "rifiutata"}})
        self.assertEqual(self.esegui(GoogleFinto([rifiutata])).notti, set())

    def test_spostata_tra_le_richieste_una_volta_sola(self):
        """Il sito conta come occupato ogni evento dell'alloggio: la richiesta passa nel calendario delle
        richieste (copia, poi cancellazione). Se la cancellazione non era riuscita, niente seconda copia."""
        import prenotazioni as pr
        g = GoogleCalendariMultipli([self.evento()])
        esito = self.esegui(g, cal_richieste="rich", richieste=[])
        (copia,) = g.eventi.values()
        privato = copia["extendedProperties"]["private"]
        self.assertEqual((copia["cal"], copia["status"], copia["transparency"]), ("rich", "tentative", "transparent"))
        self.assertEqual((privato["sync_alloggio"], privato["sync_stato"], privato["sync_origine_id"],
                          privato["sync_source"], privato["sync_ricevuta"]),
                         ("Isabella", "in_attesa", "r1", "sito", "2026-11-30T18:05:00.000Z"))
        self.assertEqual((esito.notti, esito.errori), (set(), []))
        self.assertIn("date libere finché non la confermi", esito.messaggi[0])
        self.assertNotIn("Isabella -", " ".join(esito.messaggi))       # registro pubblico: niente nomi
        g.eventi["r1"] = self.evento()                                    # cancellazione non riuscita
        self.esegui(g, cal_richieste="rich", richieste=[copia])
        self.assertEqual([e["cal"] for e in g.eventi.values()], ["rich"])
        g.eventi["r1"] = self.evento()                                    # calendario delle richieste illeggibile
        esito = self.esegui(g, cal_richieste="rich", richieste=None)
        self.assertIn("non leggibile", esito.errori[0])
        self.assertIn("r1", g.eventi)
        del g.eventi["r1"]
        # Il cruscotto la mostra come richiesta di Isabella, ricevuta quando il sito l'ha scritta
        config = {"generale": {"calendario_richieste": "rich"},
                  "alloggi": [{"nome": "Isabella", "google_calendar_id": "x", "feed_file": "f.ics"}]}
        (v,), errori = pr.elenca(g, config, OGGI, OGGI, TZ)
        self.assertEqual((v.alloggio, v.stato, v.origine, v.ospite, errori), ("Isabella", "in_attesa", "sito",
                                                                              "Isabella", []))
        self.assertEqual(v.ricevuta, dt.datetime(2026, 11, 30, 19, 5, tzinfo=TZ))
        # Conferma (caparra arrivata): torna nel calendario dell'alloggio e chiude le date ovunque
        pr.conferma(g, v, config)
        (confermata,) = g.eventi.values()
        privato = confermata["extendedProperties"]["private"]
        self.assertEqual((confermata["cal"], confermata["status"], confermata["transparency"]),
                         ("x", "confirmed", "opaque"))
        self.assertEqual((privato["sync_stato"], privato["sync_origine_id"], privato["sync_ricevuta"]),
                         ("confermata", "r1", "2026-11-30T18:05:00.000Z"))
        self.assertNotIn("sync_alloggio", privato)
        self.assertTrue(confermata["summary"].startswith("[CONFERMATA]"))
        esito = self.esegui(g, cal_richieste="rich", richieste=[])
        self.assertEqual((len(esito.notti), esito.messaggi), (4, []))


ICS_UNA = ICS_AIRBNB.split("BEGIN:VEVENT")[0] + "BEGIN:VEVENT" + ICS_AIRBNB.split("BEGIN:VEVENT")[1] + "END:VCALENDAR\r\n"


class TestStatiAirbnb(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "airbnb_ical_url": "https://x"}

    def tearDown(self):
        self.tmp.cleanup()

    def esegui(self, google, **kw):
        return s.sincronizza_alloggio(self.alloggio, google, {}, self.generale, OGGI, scarica=lambda u: ICS_UNA, **kw)

    def test_import_confermato_e_annullata_non_ricreata(self):
        import prenotazioni as pr
        google = GoogleFinto([])
        esito = self.esegui(google)
        (evento,) = google.eventi.values()
        self.assertEqual(evento["status"], "confirmed")
        self.assertIn("nuova prenotazione da Airbnb", esito.messaggi[0])
        self.assertEqual(len(esito.notti), 3)            # già confermata: chiude le date
        voce = pr.voce_da_evento(self.alloggio, evento, TZ)
        self.assertEqual((voce.origine_leggibile, voce.stato), ("Airbnb", "confermata"))
        pr.rifiuta(google, voce, annullata=True)
        esito = self.esegui(google)
        self.assertEqual(len(google.eventi), 1)          # non ricreata
        self.assertEqual(esito.notti, set())             # e non blocca nulla
        self.assertFalse(esito.messaggi)

    def test_con_calendario_delle_richieste_va_nell_alloggio(self):
        g = GoogleCalendariMultipli([])
        esito = self.esegui(g, cal_richieste="rich", richieste=[])
        (evento,) = g.eventi.values()
        self.assertEqual((evento["cal"], evento["status"]), ("cal", "confirmed"))
        self.assertEqual(len(esito.notti), 3)
        esito = self.esegui(g, cal_richieste="rich", richieste=None)   # richieste illeggibili: Airbnb si legge lo stesso
        self.assertEqual((len(g.eventi), esito.messaggi), (1, []))


class GoogleCalendariMultipli(GoogleFinto):
    """Come GoogleFinto, ma ricorda in quale calendario sta ogni evento (default "cal")."""

    def elenca(self, cal, da, a):
        return [e for e in self.eventi.values() if e.get("cal", "cal") == cal]

    def crea(self, cal, corpo):
        return super().crea(cal, dict(corpo, cal=cal))

    def cerca(self, cal, chiave, valore):
        return [e for e in super().cerca(cal, chiave, valore) if e.get("cal", "cal") == cal]


class TestArchivio(unittest.TestCase):
    """Rifiutate/annullate escono dal calendario dell'alloggio: il sito conta come occupato ogni evento lì."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name, "calendario_archivio": "arc"}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "airbnb_ical_url": "https://x"}

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, google, rifiutate):
        return s.sincronizza_alloggio(self.alloggio, google, {}, self.generale, OGGI,
                                      scarica=lambda u: ICS_UNA, rifiutate_airbnb=rifiutate)

    def test_rifiuto_dal_cruscotto_sposta_in_archivio(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([dict(EVENTO_SITO, cal="i")])
        config = {"generale": self.generale, "alloggi": [{"nome": "Appartamento Isabella", "google_calendar_id": "i"}]}
        (v,), _ = pr.elenca(g, config, OGGI, OGGI, TZ)
        pr.rifiuta(g, v, archivio=pr.calendario_archivio(config))
        self.assertEqual(pr.elenca(g, config, OGGI, OGGI, TZ)[0], [])        # alloggio libero (anche per il sito)
        (archiviato,) = g.eventi.values()
        self.assertEqual(archiviato["cal"], "arc")
        self.assertEqual(archiviato["summary"], "[RIFIUTATA] Appartamento Isabella - Mario Rossi")
        (a,) = pr.archiviate(g, config, OGGI, OGGI, TZ)
        self.assertEqual((a.alloggio, a.stato, a.ospite, a.email), ("Appartamento Isabella", "rifiutata",
                                                                     "Mario Rossi", "mario@example.com"))

    def test_titolo_archivio_indica_alloggio(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([dict(ev("x", "2026-12-10", "2026-12-12", "Paolo Gallo"), cal="cal")])
        (v,), _ = pr.elenca(g, {"alloggi": [self.alloggio]}, OGGI, OGGI, TZ)
        pr.rifiuta(g, v, annullata=True, archivio="arc")
        self.assertEqual(g.eventi["nuovo1"]["summary"], "[ANNULLATA] Paolo Gallo (Camera)")
        (a,) = pr.archiviate(g, {"generale": self.generale}, OGGI, OGGI, TZ)
        self.assertEqual((a.alloggio, a.titolo, a.ospite), ("Camera", "Paolo Gallo", "Paolo Gallo"))

    def test_airbnb_annullata_non_torna(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([])
        self.sync(g, set())
        (evento,) = g.eventi.values()
        pr.rifiuta(g, pr.voce_da_evento(self.alloggio, evento, TZ), annullata=True, archivio="arc")
        rifiutate = s.uid_rifiutate_airbnb(g, self.generale)
        self.assertEqual(rifiutate, {"airbnb-1"})
        esito = self.sync(g, rifiutate)
        self.assertEqual([e["cal"] for e in g.eventi.values()], ["arc"])    # non reimportata
        self.assertEqual((esito.notti, esito.messaggi, esito.errori), (set(), [], []))

    def test_archivio_illeggibile_salta_import(self):
        g = GoogleCalendariMultipli([])
        g.cerca = lambda *a: (_ for _ in ()).throw(RuntimeError("rete"))
        rifiutate = s.uid_rifiutate_airbnb(g, self.generale)
        self.assertIsNone(rifiutate)
        esito = self.sync(g, rifiutate)
        self.assertFalse(g.eventi)
        self.assertIn("archivio non leggibile", esito.errori[0])
        self.assertEqual(s.uid_rifiutate_airbnb(g, {}), set())         # archivio non configurato


EVENTO_SITO = {
    "id": "booking7e", "status": "tentative", "summary": "[RICHIESTA] Appartamento Isabella - Mario Rossi",
    "creator": {"email": "booking-calendar-bot@alpesdoc-sito.iam.gserviceaccount.com"},
    "start": {"date": "2026-12-30"}, "end": {"date": "2027-01-03"},
    "description": "Richiesta di Prenotazione\nRiferimento: ALPESDOC-X\nOSPITE\nNome: Mario Rossi\n"
                   "Email: mario@example.com\nTelefono: +39 333 0000000\nDETTAGLI\nOspiti: 3\n"
                   "Prezzo: €560.00\n\nNote: Cagnolino",
}


class TestCruscotto(unittest.TestCase):
    def setUp(self):
        self.config = {"alloggi": [{"nome": "Isabella", "google_calendar_id": "i"},
                                   {"nome": "Anemone", "google_calendar_id": "a"}]}

    def google(self, *eventi):
        g = GoogleFinto(list(eventi))
        g.elenca = lambda cal, da, a: [e for e in g.eventi.values() if e.get("cal", "i") == cal]
        return g

    def test_lettura_richiesta_dal_sito(self):
        import prenotazioni as pr
        (v,), errori = pr.elenca(self.google(dict(EVENTO_SITO)), self.config, OGGI, OGGI, TZ)
        self.assertFalse(errori)
        self.assertEqual((v.alloggio, v.stato, v.origine_leggibile), ("Isabella", "in_attesa", "Sito web"))
        self.assertEqual((v.ospite, v.email, v.telefono, v.ospiti, v.prezzo, v.note, v.notti),
                         ("Mario Rossi", "mario@example.com", "+39 333 0000000", "3", "€560.00", "Cagnolino", 4))
        self.assertTrue(pr.link_email(v, True).startswith("mailto:mario%40example.com?subject="))

    def test_conferma_e_annulla(self):
        import prenotazioni as pr
        g = self.google(dict(EVENTO_SITO))
        (v,), _ = pr.elenca(g, self.config, OGGI, OGGI, TZ)
        pr.conferma(g, v)
        (v,), _ = pr.elenca(g, self.config, OGGI, OGGI, TZ)
        self.assertEqual(v.stato, "confermata")
        self.assertEqual(g.eventi["booking7e"]["summary"], "[CONFERMATA] Appartamento Isabella - Mario Rossi")
        self.assertEqual(g.eventi["booking7e"]["status"], "confirmed")
        pr.rifiuta(g, v, annullata=True)
        (v,), _ = pr.elenca(g, self.config, OGGI, OGGI, TZ)
        self.assertEqual(v.stato, "rifiutata")
        self.assertTrue(g.eventi["booking7e"]["summary"].startswith("[ANNULLATA] Appartamento"))
        self.assertIsNone(s.da_evento_google(g.eventi["booking7e"], TZ).blocca() or None)

    def test_nuova_e_conflitti(self):
        import prenotazioni as pr
        g = self.google(dict(EVENTO_SITO))
        isabella = self.config["alloggi"][0]
        # una richiesta in attesa non occupa: le date restano prenotabili finché Ed non la conferma
        self.assertEqual(pr.libero(g, isabella, dt.date(2027, 1, 2), dt.date(2027, 1, 5), TZ), [])
        (richiesta,), _ = pr.elenca(g, self.config, OGGI, OGGI, TZ)
        pr.conferma(g, richiesta)
        self.assertTrue(pr.libero(g, isabella, dt.date(2027, 1, 2), dt.date(2027, 1, 5), TZ))
        self.assertFalse(pr.libero(g, isabella, dt.date(2027, 1, 3), dt.date(2027, 1, 5), TZ))
        pr.nuova(g, isabella, dt.date(2027, 1, 2), dt.date(2027, 1, 5), "Anna Neri", email="a@example.com")
        voci, _ = pr.elenca(g, self.config, OGGI, OGGI, TZ)
        self.assertEqual(len(voci), 2)
        self.assertTrue(all(v.conflitto for v in voci))
        anna = [v for v in voci if v.ospite == "Anna Neri"][0]
        self.assertEqual((anna.stato, anna.origine_leggibile, anna.email), ("confermata", "Cruscotto", "a@example.com"))
        with self.assertRaises(ValueError):
            pr.nuova(g, isabella, dt.date(2027, 1, 5), dt.date(2027, 1, 5), "X")

    def test_nuova_da_confermare_va_tra_le_richieste(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([])
        isabella = self.config["alloggi"][0]
        attesa = pr.nuova(g, isabella, dt.date(2027, 2, 1), dt.date(2027, 2, 3), "Bea Riva", confermata=False,
                          richieste="rich")
        privato = attesa["extendedProperties"]["private"]
        self.assertEqual((attesa["cal"], attesa["status"], attesa["transparency"], privato["sync_alloggio"]),
                         ("rich", "tentative", "transparent", "Isabella"))
        subito = pr.nuova(g, isabella, dt.date(2027, 2, 1), dt.date(2027, 2, 3), "Bea Riva", richieste="rich")
        self.assertEqual((subito["cal"], subito["transparency"]), ("i", "opaque"))
        self.assertNotIn("sync_alloggio", subito["extendedProperties"]["private"])


class TestModificaEContatti(unittest.TestCase):
    """Pulsanti Modifica, Scrivi e Chiama della scheda; scadenza dei 7 giorni."""

    def setUp(self):
        self.config = {"generale": {"calendario_richieste": "rich"},
                       "alloggi": [{"nome": "Appartamento Isabella", "google_calendar_id": "i"},
                                   {"nome": "Camera Anemone", "google_calendar_id": "a"}]}

    def voci(self, g):
        import prenotazioni as pr
        return pr.elenca(g, self.config, OGGI, OGGI, TZ)[0]

    def test_aggiorna_descrizione_cambia_solo_le_righe_giuste(self):
        import prenotazioni as pr
        descrizione = EVENTO_SITO["description"]
        nuova = pr.aggiorna_descrizione(descrizione, {"Telefono": "+39 347 1112223", "Ospiti": "4",
                                                      "Prezzo": "", "Email": "nuova@example.com",
                                                      "Note": "Due cani\nArrivo tardi"})
        self.assertIn("Riferimento: ALPESDOC-X", nuova)                 # il resto non si tocca
        self.assertIn("Telefono: +39 347 1112223", nuova)
        self.assertIn("Ospiti: 4", nuova)
        self.assertIn("Email: nuova@example.com", nuova)
        self.assertNotIn("Prezzo", nuova)                               # vuoto = riga tolta
        self.assertTrue(nuova.endswith("\n\nNote: Due cani\nArrivo tardi"))
        self.assertNotIn("Cagnolino", nuova)
        aggiunta = pr.aggiorna_descrizione("Nome: Paolo Gallo", {"Telefono": "333 1", "Note": "Ciao"})
        self.assertEqual(aggiunta, "Nome: Paolo Gallo\nTelefono: 333 1\n\nNote: Ciao")

    def test_modifica_richiesta_resta_tra_le_richieste(self):
        import prenotazioni as pr
        richiesta = dict(EVENTO_SITO, cal="rich", extendedProperties={"private": {
            "sync_alloggio": "Appartamento Isabella", "sync_stato": "in_attesa", "sync_origine_id": "booking7e"}})
        g = GoogleCalendariMultipli([richiesta])
        (v,) = self.voci(g)
        pr.modifica(g, v, self.config, alloggio="Camera Anemone", inizio=dt.date(2027, 1, 2),
                    fine=dt.date(2027, 1, 6), campi={"Nome": "Mario Bianchi", "Ospiti": "2"})
        (e,) = g.eventi.values()
        self.assertEqual((e["id"], e["cal"]), ("booking7e", "rich"))     # stesso evento: date ancora libere
        self.assertEqual(e["extendedProperties"]["private"]["sync_alloggio"], "Camera Anemone")
        self.assertEqual(e["summary"], "[RICHIESTA] Camera Anemone - Mario Bianchi")
        self.assertEqual((e["start"], e["end"]), ({"date": "2027-01-02"}, {"date": "2027-01-06"}))
        (v,) = self.voci(g)
        self.assertEqual((v.alloggio, v.ospite, v.ospiti, v.notti), ("Camera Anemone", "Mario Bianchi", "2", 4))

    def test_modifica_confermata_cambia_alloggio(self):
        import prenotazioni as pr
        confermata = dict(EVENTO_SITO, cal="i", status="confirmed", created="2026-11-30T18:05:00.000Z",
                          summary="[CONFERMATA] Appartamento Isabella - Mario Rossi",
                          extendedProperties={"private": {"sync_stato": "confermata"}})
        g = GoogleCalendariMultipli([confermata])
        (v,) = self.voci(g)
        pr.modifica(g, v, self.config, alloggio="Camera Anemone")
        (e,) = g.eventi.values()
        privato = e["extendedProperties"]["private"]
        self.assertEqual((e["cal"], e["status"], e["summary"]),
                         ("a", "confirmed", "[CONFERMATA] Camera Anemone - Mario Rossi"))
        self.assertEqual((privato["sync_stato"], privato["sync_origine_id"], privato["sync_ricevuta"]),
                         ("confermata", "booking7e", "2026-11-30T18:05:00.000Z"))
        with self.assertRaises(ValueError):
            pr.modifica(g, self.voci(g)[0], self.config, inizio=dt.date(2027, 1, 5), fine=dt.date(2027, 1, 5))

    def test_scrivi_e_chiama(self):
        import prenotazioni as pr
        (v,) = self.voci(GoogleCalendariMultipli([dict(EVENTO_SITO, cal="i")]))
        scrivi = pr.link_scrivi(v)
        self.assertTrue(scrivi.startswith("https://outlook.office.com/mail/deeplink/compose?to=mario%40example.com"))
        self.assertIn("subject=Alpes%20d%27OC%20%E2%80%93%20Appartamento%20Isabella%2C%20dal%2030/12/2026", scrivi)
        self.assertIn("body=Gentile%20Mario%2C", scrivi)
        self.assertTrue(pr.link_scrivi(v, programma="mailto").startswith("mailto:mario%40example.com?subject="))
        self.assertEqual(pr.link_chiama("+39 333 000 0000"), "tel:+393330000000")
        self.assertEqual(pr.link_chiama("(0171) 99.88.77"), "tel:0171998877")
        self.assertEqual((pr.link_chiama(""), pr.link_chiama("123")), ("", ""))
        self.assertEqual(pr.MITTENTE_PREDEFINITO, "")    # la casella vera sta solo in config.toml (repo pubblico)

    def test_contatti_una_riga_per_persona(self):
        import dataclasses
        import prenotazioni as pr
        (v,) = self.voci(GoogleCalendariMultipli([dict(EVENTO_SITO, cal="i")]))
        ora = dt.datetime(2026, 12, 9, 10, 0, tzinfo=TZ)
        ultima = dataclasses.replace(v, ricevuta=ora - dt.timedelta(days=1))
        prima = dataclasses.replace(v, ricevuta=ora - dt.timedelta(days=30), stato="rifiutata", telefono="")
        anna = dataclasses.replace(v, ospite="ANNA NERI", email="", telefono="+39 347 111 2223",
                                   alloggio="Isotta", ricevuta=ora - dt.timedelta(days=5))
        blocco = dataclasses.replace(v, ospite="", email="", telefono="")
        luca = dataclasses.replace(v, ospite="Luca Bianchi", email="Luca@Example.com", telefono="", ricevuta=ora)
        righe = pr.contatti([prima, ultima, anna, blocco, luca])
        self.assertEqual([(r["Nome"], r["Cognome"]) for r in righe], [("Luca", "Bianchi"), ("Mario", "Rossi"),
                                                                      ("Anna", "Neri")])
        luca_r, mario, anna_r = righe
        self.assertEqual((luca_r["Email"], luca_r["Alloggio"], luca_r["Stato"]),
                         ("luca@example.com", "Appartamento Isabella", "Da confermare"))
        self.assertEqual((mario["Richieste"], mario["Stato"], mario["Cellulare"], mario["Città"]),
                         (2, "Da confermare", "+39 333 0000000", ""))
        self.assertEqual((anna_r["Cellulare"], anna_r["Email"], anna_r["Alloggio"]), ("+39 347 111 2223", "", "Isotta"))
        self.assertNotIn("_ordine", mario)

    def test_scadenza_sette_giorni(self):
        import prenotazioni as pr
        (v,) = self.voci(GoogleCalendariMultipli([dict(EVENTO_SITO, cal="i", created="2026-11-30T18:05:00.000Z")]))
        self.assertEqual(v.ricevuta, dt.datetime(2026, 11, 30, 19, 5, tzinfo=TZ))
        self.assertEqual(v.scadenza, dt.datetime(2026, 12, 7, 19, 5, tzinfo=TZ))
        self.assertFalse(v.scaduta(dt.datetime(2026, 12, 7, 19, 4, tzinfo=TZ)))
        self.assertTrue(v.scaduta(dt.datetime(2026, 12, 7, 19, 5, tzinfo=TZ)))
        v.stato = "confermata"
        self.assertFalse(v.scaduta(dt.datetime(2027, 1, 1, tzinfo=TZ)))     # confermata: niente scadenza
        senza_data = dict(EVENTO_SITO, cal="i")
        (v,) = self.voci(GoogleCalendariMultipli([senza_data]))
        self.assertEqual((v.ricevuta, v.scadenza, v.scaduta(dt.datetime(2030, 1, 1, tzinfo=TZ))), (None, None, False))
        self.assertIsNone(pr.ricevuta_evento({"created": "non è una data"}, TZ))


class TestScaricaIcs(unittest.TestCase):
    """Un portale a volte rifiuta per qualche secondo (403): si riprova prima di dare errore."""

    @staticmethod
    def risposta(codice: int, testo: str = "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n"):
        r = s.requests.Response()
        r.status_code, r._content, r.url = codice, testo.encode(), "https://esempio/cal.ics"
        return r

    def test_403_passeggero(self):
        attese = []
        with mock.patch.object(s.requests, "get", side_effect=[self.risposta(403), self.risposta(200)]):
            self.assertIn("BEGIN:VCALENDAR", s.scarica_ics("https://esempio/cal.ics", attendi=attese.append))
        self.assertEqual(attese, [5])

    def test_403_che_resta_e_segnalato(self):
        attese = []
        with mock.patch.object(s.requests, "get", return_value=self.risposta(403)):
            with self.assertRaises(s.requests.HTTPError):
                s.scarica_ics("https://esempio/cal.ics", attendi=attese.append)
        self.assertEqual(attese, [5, 20])

    def test_link_sbagliato_subito(self):
        attese = []
        with mock.patch.object(s.requests, "get", return_value=self.risposta(404)):
            with self.assertRaises(s.requests.HTTPError):
                s.scarica_ics("https://esempio/cal.ics", attendi=attese.append)
        self.assertEqual(attese, [])            # un link errato non si sistema riprovando

    def test_registro_senza_indirizzo(self):
        # il registro di GitHub Actions è pubblico: niente link di esportazione, solo il codice dell'errore
        with mock.patch.object(s.requests, "get", side_effect=[self.risposta(403), self.risposta(200)]):
            with self.assertLogs(s.log, level="INFO") as registro:
                s.scarica_ics("https://esempio/cal.ics", attendi=lambda _: None)
        self.assertNotIn("esempio", "\n".join(registro.output))
        self.assertIn("(403)", "\n".join(registro.output))


class TestIntoppiAirbnb(unittest.TestCase):
    """Un portale a volte rifiuta lo scaricamento (403) ad alcuni server di GitHub: il giro non deve
    fallire (con l'email di GitHub a Ed) a meno che il calendario resti illeggibile per più di 6 ore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name, "fuso_orario": "Europe/Rome"}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "airbnb_ical_url": "https://www.airbnb.example/calendar/ical/CODICE.ics"}

    def tearDown(self):
        self.tmp.cleanup()

    def esito(self, codice: int, motivo: str):
        def scarica(url):
            r = s.requests.Response()
            r.status_code, r.reason, r.url = codice, motivo, url
            raise s.requests.HTTPError(f"{codice} Client Error: {motivo} for url: {url}", response=r)
        return s.sincronizza_alloggio(self.alloggio, GoogleFinto([]), {}, self.generale, OGGI, scarica=scarica)

    def test_403_e_un_intoppo_non_un_errore(self):
        esito = self.esito(403, "Forbidden")
        self.assertEqual((esito.errori, esito.intoppi), ([], ["Camera: 403 Forbidden"]))
        self.assertTrue((Path(self.tmp.name) / "f.ics").exists())        # il feed si aggiorna lo stesso

    def test_link_sbagliato_resta_un_errore_senza_indirizzo(self):
        esito = self.esito(404, "Not Found")
        self.assertIn("(404 Not Found)", esito.errori[0])
        self.assertNotIn("CODICE", esito.errori[0])
        self.assertEqual(esito.intoppi, [])

    def test_errore_solo_dopo_6_ore_e_una_volta_al_giorno(self):
        stato, ora, intoppo = {}, dt.datetime(2026, 12, 9, 8, 0, tzinfo=TZ), ["Camera: 403 Forbidden"]
        dopo = lambda **kw: ora + dt.timedelta(**kw)  # noqa: E731
        self.assertEqual(s.controlla_portale(stato, [], ora), [])                   # letto: tutto bene
        self.assertEqual(s.controlla_portale(stato, intoppo, dopo(hours=1)), [])
        self.assertEqual(s.controlla_portale(stato, intoppo, dopo(hours=5, minutes=59)), [])
        (errore,) = s.controlla_portale(stato, intoppo, dopo(hours=6, minutes=15))
        self.assertIn("da 6 ore", errore)
        self.assertEqual(s.controlla_portale(stato, intoppo, dopo(hours=7)), [])     # già avvisato oggi
        self.assertEqual(len(s.controlla_portale(stato, intoppo, dopo(days=1))), 1)  # il giorno dopo di nuovo
        self.assertEqual(s.controlla_portale(stato, [], dopo(days=1, minutes=15)), [])
        self.assertNotIn("avvisato", stato["_airbnb"])
        # dopo una lettura riuscita si riparte da zero
        self.assertEqual(s.controlla_portale(stato, intoppo, dopo(days=1, hours=3)), [])

    def test_primo_intoppo_senza_storia_comincia_a_contare(self):
        stato, ora = {}, dt.datetime(2026, 12, 9, 8, 0, tzinfo=TZ)
        self.assertEqual(s.controlla_portale(stato, ["Camera: 403"], ora), [])
        self.assertEqual(stato["_airbnb"]["ultima_lettura"], "2026-12-09T08:00:00+01:00")


if __name__ == "__main__":
    unittest.main()
