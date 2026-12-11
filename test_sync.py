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


ICS_AGRI = """BEGIN:VCALENDAR\r
VERSION:2.0\r
BEGIN:VEVENT\r
UID:agri-1\r
DTSTART;VALUE=DATE:20261220\r
DTEND;VALUE=DATE:20261223\r
SUMMARY:Prenotazione Bianchi\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:agri-eco\r
DTSTART;VALUE=DATE:20261205\r
DTEND;VALUE=DATE:20261207\r
SUMMARY:Blocco\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:abc@alpesdoc-sync\r
DTSTART;VALUE=DATE:20270101\r
DTEND;VALUE=DATE:20270103\r
SUMMARY:Non disponibile\r
END:VEVENT\r
BEGIN:VEVENT\r
UID:agri-annullata\r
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
                         "agriturismo_it_export_url": "https://x", "yesalps": True}

    def tearDown(self):
        self.tmp.cleanup()

    def esegui(self, google, stato, ics=ICS_AGRI, **kw):
        return s.sincronizza_alloggio(self.alloggio, google, stato, self.generale, OGGI,
                                      scarica=lambda url: ics, **kw)

    def test_lettura_ics_con_ripiegamento_e_orari_utc(self):
        testo = "BEGIN:VEVENT\nUID:1\nDTSTART:20261210T230000Z\nDTEND:20261212T090000Z\nSUMMARY:Lunga\n  riga\nEND:VEVENT"
        (p,) = s.leggi_ics(testo, "x", TZ)
        self.assertEqual((p.inizio, p.fine, p.titolo), (dt.date(2026, 12, 11), dt.date(2026, 12, 12), "Lunga riga"))

    def test_import_feed_e_yesalps(self):
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07"), ev("g2", "2026-12-10", "2026-12-12")])
        stato = {}
        esito = self.esegui(google, stato)
        importati = [e for e in google.eventi.values() if e.get("extendedProperties")]
        # importa solo agri-1: l'eco, il nostro blocco e l'annullata sono ignorati
        self.assertEqual(len(importati), 1)
        self.assertEqual(importati[0]["start"]["date"], "2026-12-20")
        feed = (Path(self.tmp.name) / "f.ics").read_text()
        self.assertEqual(feed.count("BEGIN:VEVENT"), 2)       # solo prenotazioni native
        self.assertNotIn("Rossi", feed)                         # nessun nome ospite nel feed
        self.assertIn("primo avvio", esito.messaggi[-1])
        # quella di agriturismo.it entra "da confermare": non chiude le date finché Ed non la conferma
        self.assertEqual(len(stato["Camera"]["notti_yesalps"]), 2 + 2)
        self.assertFalse(esito.errori)

    def test_spostamento_annullamento_e_diff_yesalps(self):
        import prenotazioni as pr
        google = GoogleFinto([ev("g1", "2026-12-05", "2026-12-07")])
        stato = {}
        self.esegui(google, stato)
        # Ed conferma la prenotazione arrivata da agriturismo.it: solo da qui chiude le date
        (importato,) = [e for e in google.eventi.values() if e.get("extendedProperties")]
        pr.conferma(google, pr.voce_da_evento(self.alloggio, importato, TZ))
        self.assertIn("CHIUDI 20/12/2026 → 23/12/2026", "\n".join(self.esegui(google, stato).messaggi))
        # agriturismo.it sposta la prenotazione e l'utente aggiunge una prenotazione in Google
        google.eventi["g3"] = ev("g3", "2027-01-10", "2027-01-12")
        spostata = ICS_AGRI.replace("20261220", "20261221").replace("20261223", "20261224")
        esito = self.esegui(google, stato, ics=spostata)
        testo = "\n".join(esito.messaggi)
        self.assertIn("spostata", testo)
        self.assertIn("CHIUDI 23/12/2026 → 24/12/2026", testo)
        self.assertIn("RIAPRI 20/12/2026 → 21/12/2026", testo)
        self.assertIn("CHIUDI 10/01/2027 → 12/01/2027", testo)
        # poi viene annullata sul portale
        vuoto_tranne_eco = ICS_AGRI.split("BEGIN:VEVENT")[0] + "BEGIN:VEVENT" + ICS_AGRI.split("BEGIN:VEVENT")[2]
        esito = self.esegui(google, stato, ics=vuoto_tranne_eco + "END:VCALENDAR\r\n")
        self.assertTrue(any("annullata" in m for m in esito.messaggi))
        self.assertFalse(any(e.get("extendedProperties") for e in google.eventi.values()))

    def test_feed_vuoto_non_cancella_in_blocco(self):
        google = GoogleFinto([])
        stato = {}
        doppio = ICS_AGRI.replace("END:VCALENDAR", "BEGIN:VEVENT\r\nUID:agri-2\r\nDTSTART;VALUE=DATE:20270201\r\n"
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


class RispostaFinta:
    def __init__(self, testo, status=200):
        self.text, self.status_code = testo, status


class ServerAlpineBitsFinto:
    """Simula un server AlpineBits 2022-10 che accetta categorie e CompleteSet."""

    def __init__(self, capacita=("OTA_HotelInvCountNotif_accept_categories",
                                 "OTA_HotelInvCountNotif_accept_complete_set"), guest_requests=False):
        self.capacita = list(capacita)
        self.guest_requests = guest_requests
        self.richieste = []

    def post(self, url, auth, headers, files, timeout):
        azione = files["action"][1]
        corpo = files["request"][1].decode()
        self.richieste.append((azione, corpo, headers))
        ns = 'xmlns="http://www.opentravel.org/OTA/2003/05"'
        if azione == "OTA_Ping:Handshaking":
            import json
            from xml.etree import ElementTree as ET
            echo = ET.fromstring(corpo).find("{http://www.opentravel.org/OTA/2003/05}EchoData").text
            client = {a["action"]: set(a.get("supports", []))
                      for v in json.loads(echo)["versions"] for a in v["actions"]}
            server = {"action_OTA_Ping": set(), "action_OTA_HotelInvCountNotif": set(self.capacita)}
            if self.guest_requests:
                server["action_OTA_Read"] = set()
            # Come da specifica: il server risponde solo con ciò che dichiarano entrambi.
            dichiarate = {"versions": [{"version": "2022-10", "actions": [
                {"action": n, **({"supports": sorted(server[n] & client[n])} if server[n] else {})}
                for n in server if n in client]}]}
            return RispostaFinta(f'<OTA_PingRS {ns}><Success/><Warnings><Warning Type="11" '
                                 f'Status="ALPINEBITS_HANDSHAKE">{json.dumps(dichiarate)}</Warning>'
                                 f'</Warnings></OTA_PingRS>')
        return RispostaFinta(f"<OTA_HotelInvCountNotifRS {ns}><Success/></OTA_HotelInvCountNotifRS>")


class TestYesAlps(unittest.TestCase):
    def setUp(self):
        from yesalps_alpinebits import UnitaYesAlps
        self.U = UnitaYesAlps

    def test_periodi_per_categoria(self):
        from yesalps_alpinebits import calcola_periodi
        d = dt.date
        unita = [self.U("DOPPIA", None, frozenset({d(2026, 12, 5), d(2026, 12, 6)})),
                 self.U("DOPPIA", None, frozenset({d(2026, 12, 6)}))]
        periodi = calcola_periodi(unita, d(2026, 12, 4), d(2026, 12, 9))
        self.assertEqual([(p.inizio.day, p.ultima_notte.day, p.libere) for p in periodi],
                         [(4, 4, 2), (5, 5, 1), (6, 6, 0), (7, 8, 2)])

    def test_mescolare_camere_e_categorie_vietato(self):
        from yesalps_alpinebits import calcola_periodi, ErroreAlpineBits
        unita = [self.U("A", "101", frozenset()), self.U("A", None, frozenset())]
        with self.assertRaises(ErroreAlpineBits):
            calcola_periodi(unita, OGGI, OGGI + s.UN_GIORNO)

    def test_xml_valido_per_entrambe_le_versioni(self):
        import xml.etree.ElementTree as ET
        from yesalps_alpinebits import Periodo, xml_freerooms
        periodi = [Periodo("DOPPIA", None, dt.date(2026, 12, 5), dt.date(2026, 12, 6), 0)]
        nuovo = ET.fromstring(xml_freerooms("H&1", periodi, "2022-10"))
        self.assertTrue(nuovo.tag.endswith("OTA_HotelInvCountNotifRQ"))
        self.assertIn('End="2026-12-06"', xml_freerooms("H", periodi, "2022-10"))
        vecchio = ET.fromstring(xml_freerooms("H", periodi, "2018-10"))
        self.assertTrue(vecchio.tag.endswith("OTA_HotelAvailNotifRQ"))

    def test_invio_completo_con_handshake(self):
        from yesalps_alpinebits import ClientAlpineBits, Periodo
        server = ServerAlpineBitsFinto()
        client = ClientAlpineBits("https://x", "u", "p", sessione=server)
        modalita = client.invia_disponibilita("H1", [Periodo("DOPPIA", None, OGGI, OGGI, 1)])
        self.assertEqual(modalita, "complete_set")
        self.assertEqual([r[0] for r in server.richieste],
                         ["OTA_Ping:Handshaking", "OTA_HotelInvCountNotif:FreeRooms"])
        self.assertIn('Instance="CompleteSet"', server.richieste[1][1])
        self.assertEqual(server.richieste[1][2]["X-AlpineBits-ClientProtocolVersion"], "2022-10")

    def test_server_solo_camere_rifiuta_categorie(self):
        from yesalps_alpinebits import ClientAlpineBits, ErroreAlpineBits, Periodo
        server = ServerAlpineBitsFinto(capacita=["OTA_HotelInvCountNotif_accept_rooms"])
        client = ClientAlpineBits("https://x", "u", "p", sessione=server)
        with self.assertRaises(ErroreAlpineBits):
            client.invia_disponibilita("H1", [Periodo("DOPPIA", None, OGGI, OGGI, 1)])

    def test_errore_del_server(self):
        from yesalps_alpinebits import ClientAlpineBits, ErroreAlpineBits
        server = ServerAlpineBitsFinto()
        server.post = lambda *a, **k: RispostaFinta("ERROR:unauthorized", 401)
        with self.assertRaises(ErroreAlpineBits):
            ClientAlpineBits("https://x", "u", "p", sessione=server).handshake()

    def test_aggiorna_yesalps_non_reinvia_se_invariato(self):
        from yesalps_alpinebits import ClientAlpineBits
        server = ServerAlpineBitsFinto()
        client = ClientAlpineBits("https://x", "u", "p", sessione=server)
        config = {"yesalps": {"attivo": True, "hotel_code": "H1"},
                  "alloggi": [{"nome": "C1", "yesalps": True, "yesalps_codice_categoria": "DOPPIA"}]}
        stato = {}
        ora = dt.datetime(2026, 12, 1, 10, tzinfo=dt.timezone.utc)
        notti = {"C1": {dt.date(2026, 12, 5)}}
        e1 = s.aggiorna_yesalps(config, notti, stato, OGGI, False, client=client, adesso=ora)
        e2 = s.aggiorna_yesalps(config, notti, stato, OGGI, False, client=client,
                                adesso=ora + dt.timedelta(hours=1))
        self.assertTrue(e1.messaggi and not e1.errori and not e2.messaggi)
        self.assertEqual(len(server.richieste), 2)          # un solo handshake + un solo invio
        s.aggiorna_yesalps(config, {"C1": set()}, stato, OGGI, False, client=client,
                           adesso=ora + dt.timedelta(hours=2))
        self.assertEqual(len(server.richieste), 3)          # cambiata la disponibilità: reinvio (handshake già fatto)

    def test_codice_troppo_lungo_non_invia(self):
        """AlpineBits ammette InvTypeCode di al massimo 8 caratteri (YesAlps rifiutava 'RODODENDRO')."""
        server = ServerAlpineBitsFinto()
        from yesalps_alpinebits import ClientAlpineBits
        client = ClientAlpineBits("https://x", "u", "p", sessione=server)
        config = {"yesalps": {"attivo": True, "hotel_code": "H1"},
                  "alloggi": [{"nome": "Rododendro", "yesalps": True, "yesalps_codice_categoria": "RODODENDRO"}]}
        esito = s.aggiorna_yesalps(config, {"Rododendro": set()}, {}, OGGI, False, client=client)
        self.assertIn("8 caratteri", esito.errori[0])
        self.assertEqual(server.richieste, [])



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
        config = {"yesalps": {"calendario_richieste": "rich"},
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


ICS_UNA = ICS_AGRI.split("BEGIN:VEVENT")[0] + "BEGIN:VEVENT" + ICS_AGRI.split("BEGIN:VEVENT")[1] + "END:VCALENDAR\r\n"


class TestStatiAgriturismo(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "agriturismo_it_export_url": "https://x"}

    def tearDown(self):
        self.tmp.cleanup()

    def esegui(self, google):
        return s.sincronizza_alloggio(self.alloggio, google, {}, self.generale, OGGI, scarica=lambda u: ICS_UNA)

    def test_import_da_confermare_e_rifiuto_non_ricreato(self):
        import prenotazioni as pr
        google = GoogleFinto([])
        esito = self.esegui(google)
        (evento,) = google.eventi.values()
        self.assertEqual(evento["status"], "tentative")
        self.assertTrue(evento["summary"].startswith("[DA CONFERMARE]"))
        self.assertIn("da confermare", esito.messaggi[0])
        self.assertEqual(esito.notti, set())             # da confermare: date ancora libere
        voce = pr.voce_da_evento(self.alloggio, evento, TZ)
        self.assertEqual((voce.origine_leggibile, voce.stato), ("agriturismo.it", "in_attesa"))
        pr.rifiuta(google, voce)
        esito = self.esegui(google)
        self.assertEqual(len(google.eventi), 1)          # non ricreata
        self.assertEqual(esito.notti, set())             # e non blocca nulla
        self.assertFalse(esito.messaggi)

    def test_import_tra_le_richieste_e_conferma(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([])

        def sync(richieste):
            return s.sincronizza_alloggio(self.alloggio, g, {}, self.generale, OGGI, scarica=lambda u: ICS_UNA,
                                          cal_richieste="rich", richieste=richieste)

        esito = sync([])
        (evento,) = g.eventi.values()
        self.assertEqual((evento["cal"], evento["status"], evento["transparency"]), ("rich", "tentative", "transparent"))
        self.assertEqual(evento["extendedProperties"]["private"]["sync_alloggio"], "Camera")
        self.assertEqual(esito.notti, set())
        esito = sync([evento])                            # al giro dopo la riconosce: nessun doppione
        self.assertEqual((len(g.eventi), esito.messaggi), (1, []))
        esito = sync(None)                                # richieste illeggibili: import saltato, lo dice
        self.assertEqual(len(g.eventi), 1)
        self.assertIn("non leggibile", esito.errori[0])
        config = {"yesalps": {"calendario_richieste": "rich"}, "alloggi": [self.alloggio]}
        (v,), _ = pr.elenca(g, config, OGGI, OGGI, TZ)
        self.assertEqual((v.alloggio, v.origine, v.stato), ("Camera", s.ORIGINE_AGRI, s.STATO_IN_ATTESA))
        pr.conferma(g, v, config)
        (confermata,) = g.eventi.values()
        self.assertEqual((confermata["cal"], confermata["status"]), ("cal", "confirmed"))
        esito = sync([])
        self.assertEqual((len(esito.notti), len(g.eventi), esito.messaggi), (3, 1, []))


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
                         "agriturismo_it_export_url": "https://x"}

    def tearDown(self):
        self.tmp.cleanup()

    def sync(self, google, rifiutate):
        return s.sincronizza_alloggio(self.alloggio, google, {}, self.generale, OGGI,
                                      scarica=lambda u: ICS_UNA, rifiutate_agri=rifiutate)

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

    def test_agriturismo_rifiutata_non_torna(self):
        import prenotazioni as pr
        g = GoogleCalendariMultipli([])
        self.sync(g, set())
        (evento,) = g.eventi.values()
        pr.rifiuta(g, pr.voce_da_evento(self.alloggio, evento, TZ), archivio="arc")
        rifiutate = s.uid_rifiutate_agriturismo(g, self.generale)
        self.assertEqual(rifiutate, {"agri-1"})
        esito = self.sync(g, rifiutate)
        self.assertEqual([e["cal"] for e in g.eventi.values()], ["arc"])    # non reimportata
        self.assertEqual((esito.notti, esito.messaggi, esito.errori), (set(), [], []))

    def test_archivio_illeggibile_salta_import(self):
        g = GoogleCalendariMultipli([])
        g.cerca = lambda *a: (_ for _ in ()).throw(RuntimeError("rete"))
        rifiutate = s.uid_rifiutate_agriturismo(g, self.generale)
        self.assertIsNone(rifiutate)
        esito = self.sync(g, rifiutate)
        self.assertFalse(g.eventi)
        self.assertIn("archivio non leggibile", esito.errori[0])
        self.assertEqual(s.uid_rifiutate_agriturismo(g, {}), set())         # archivio non configurato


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
        self.config = {"yesalps": {"calendario_richieste": "rich"},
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
        righe = pr.contatti([prima, ultima, anna, blocco], [luca])
        self.assertEqual([(r["Nome"], r["Cognome"]) for r in righe], [("Luca", "Bianchi"), ("Mario", "Rossi"),
                                                                      ("Anna", "Neri")])
        luca_r, mario, anna_r = righe
        self.assertEqual((luca_r["Email"], luca_r["Alloggio"], luca_r["Stato"]),
                         ("luca@example.com", "Da assegnare", "Da assegnare"))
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


XML_GUEST_REQUESTS = """<OTA_ResRetrieveRS xmlns="http://www.opentravel.org/OTA/2003/05" Version="7.000">
<Success/><ReservationsList>
 <HotelReservation CreateDateTime="2026-12-01T10:00:00" ResStatus="Requested">
  <UniqueID Type="14" ID="YA-100"/>
  <RoomStays><RoomStay>
   <RoomTypes><RoomType RoomTypeCode="APP4" RoomClassificationCode="13"/></RoomTypes>
   <GuestCounts><GuestCount Count="2"/><GuestCount Count="1" Age="8"/></GuestCounts>
   <TimeSpan Start="2027-02-10" End="2027-02-14"/>
  </RoomStay></RoomStays>
  <ResGuests><ResGuest><Profiles><ProfileInfo><Profile><Customer>
   <PersonName><GivenName>Lisa</GivenName><Surname>Muller</Surname></PersonName>
   <Telephone PhoneNumber="+49 1"/><Email>lisa@example.com</Email>
  </Customer></Profile></ProfileInfo></Profiles></ResGuest></ResGuests>
  <ResGlobalInfo><Comments><Comment Name="customer comment"><Text>Arriviamo tardi</Text></Comment></Comments></ResGlobalInfo>
 </HotelReservation>
 <HotelReservation ResStatus="Cancelled"><UniqueID Type="15" ID="YA-099"/></HotelReservation>
</ReservationsList></OTA_ResRetrieveRS>"""


class TestYesAlpsPrenotazioni(unittest.TestCase):
    def test_lettura_importazione_e_conferma_ricezione(self):
        import prenotazioni as pr
        from yesalps_alpinebits import ClientAlpineBits

        from yesalps_alpinebits import ErroreAlpineBits
        senza = ClientAlpineBits("https://x", "u", "p", sessione=ServerAlpineBitsFinto())
        with self.assertRaises(ErroreAlpineBits):        # server che non offre GuestRequests
            senza.leggi_richieste("H1")

        server = ServerAlpineBitsFinto(capacita=["OTA_HotelInvCountNotif_accept_categories"], guest_requests=True)
        post_originale = server.post

        def post(url, auth, headers, files, timeout):
            azione = files["action"][1]
            if azione == "OTA_Read:GuestRequests":
                server.richieste.append((azione, files["request"][1].decode(), headers))
                return RispostaFinta(XML_GUEST_REQUESTS)
            if azione == "OTA_NotifReport:GuestRequests":
                server.richieste.append((azione, files["request"][1].decode(), headers))
                return RispostaFinta('<OTA_NotifReportRS xmlns="http://www.opentravel.org/OTA/2003/05"><Success/></OTA_NotifReportRS>')
            return post_originale(url, auth, headers, files, timeout)
        server.post = post

        client = ClientAlpineBits("https://x", "u", "p", sessione=server)
        richieste = client.leggi_richieste("H1")
        nuova, annullata = richieste
        self.assertEqual((nuova.uid, nuova.nome, nuova.email, nuova.ospiti, nuova.note, nuova.categoria),
                         ("YA-100", "Lisa Muller", "lisa@example.com", 3, "Arriviamo tardi", "APP4"))
        self.assertTrue(annullata.annullata and not nuova.annullata)

        config = {"alloggi": [
            {"nome": "Isotta", "google_calendar_id": "c1", "yesalps": True, "yesalps_codice_categoria": "APP4"},
            {"nome": "Isabella", "google_calendar_id": "c2", "yesalps": True, "yesalps_codice_categoria": "APP4"}]}
        vecchia = {"id": "v", "cal": "c2", "summary": "[DA CONFERMARE] YesAlps – vecchia",
                   "start": {"date": "2027-03-01"}, "end": {"date": "2027-03-02"},
                   "extendedProperties": {"private": {"sync_res": "YA-099", "sync_uid": "YA-099"}}}
        occupa_isotta = dict(ev("o", "2027-02-12", "2027-02-13"), cal="c1")
        g = GoogleFinto([vecchia, occupa_isotta])
        g.elenca = lambda cal, da, a: [e for e in g.eventi.values() if e.get("cal") == cal]
        g.crea = lambda cal, corpo, _c=g.crea: _c(cal, dict(corpo, cal=cal))
        g.cerca = lambda cal, k, v, _c=g.cerca: [e for e in _c(cal, k, v) if e.get("cal") == cal]
        messaggi, errori, registrate = pr.importa_da_yesalps(g, config, richieste, TZ)
        self.assertFalse(errori)
        self.assertNotIn("v", g.eventi)                               # annullata: eliminata
        (creato,) = [e for e in g.eventi.values() if e.get("extendedProperties", {}).get("private", {}).get("sync_res") == "YA-100"]
        self.assertEqual(creato["cal"], "c2")                         # Isotta occupata: va su Isabella
        self.assertEqual(creato["status"], "tentative")
        self.assertIn("Lisa Muller", creato["summary"])
        self.assertEqual(creato["extendedProperties"]["private"]["sync_ricevuta"], "2026-12-01T10:00:00")
        self.assertEqual(pr.ricevuta_evento(creato, TZ), dt.datetime(2026, 12, 1, 10, 0, tzinfo=TZ))
        client.conferma_ricezione(registrate)
        ack = server.richieste[-1][1]
        self.assertIn('ID="YA-100"', ack)
        self.assertIn('ID="YA-099"', ack)
        # una seconda lettura della stessa richiesta non la duplica
        pr.importa_da_yesalps(g, config, [nuova], TZ)
        self.assertEqual(sum(1 for e in g.eventi.values() if "YesAlps" in e.get("summary", "")), 1)
        # Ed la rifiuta (va in archivio): una nuova lettura non la ricrea e il ritiro non tocca l'archivio
        config["generale"] = {"calendario_archivio": "arc"}
        (voce,) = [v for v in pr.elenca(g, config, OGGI, OGGI, TZ)[0] if v.origine == "yesalps"]
        pr.rifiuta(g, voce, archivio="arc")
        pr.importa_da_yesalps(g, config, [nuova], TZ)
        import dataclasses
        pr.importa_da_yesalps(g, config, [dataclasses.replace(nuova, stato="Cancelled")], TZ)
        self.assertEqual([e["cal"] for e in g.eventi.values() if "YesAlps" in e.get("summary", "")], ["arc"])

    def test_richiesta_senza_alloggio_solo_avviso(self):
        """Senza calendario delle richieste: le richieste generiche danno solo un avviso."""
        import datetime as dt
        import prenotazioni as pr
        from yesalps_alpinebits import RichiestaOspite
        gruppo = RichiestaOspite("6518772", "14", 0, "Requested", "", None, dt.date(2026, 12, 24),
                                 dt.date(2026, 12, 27), nome="Mario Rossi", ospiti=16)
        ritirata = RichiestaOspite("6518773", "15", 0, "Cancelled", "", None, dt.date(2027, 6, 14),
                                   dt.date(2027, 6, 21))
        config = {"alloggi": [{"nome": "Isotta", "google_calendar_id": "c1", "yesalps": True,
                               "yesalps_codice_categoria": "ISOTTA"}]}
        g = GoogleFinto([])
        messaggi, errori, registrate = pr.importa_da_yesalps(g, config, [gruppo, ritirata], TZ)
        self.assertFalse(errori)
        self.assertEqual(g.eventi, {})                                # nessun calendario bloccato
        self.assertEqual(registrate, [gruppo, ritirata])              # confermate: l'avviso arriva una volta sola
        self.assertIn("24/12/2026 → 27/12/2026 (3 notti, 16 ospiti)", messaggi[0])
        self.assertNotIn("Rossi", " ".join(messaggi))                 # niente dati dell'ospite (log pubblico)
        self.assertIn("ritirata", messaggi[1])

    def test_richiesta_senza_alloggio_assegnata_dal_cruscotto(self):
        """Richiesta generica → calendario delle richieste → Ed sceglie gli alloggi → date bloccate lì."""
        import datetime as dt
        import prenotazioni as pr
        from sync_calendari import STATO_CONFERMATA, STATO_IN_ATTESA, STATO_RIFIUTATA
        from yesalps_alpinebits import RichiestaOspite

        class GoogleCalendari(GoogleFinto):
            def elenca(self, cal, da, a):
                return [e for e in self.eventi.values() if e.get("cal") == cal]

            def crea(self, cal, corpo):
                return super().crea(cal, dict(corpo, cal=cal))

            def cerca(self, cal, chiave, valore):
                return [e for e in super().cerca(cal, chiave, valore) if e.get("cal") == cal]

        config = {"yesalps": {"calendario_richieste": "rich"}, "alloggi": [
            {"nome": "Isotta", "google_calendar_id": "c1", "yesalps": True},
            {"nome": "Isabella", "google_calendar_id": "c2", "yesalps": True}]}
        gruppo = RichiestaOspite("6518772", "14", 0, "Requested", "", None, dt.date(2026, 12, 24),
                                 dt.date(2026, 12, 27), nome="Mario Rossi", email="m@example.com", ospiti=8)
        altra = RichiestaOspite("6518774", "14", 0, "Requested", "", None, dt.date(2027, 1, 2),
                                dt.date(2027, 1, 4), nome="Anna Neri", ospiti=2)
        g = GoogleCalendari([])
        messaggi, errori, registrate = pr.importa_da_yesalps(g, config, [gruppo, altra], TZ)
        self.assertFalse(errori)
        self.assertEqual(registrate, [gruppo, altra])
        self.assertEqual({e["cal"] for e in g.eventi.values()}, {"rich"})   # nessun alloggio bloccato
        self.assertIn("scegli gli alloggi nel cruscotto", messaggi[0])
        self.assertNotIn("Rossi", " ".join(messaggi))
        # la stessa richiesta riletta (conferma di ricezione persa) non si duplica
        pr.importa_da_yesalps(g, config, [gruppo], TZ)
        self.assertEqual(len(g.eventi), 2)

        da_fare = pr.richieste_da_assegnare(g, config, dt.date(2026, 12, 1), dt.date(2027, 12, 1), TZ)
        self.assertEqual(da_fare[0].note, "")
        self.assertEqual(pr._note("Nome: X\n\nNote: Arrivo: lunedì\nAnimali: no\nPROVA"),
                         "Arrivo: lunedì\nAnimali: no\nPROVA")
        self.assertEqual([(r.ospite, r.email, r.ospiti) for r in da_fare],
                         [("Mario Rossi", "m@example.com", "8"), ("Anna Neri", "", "2")])

        alloggi = config["alloggi"]
        creati = pr.assegna(g, da_fare[0], alloggi, confermata=False)
        self.assertEqual([c["cal"] for c in creati], ["rich", "rich"])      # da confermare: date ancora libere
        for c, alloggio in zip(creati, alloggi):
            privato = c["extendedProperties"]["private"]
            self.assertEqual((c["status"], c["transparency"], privato["sync_stato"], privato["sync_res"],
                              privato["sync_alloggio"]),
                             ("tentative", "transparent", STATO_IN_ATTESA, "6518772", alloggio["nome"]))
            self.assertEqual((c["start"]["date"], c["end"]["date"]), ("2026-12-24", "2026-12-27"))
        self.assertEqual(len({c["extendedProperties"]["private"]["sync_uid"] for c in creati}), 2)
        # il cruscotto le mostra come richieste da confermare dei due alloggi
        voci, _ = pr.elenca(g, config, dt.date(2026, 12, 1), dt.date(2027, 1, 31), TZ)
        self.assertEqual(sorted(v.alloggio for v in voci if v.stato == STATO_IN_ATTESA), ["Isabella", "Isotta"])

        pr.scarta(g, da_fare[1])
        self.assertEqual(pr.richieste_da_assegnare(g, config, dt.date(2026, 12, 1), dt.date(2027, 12, 1), TZ), [])
        richiesta = g.eventi[da_fare[0].evento["id"]]
        self.assertTrue(richiesta["summary"].startswith("[ASSEGNATA]"))
        self.assertEqual(richiesta["extendedProperties"]["private"]["sync_stato"], STATO_CONFERMATA)
        self.assertEqual(g.eventi[da_fare[1].evento["id"]]["extendedProperties"]["private"]["sync_stato"],
                         STATO_RIFIUTATA)
        with self.assertRaises(ValueError):
            pr.assegna(g, da_fare[0], [], confermata=True)
        (confermata,) = pr.assegna(g, da_fare[0], [alloggi[0]], confermata=True)   # confermata: chiude subito
        self.assertEqual((confermata["cal"], confermata["status"], confermata["transparency"]),
                         ("c1", "confirmed", "opaque"))
        self.assertNotIn("sync_alloggio", confermata["extendedProperties"]["private"])

        # l'ospite ritira la richiesta non ancora assegnata: segnata come ritirata, non cancellata
        g2 = GoogleCalendari([])
        pr.importa_da_yesalps(g2, config, [altra], TZ)
        ritiro = RichiestaOspite("6518774", "15", 0, "Cancelled", "", None, altra.inizio, altra.fine)
        messaggi, _, registrate = pr.importa_da_yesalps(g2, config, [ritiro], TZ)
        (evento,) = g2.eventi.values()
        self.assertTrue(evento["summary"].startswith("[RITIRATA]"))
        self.assertEqual(evento["extendedProperties"]["private"]["sync_stato"], STATO_RIFIUTATA)
        self.assertIn("ritirata", messaggi[0])
        self.assertEqual(registrate, [ritiro])

    def test_rilettura_finestra_senza_doppioni(self):
        """YesAlps consegna le richieste alla lettura: si rilegge l'ultimo mese e si scartano le già gestite."""
        import datetime as dt
        import sync_calendari as sc
        from yesalps_alpinebits import RichiestaOspite

        class ClientFinto:
            def __init__(self, richieste):
                self.richieste, self.letture, self.conferme = richieste, [], []

            def leggi_richieste(self, hotel_code, da=None):
                self.letture.append(da)
                return list(self.richieste)

            def conferma_ricezione(self, richieste):
                self.conferme.append([r.id_yesalps for r in richieste])

        config = {"yesalps": {"hotel_code": "H1"}, "alloggi": []}
        r1 = RichiestaOspite("A", "14", 0, "Requested", "", None, dt.date(2027, 1, 2), dt.date(2027, 1, 4), ospiti=2)
        client = ClientFinto([r1])
        stato = {"_yesalps_richieste": {"da": "2026-11-28T00:00:00"}}
        adesso = dt.datetime(2026, 12, 3, 9, 0, tzinfo=dt.timezone.utc)
        g = GoogleFinto([])

        messaggi, errori = sc.importa_richieste_yesalps(config, g, client, True, stato, adesso)   # prova
        self.assertEqual(len(messaggi), 1)
        self.assertEqual(client.conferme, [])                                  # la prova non conferma
        self.assertEqual(stato["_yesalps_richieste"]["gestite"], {})          # e non segna nulla
        self.assertEqual(client.letture[-1], dt.datetime(2026, 11, 28))          # dall'attivazione

        messaggi, errori = sc.importa_richieste_yesalps(config, g, client, False, stato, adesso)
        self.assertEqual((len(messaggi), client.conferme), (1, [["A"]]))
        messaggi, _ = sc.importa_richieste_yesalps(config, g, client, False, stato, adesso)
        self.assertEqual(messaggi, [])                                         # riletta: già gestita
        self.assertEqual(len(client.conferme), 1)

        # l'ospite la ritira: stesso uid, stato diverso → gestita di nuovo
        client.richieste = [RichiestaOspite("A", "15", 0, "Cancelled", "", None, r1.inizio, r1.fine)]
        messaggi, _ = sc.importa_richieste_yesalps(config, g, client, False, stato, adesso)
        self.assertIn("ritirata", messaggi[0])
        # dopo un mese la finestra non va oltre 30 giorni indietro
        sc.importa_richieste_yesalps(config, g, client, False, stato, adesso + dt.timedelta(days=60))
        self.assertEqual(client.letture[-1], dt.datetime(2027, 1, 2, 9, 0))    # 1/2 meno 30 giorni
        # primo avvio senza stato: si parte da adesso, le richieste vecchie non entrano
        nuovo = {}
        sc.importa_richieste_yesalps(config, g, ClientFinto([]), True, nuovo, adesso)
        self.assertEqual(nuovo["_yesalps_richieste"]["da"], "2026-12-03T09:00:00")

    def test_lettura_con_data(self):
        from yesalps_alpinebits import ClientAlpineBits
        import datetime as dt
        server = ServerAlpineBitsFinto(guest_requests=True)
        post_originale = server.post

        def post(url, auth, headers, files, timeout):
            if files["action"][1] == "OTA_Read:GuestRequests":
                server.richieste.append(("read", files["request"][1].decode(), headers))
                return RispostaFinta(XML_GUEST_REQUESTS)
            return post_originale(url, auth, headers, files, timeout)
        server.post = post
        ClientAlpineBits("https://x", "u", "p", sessione=server).leggi_richieste("H1", da=dt.datetime(2026, 11, 28))
        self.assertIn('<SelectionCriteria Start="2026-11-28T00:00:00"/>', server.richieste[-1][1])


class TestYesAlpsNoteDel4Dicembre(unittest.TestCase):
    """Indicazioni di YesAlps del 4/12/2026: handshake solo periodico, lettura dall'ultima volta."""

    def test_capacita_salvate_niente_handshake(self):
        from yesalps_alpinebits import ClientAlpineBits, Periodo
        server = ServerAlpineBitsFinto()
        capacita = {"action_OTA_HotelInvCountNotif", "OTA_HotelInvCountNotif_accept_categories",
                    "OTA_HotelInvCountNotif_accept_complete_set"}
        client = ClientAlpineBits("https://x", "u", "p", sessione=server, capacita=capacita)
        client.invia_disponibilita("H1", [Periodo("DOPPIA", None, OGGI, OGGI, 1)])
        self.assertEqual([r[0] for r in server.richieste], ["OTA_HotelInvCountNotif:FreeRooms"])
        self.assertEqual(server.richieste[0][2]["X-AlpineBits-ClientProtocolVersion"], "2022-10")
        self.assertFalse(client.handshake_fatto)

    def test_il_server_chiede_un_nuovo_handshake(self):
        from yesalps_alpinebits import ClientAlpineBits, Periodo
        server = ServerAlpineBitsFinto()
        post_originale = server.post

        def post(url, auth, headers, files, timeout):
            risposta = post_originale(url, auth, headers, files, timeout)
            if files["action"][1].endswith("FreeRooms"):
                risposta.text = risposta.text.replace(
                    "<Success/>", '<Success/><Warnings><Warning Type="11" Status="ALPINEBITS_SEND_HANDSHAKE"/>'
                                  "</Warnings>")
            return risposta
        server.post = post
        client = ClientAlpineBits("https://x", "u", "p", sessione=server, capacita=set())
        client.invia_disponibilita("H1", [Periodo("DOPPIA", None, OGGI, OGGI, 1)])
        self.assertTrue(client.chiede_handshake)
        stato = {"_yesalps_handshake": {"versione": "2022-10", "data": "2026-12-04T10:00:00+00:00", "capacita": []}}
        s.ricorda_handshake(client, stato)
        self.assertNotIn("_yesalps_handshake", stato)                 # al giro dopo si rinegozia
        client.invia_disponibilita("H1", [Periodo("DOPPIA", None, OGGI, OGGI, 1)])
        self.assertEqual(server.richieste[1][0], "OTA_Ping:Handshaking")  # anzi, già alla chiamata dopo

    def test_handshake_salvato_scade_e_dipende_dalla_versione(self):
        ora = dt.datetime(2026, 12, 4, 10, tzinfo=dt.timezone.utc)

        class C:
            versione, handshake_fatto, chiede_handshake, _capacita = "2022-10", True, False, {"b", "a"}
        stato = {}
        s.ricorda_handshake(C(), stato, adesso=ora)
        self.assertEqual(stato["_yesalps_handshake"]["capacita"], ["a", "b"])
        self.assertEqual(s.handshake_salvato(stato, "2022-10", ora + dt.timedelta(days=6)), {"a", "b"})
        self.assertIsNone(s.handshake_salvato(stato, "2022-10", ora + dt.timedelta(days=7)))
        self.assertIsNone(s.handshake_salvato(stato, "2024-10", ora))
        s.ricorda_handshake(C(), stato, problemi=True)
        self.assertNotIn("_yesalps_handshake", stato)

    def test_lettura_dall_ultima_volta(self):
        from yesalps_alpinebits import RichiestaOspite

        class ClientFinto:
            def __init__(self):
                self.letture = []

            def leggi_richieste(self, hotel_code, da=None):
                self.letture.append(da)
                return []

            def conferma_ricezione(self, richieste):
                pass

        config = {"yesalps": {"hotel_code": "H1"}, "alloggi": []}
        stato = {"_yesalps_richieste": {"da": "2026-11-28T00:00:00"}}
        client, g = ClientFinto(), GoogleFinto([])
        ora = dt.datetime(2026, 12, 4, 10, 0, tzinfo=dt.timezone.utc)
        s.importa_richieste_yesalps(config, g, client, False, stato, ora)
        self.assertEqual(client.letture[-1], dt.datetime(2026, 11, 28))     # la prima volta: dall'attivazione
        s.importa_richieste_yesalps(config, g, client, False, stato, ora + dt.timedelta(minutes=15))
        self.assertEqual(client.letture[-1], dt.datetime(2026, 12, 4, 9, 0))  # dall'ultima lettura, meno 1 ora

        # una richiesta non registrata: la data non avanza, al giro dopo si rilegge
        import prenotazioni
        with mock.patch.object(prenotazioni, "importa_da_yesalps", return_value=([], ["errore"], [])):
            s.importa_richieste_yesalps(config, g, client, False, stato, ora + dt.timedelta(minutes=30))
        s.importa_richieste_yesalps(config, g, client, False, stato, ora + dt.timedelta(minutes=45))
        self.assertEqual(client.letture[-1], dt.datetime(2026, 12, 4, 9, 15))


class TestScaricaIcs(unittest.TestCase):
    """agriturismo.it a volte rifiuta per qualche secondo (403): si riprova prima di dare errore."""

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


class TestIntoppiAgriturismo(unittest.TestCase):
    """agriturismo.it a volte rifiuta lo scaricamento (403) ad alcuni server di GitHub: il giro non deve
    fallire (con l'email di GitHub a Ed) a meno che il portale resti illeggibile per più di 6 ore."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.generale = {"cartella_feed": self.tmp.name, "fuso_orario": "Europe/Rome"}
        self.alloggio = {"nome": "Camera", "google_calendar_id": "cal", "feed_file": "f.ics",
                         "agriturismo_it_export_url": "https://my-api.example/export/CODICE.ics", "yesalps": True}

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
        self.assertEqual(s.controlla_agriturismo(stato, [], ora), [])                   # letto: tutto bene
        self.assertEqual(s.controlla_agriturismo(stato, intoppo, dopo(hours=1)), [])
        self.assertEqual(s.controlla_agriturismo(stato, intoppo, dopo(hours=5, minutes=59)), [])
        (errore,) = s.controlla_agriturismo(stato, intoppo, dopo(hours=6, minutes=15))
        self.assertIn("da 6 ore", errore)
        self.assertEqual(s.controlla_agriturismo(stato, intoppo, dopo(hours=7)), [])     # già avvisato oggi
        self.assertEqual(len(s.controlla_agriturismo(stato, intoppo, dopo(days=1))), 1)  # il giorno dopo di nuovo
        self.assertEqual(s.controlla_agriturismo(stato, [], dopo(days=1, minutes=15)), [])
        self.assertNotIn("avvisato", stato["_agriturismo"])
        # dopo una lettura riuscita si riparte da zero
        self.assertEqual(s.controlla_agriturismo(stato, intoppo, dopo(days=1, hours=3)), [])

    def test_primo_intoppo_senza_storia_comincia_a_contare(self):
        stato, ora = {}, dt.datetime(2026, 12, 9, 8, 0, tzinfo=TZ)
        self.assertEqual(s.controlla_agriturismo(stato, ["Camera: 403"], ora), [])
        self.assertEqual(stato["_agriturismo"]["ultima_lettura"], "2026-12-09T08:00:00+01:00")


if __name__ == "__main__":
    unittest.main()
