"""Test dell'assistente delle prenotazioni (frasi scritte o dettate a voce → dati della prenotazione)."""
import datetime as dt
import unittest

import assistente as a

ALLOGGI = ["Appartamento Regina delle Alpi", "Appartamento Annalisa", "Appartamento Isotta", "Appartamento Isabella",
           "Appartamento Panorama", "Camera Anemone", "Camera Rododendro", "Camera Bucaneve"]
OGGI = dt.date(2026, 12, 9)          # mercoledì
D = dt.date


def capisci(frase: str, attesa: str = "") -> dict:
    return a.interpreta(frase, ALLOGGI, OGGI, attesa)


class TestFrasi(unittest.TestCase):
    def test_frase_completa(self):
        d = capisci("Mario Rossi, Panorama dal 24 al 27 dicembre, 4 persone, telefono 333 123 4567")
        self.assertEqual(d, {"alloggio": "Appartamento Panorama", "arrivo": D(2026, 12, 24),
                             "partenza": D(2026, 12, 27), "notti": 3, "telefono": "333 123 4567", "persone": 4,
                             "nome": "Mario Rossi"})

    def test_cambio_anno_e_bambini(self):
        d = capisci("prenota Isotta per la signora Bianchi dal 30 dicembre al 2 gennaio, 2 adulti e 1 bambino")
        self.assertEqual((d["arrivo"], d["partenza"], d["persone"], d["dettaglio_persone"], d["nome"]),
                         (D(2026, 12, 30), D(2027, 1, 2), 3, "2 adulti, 1 bambino", "Bianchi"))

    def test_domani_notti_in_lettere_da_confermare(self):
        d = capisci("domani per tre notti al Bucaneve a nome di Luca Verdi, da confermare")
        self.assertEqual((d["alloggio"], d["arrivo"], d["partenza"], d["confermata"], d["nome"]),
                         ("Camera Bucaneve", D(2026, 12, 10), D(2026, 12, 13), False, "Luca Verdi"))

    def test_email_dettata_e_date_numeriche(self):
        d = capisci("Regina delle Alpi dal 5/1 al 9/1 a nome di Anna Neri email anna punto neri chiocciola gmail "
                    "punto com")
        self.assertEqual((d["alloggio"], d["arrivo"], d["partenza"], d["email"], d["nome"]),
                         ("Appartamento Regina delle Alpi", D(2027, 1, 5), D(2027, 1, 9), "anna.neri@gmail.com",
                          "Anna Neri"))
        self.assertNotIn("contatto", d)

    def test_telefonata_caparra_prezzo(self):
        d = capisci("mi ha chiamato Giulia Bassi per l'Isabella il 14 febbraio per 2 notti, siamo in 3, "
                    "prezzo 300 euro, caparra ricevuta")
        self.assertEqual((d["nome"], d["arrivo"], d["partenza"], d["persone"], d["prezzo"], d["confermata"],
                          d["contatto"]),
                         ("Giulia Bassi", D(2027, 2, 14), D(2027, 2, 16), 3, "300 €", True, "Telefono"))

    def test_giorno_della_settimana_e_coppia(self):
        d = capisci("sabato prossimo una notte anemone, una coppia")
        self.assertEqual((d["alloggio"], d["arrivo"], d["partenza"], d["persone"]),
                         ("Camera Anemone", D(2026, 12, 12), D(2026, 12, 13), 2))

    def test_trattino_telefono_internazionale_note(self):
        d = capisci("Panorama 28-31 dicembre per Paolo De Santis tel +39 347 1112223 note arrivano tardi")
        self.assertEqual((d["arrivo"], d["partenza"], d["telefono"], d["note"], d["nome"]),
                         (D(2026, 12, 28), D(2026, 12, 31), "+39 347 1112223", "arrivano tardi", "Paolo De Santis"))

    def test_alloggio_storpiato_dal_riconoscimento_vocale(self):
        self.assertEqual(a.trova_alloggio("al rododentro", ALLOGGI), "Camera Rododendro")

    def test_nome_di_un_alloggio_non_e_un_ospite(self):
        self.assertNotIn("nome", capisci("Panorama dal 24 al 27 dicembre"))


class TestConversazione(unittest.TestCase):
    def test_bozza_completata_a_piu_messaggi(self):
        b = a.unisci({}, capisci("dal 24 dicembre per 3 notti"))
        self.assertEqual(a.prossima_domanda(b)[0], "alloggio")
        b = a.unisci(b, capisci("isotta", "alloggio"))
        self.assertEqual(a.prossima_domanda(b)[0], "nome")
        b = a.unisci(b, capisci("mario rossi", "nome"))
        self.assertEqual(a.mancanti(b), [])
        self.assertEqual((b["alloggio"], b["partenza"], b["nome"]),
                         ("Appartamento Isotta", D(2026, 12, 27), "Mario Rossi"))
        b = a.unisci(b, capisci("4 notti", "date"))                    # correzione: cambia la partenza
        self.assertEqual(b["partenza"], D(2026, 12, 28))

    def test_risposte_brevi(self):
        self.assertTrue(a.risposta_si("Sì!"))
        self.assertTrue(a.risposta_si("va bene"))
        self.assertFalse(a.risposta_si("sì, ma 4 notti"))
        self.assertTrue(a.risposta_ricomincia("Ricomincia"))


if __name__ == "__main__":
    unittest.main()
