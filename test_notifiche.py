"""Test delle notifiche sul telefono (notifiche.py). Avvio: python -m unittest test_notifiche.py"""
import base64
import datetime as dt
import json
import os
import unittest
from unittest import mock

import notifiche as n
from prenotazioni import Voce


def b64(dati: bytes) -> str:
    return base64.urlsafe_b64encode(dati).rstrip(b"=").decode()


def voce(id_evento="e1", origine="sito", stato="in_attesa", res="", alloggio="Appartamento Panorama",
         inizio=dt.date(2026, 12, 12), fine=dt.date(2026, 12, 14), ospite="Giulia Ferrero"):
    privato = {"sync_res": res} if res else {}
    evento = {"id": id_evento, "extendedProperties": {"private": privato}}
    return Voce(alloggio=alloggio, calendario="cal", evento=evento, inizio=inizio, fine=fine, stato=stato,
                origine=origine, titolo="", ospite=ospite)


class TestIscrizioni(unittest.TestCase):
    def codifica(self, **campi):
        base = {"e": "https://web.push.apple.com/abc", "k": "chiave", "a": "auth", "d": "tel1", "n": "iPhone"}
        base.update(campi)
        return b64(json.dumps(base).encode())

    def test_legge_iscrizione(self):
        i = n.leggi_iscrizione(self.codifica())
        self.assertEqual(i["endpoint"], "https://web.push.apple.com/abc")
        self.assertEqual((i["p256dh"], i["auth"], i["dispositivo"], i["nome"]), ("chiave", "auth", "tel1", "iPhone"))

    def test_rifiuta_iscrizioni_sbagliate(self):
        for testo in ("!!!", b64(b"[1,2]"), self.codifica(e="http://non-sicuro"), self.codifica(k="")):
            with self.assertRaises(ValueError):
                n.leggi_iscrizione(testo)

    def test_aggiunge_senza_doppioni_e_sostituisce_stesso_telefono(self):
        dati = {"movimenti": []}
        prima = n.leggi_iscrizione(self.codifica())
        self.assertTrue(n.aggiungi_iscrizione(dati, prima, "2026-12-04T10:00"))
        self.assertFalse(n.aggiungi_iscrizione(dati, prima, "2026-12-04T11:00"))
        nuova = n.leggi_iscrizione(self.codifica(e="https://web.push.apple.com/xyz"))
        self.assertTrue(n.aggiungi_iscrizione(dati, nuova, "2026-12-05T10:00"))
        self.assertEqual([i["endpoint"] for i in dati["notifiche"]["iscrizioni"]], ["https://web.push.apple.com/xyz"])
        self.assertEqual(dati["movimenti"], [])          # i dati dei Contrassegni restano com'erano

    def test_massimo_iscrizioni(self):
        dati = {}
        for k in range(n.MAX_ISCRIZIONI + 3):
            n.aggiungi_iscrizione(dati, n.leggi_iscrizione(self.codifica(e=f"https://p/{k}", d=f"t{k}")), "x")
        self.assertEqual(len(dati["notifiche"]["iscrizioni"]), n.MAX_ISCRIZIONI)
        self.assertEqual(dati["notifiche"]["iscrizioni"][-1]["endpoint"], f"https://p/{n.MAX_ISCRIZIONI + 2}")


class TestNovita(unittest.TestCase):
    def test_prima_volta_nessuna_notifica(self):
        stato = {}
        self.assertEqual(n.trova_novita([voce("e1"), voce("e2")], [], stato), [])
        self.assertEqual(stato["_notifiche"]["viste"], ["ev:e1", "ev:e2"])

    def test_segnala_solo_le_nuove_e_una_volta(self):
        stato = {"_notifiche": {"viste": ["ev:e1"], "salutati": []}}
        nuove = n.trova_novita([voce("e1"), voce("e2")], [], stato)
        self.assertEqual([x.chiave for x in nuove], ["ev:e2"])
        self.assertEqual(nuove[0].titolo, "Nuova richiesta da confermare")
        self.assertEqual(nuove[0].testo, "Giulia Ferrero · Panorama · sab 12 → lun 14 dic · 2 notti dal sito")
        self.assertEqual(n.trova_novita([voce("e1"), voce("e2")], [], stato), [])

    def test_ignora_quelle_inserite_da_ed_e_le_rifiutate(self):
        stato = {"_notifiche": {"viste": [], "salutati": []}}
        voci = [voce("a", origine="cruscotto"), voce("b", origine="google"), voce("c", stato="rifiutata")]
        self.assertEqual(n.trova_novita(voci, [], stato), [])

    def test_richiesta_yesalps_assegnata_non_e_nuova(self):
        stato = {"_notifiche": {"viste": [], "salutati": []}}
        richiesta = voce("r1", origine="yesalps", res="6522746", alloggio="Richiesta YesAlps")
        nuove = n.trova_novita([], [richiesta], stato)
        self.assertEqual([x.titolo for x in nuove], ["Nuova richiesta da YesAlps"])
        # Ed la assegna: nasce un evento nell'alloggio con lo stesso numero di prenotazione
        assegnata = voce("nuovo-id", origine="yesalps", res="6522746")
        self.assertEqual(n.trova_novita([assegnata], [], stato), [])

    def test_prenotazione_confermata_da_portale(self):
        stato = {"_notifiche": {"viste": [], "salutati": []}}
        nuove = n.trova_novita([voce("p", origine="agriturismo.it", stato="confermata",
                                     inizio=dt.date(2027, 1, 30), fine=dt.date(2027, 2, 1))], [], stato)
        self.assertEqual(nuove[0].titolo, "Nuova prenotazione")
        self.assertIn("sab 30 gen → lun 1 feb", nuove[0].testo)
        self.assertTrue(nuove[0].testo.endswith("da agriturismo.it"))

    def test_lettura_incompleta_non_dimentica(self):
        stato = {"_notifiche": {"viste": ["ev:vecchia"], "salutati": []}}
        n.trova_novita([voce("e1")], [], stato, completo=False)
        self.assertIn("ev:vecchia", stato["_notifiche"]["viste"])
        n.trova_novita([voce("e1")], [], stato, completo=True)
        self.assertEqual(stato["_notifiche"]["viste"], ["ev:e1"])

    def test_riassunto_quando_sono_tante(self):
        tante = [n.Novita(f"k{i}", "Nuova", f"testo {i}") for i in range(5)]
        self.assertEqual(len(n.messaggi_da_inviare(tante[:3])), 3)
        riassunto = n.messaggi_da_inviare(tante)
        self.assertEqual(len(riassunto), 1)
        self.assertEqual(riassunto[0]["titolo"], "5 novità da gestire")


class TestScadute(unittest.TestCase):
    """Richieste senza risposta da 7 giorni: un promemoria sul telefono, una volta sola."""
    ADESSO = dt.datetime(2026, 12, 7, 9, 0, tzinfo=dt.timezone.utc)

    def in_attesa(self, id_evento, giorni_fa, **altro):
        v = voce(id_evento, **altro)
        v.ricevuta = self.ADESSO - dt.timedelta(days=giorni_fa)
        return v

    def test_promemoria_una_volta_sola(self):
        stato = {}
        voci = [self.in_attesa("vecchia", 9), self.in_attesa("nuova", 2), self.in_attesa("conf", 30, stato="confermata")]
        richiesta = self.in_attesa("r1", 8, origine="yesalps", res="6518772")
        (prima, seconda) = n.trova_scadute(voci, [richiesta], stato, self.ADESSO)
        self.assertEqual((prima.chiave, prima.titolo), ("ev:vecchia", "Richiesta in attesa da 9 giorni"))
        self.assertEqual(prima.testo, "Giulia Ferrero · Panorama · sab 12 → lun 14 dic. Confermala o rifiutala.")
        self.assertIn("alloggio da scegliere", seconda.testo)
        self.assertEqual(n.trova_scadute(voci, [richiesta], stato, self.ADESSO), [])      # già avvisato
        # gestita (sparisce dall'elenco): dimenticata
        n.trova_scadute(voci[1:], [], stato, self.ADESSO)
        self.assertEqual(stato["_notifiche"]["scadute"], [])

    def test_soggiorno_passato_o_senza_data_niente_promemoria(self):
        passata = self.in_attesa("p", 20, inizio=dt.date(2026, 11, 20), fine=dt.date(2026, 11, 22))
        senza = voce("s")
        self.assertEqual(n.trova_scadute([passata, senza], [], {}, self.ADESSO), [])

    def test_spostata_tra_le_richieste_resta_la_stessa(self):
        """Quando la sincronizzazione sposta una richiesta del sito nel calendario delle richieste (nuovo id),
        non deve tornare a essere una novità."""
        stato = {"_notifiche": {"viste": ["ev:booking7e"], "salutati": []}}
        spostata = voce("nuovo-id")
        spostata.evento["extendedProperties"]["private"]["sync_origine_id"] = "booking7e"
        self.assertEqual(n.chiave_voce(spostata), "ev:booking7e")
        self.assertEqual(n.trova_novita([spostata], [], stato), [])

    def test_promemoria_tanti_in_un_messaggio(self):
        tante = [n.Novita(f"k{i}", "Richiesta in attesa da 8 giorni", f"testo {i}") for i in range(4)]
        (messaggio,) = n.messaggi_da_inviare(tante, "richieste in attesa da tempo")
        self.assertEqual((messaggio["titolo"], messaggio["tag"]), ("4 richieste in attesa da tempo", "riepilogo-richieste"))


class TestInvio(unittest.TestCase):
    """Cifra davvero il messaggio come per Apple/Google e controlla che il telefono lo possa leggere."""

    def test_messaggio_cifrato_leggibile_dal_telefono(self):
        import http_ece
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from py_vapid import Vapid01

        vapid = Vapid01()
        vapid.generate_keys()
        privata_vapid = b64(vapid.private_key.private_numbers().private_value.to_bytes(32, "big"))
        telefono = ec.generate_private_key(ec.SECP256R1())
        pubblica = telefono.public_key().public_bytes(serialization.Encoding.X962,
                                                      serialization.PublicFormat.UncompressedPoint)
        auth = os.urandom(16)
        iscrizione = {"endpoint": "https://web.push.apple.com/prova", "p256dh": b64(pubblica), "auth": b64(auth)}
        inviati = []

        def finto_post(url, data=None, headers=None, timeout=None, **_):
            inviati.append((url, data, headers))
            return mock.Mock(status_code=201, text="")

        with mock.patch("requests.post", side_effect=finto_post):
            esito = n.invia(iscrizione, {"titolo": "Nuova richiesta", "testo": "Panorama"}, privata_vapid)
        self.assertEqual(esito, "ok")
        url, corpo, intestazioni = inviati[0]
        self.assertEqual(url, iscrizione["endpoint"])
        self.assertIn("vapid", intestazioni["authorization"].lower())
        chiaro = http_ece.decrypt(corpo, private_key=telefono, auth_secret=auth, version="aes128gcm")
        self.assertEqual(json.loads(chiaro)["titolo"], "Nuova richiesta")

    def test_iscrizione_scaduta(self):
        from pywebpush import WebPushException
        errore = WebPushException("gone", response=mock.Mock(status_code=410))
        with mock.patch("pywebpush.webpush", side_effect=errore):
            self.assertEqual(n.invia({"endpoint": "https://x", "p256dh": "a", "auth": "b"}, {}, "k"), "scaduta")


if __name__ == "__main__":
    unittest.main()
