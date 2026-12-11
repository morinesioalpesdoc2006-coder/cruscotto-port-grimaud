"""Test dell'archivio dei dati del cruscotto e delle esportazioni (presi da test_contrassegni.py di Alpes d'OC
quando la sezione Contrassegni è stata tolta, 11/12/2026)."""
import io
import tempfile
import unittest
from pathlib import Path

import archivio


class TestArchivio(unittest.TestCase):
    def test_archivio_locale(self):
        with tempfile.TemporaryDirectory() as cartella:
            a = archivio.Archivio(Path(cartella) / "sotto" / "cruscotto.json")
            self.assertEqual(a.carica(), {})                         # file che non c'è ancora
            a.salva({"notifiche": {"iscrizioni": [{"endpoint": "x"}]}})
            self.assertEqual(a.carica()["notifiche"]["iscrizioni"], [{"endpoint": "x"}])

    def test_archivio_drive(self):
        class Richiesta:
            def __init__(self, fare): self.fare = fare
            def execute(self, num_retries=0): return self.fare()

        class DriveFinto:
            contenuto = b"{}"
            def files(self): return self
            def get_media(self, fileId): return Richiesta(lambda: self.contenuto)
            def update(self, fileId, media_body):
                def fare():
                    self.contenuto = media_body.getbytes(0, media_body.size())
                    return {}
                return Richiesta(fare)

        a = archivio.ArchivioDrive("id-finto", api=DriveFinto())
        self.assertEqual(a.carica(), {})                             # file appena creato: "{}"
        a.salva({"notifiche": {"iscrizioni": []}})
        self.assertEqual(a.carica(), {"notifiche": {"iscrizioni": []}})

    def test_quale_archivio(self):
        self.assertIsInstance(archivio.apri({}), archivio.Archivio)
        self.assertEqual(archivio.id_drive({"dati": {"drive_id": "abc"}}), "abc")
        self.assertEqual(archivio.id_drive({"contrassegni": {"drive_id": "abc"}}), "")


class TestWord(unittest.TestCase):
    def test_tabella_in_word(self):
        import esporta
        import pandas as pd
        from docx import Document
        df = pd.DataFrame({"Ospite": ["Mario Rossi"], "Arrivo": ["24/12/2026"], "Partenza": ["27/12/2026"]})
        doc = Document(io.BytesIO(esporta.word("Prenotazioni", [("Prenotazioni", df)], "Dicembre 2026")))
        self.assertEqual([c.text for c in doc.tables[0].rows[0].cells], ["Ospite", "Arrivo", "Partenza"])
        self.assertEqual([c.text for c in doc.tables[0].rows[1].cells], ["Mario Rossi", "24/12/2026", "27/12/2026"])
        self.assertIn("Prenotazioni", doc.paragraphs[0].text)


class TestWhatsApp(unittest.TestCase):
    """Ed (9/12/2026): messaggio sintetico, info principali in grassetto, emoji ed elenchi puntati."""

    def test_prenotazioni_a_blocchi(self):
        import esporta
        import pandas as pd
        df = pd.DataFrame([{"Ospite": "Mario Rossi", "Alloggio": "Appartamento", "Arrivo": "24/12/2026",
                            "Partenza": "27/12/2026", "Notti": 3, "Ospiti": 4, "Stato": "Confermata",
                            "Telefono": ""}] * 40)
        testo = esporta.testo_whatsapp("Prenotazioni Port Grimaud", [("Prenotazioni", df)], "Attive")
        self.assertTrue(testo.startswith("🏡 *Prenotazioni Port Grimaud*\n_Attive_"))
        self.assertIn("*40 prenotazioni*: ✅ 40 confermata", testo)
        self.assertIn("✅ *Mario Rossi*", testo)
        self.assertIn("📅 *24/12 → 27/12* · 3 notti · 👥 4", testo)
        self.assertLessEqual(len(testo), 1800)
        self.assertTrue(testo.endswith("l'elenco completo è nel PDF_ 📄"))


if __name__ == "__main__":
    unittest.main()
