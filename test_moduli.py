"""Moduli ufficiali compilati (Ed, 10/12/2026): i 5 modelli si riempiono con i dati dei registri."""
import datetime as dt
import io
import unittest

from docx import Document

import contrassegni as c
import moduli

D = dt.date


def dati_prova() -> dict:
    dati = c.completa({})
    dati["ditta"] = {"nome": "Ditta di prova", "deposito": "Comune (CN)", "codice": "IT00PROVA0000"}
    dati["iniziali"]["alcol"] = {"data": "2025-12-31", "litri": 25.0, "grado": 96}
    dati["iniziali"]["prodotto"] = {"data": "2025-12-31", "litri": {"21": 100.0}}
    dati["iniziali"]["contrassegni"] = {"data": "2025-12-31", "quantita": {"0.03|21": 10}}
    M = c.nuovo_movimento
    dati["movimenti"] += [
        M(c.ACQUISTO_ALCOL, D(2026, 7, 15), litri=500.0, grado=96.0, doc_tipo="Fatt.", doc_numero="1401",
          doc_data="2026-07-15", mittente="Fornitore", tipologia="Alcol etilico"),
        M(c.CARICO_CONTRASSEGNI, D(2026, 8, 1), formato=0.5, gradazione=36.0, quantita=790, serie="AAH",
          numero_da=320091, numero_a=320880, documento="DDT 55"),
        M(c.LAVORAZIONE, D(2026, 8, 5), alcol_litri=500.0, grado=96.0, alcolato_litri=1078.0, percentuale=51.2),
        M(c.PRODUZIONE, D(2026, 8, 10), litri={"36": 1510.0}),
        M(c.SCARICO, D(2026, 8, 20), gradazione=36.0, bottiglie={"0.5": 390}, doc_tipo="Nota di consegna",
          doc_numero="12", doc_data="2026-08-20", lotti={"0.5": {"serie": "AAH", "numero_da": 320091,
                                                                 "numero_a": 320480}}),
    ]
    return dati


def testi(doc) -> str:
    return " ".join(moduli._testo(p) for p in doc.element.body.iter(moduli.W + "p"))


def riga(foglio, n):
    return [x.text.strip() for x in moduli.celle(list(foglio.tabella.rows)[n]).values() if x.text.strip()]


class TestModuli(unittest.TestCase):
    def setUp(self):
        self.dati = dati_prova()

    def apri(self, chiave):
        b, avvisi = moduli.compila(chiave, self.dati, 2026)
        return Document(io.BytesIO(b)), avvisi

    def test_modelli_senza_dati_della_ditta(self):
        for f, _ in moduli.MODELLI.values():
            t = testi(Document(str(moduli.CARTELLA / f)))
            self.assertIn("«ANNO»", t)
            self.assertIn("«CODICE_DITTA»", t)

    def test_materie_prime(self):
        doc, avvisi = self.apri("materie_prime")
        self.assertEqual(avvisi, [])
        t = testi(doc)
        self.assertIn("ESERCIZIO FINANZIARIO 2026", t)
        self.assertIn("IT00PROVA0000", t)
        self.assertNotIn("«", t)
        f = moduli.fogli(doc)
        self.assertEqual(riga(f["carico"][0], f["carico"][0].prima)[:5],
                         ["01/01/2026", "Alcol etilico rimanenza 2025", "25", "96", "24"])
        self.assertEqual(riga(f["carico"][0], f["carico"][0].prima + 1)[:5],
                         ["15/07/2026", "Fatt.", "1401", "15/07/2026", "Fornitore"])
        self.assertEqual(riga(f["carico"][0], f["carico"][0].progressivi), ["Progressivi", "525", "504"])
        self.assertEqual(riga(f["scarico"][0], f["scarico"][0].prima), ["05/08/2026", "Alcol etilico", "500", "96",
                                                                       "480"])

    def test_semilavorati_e_prodotto_finito(self):
        doc, _ = self.apri("semilavorati")
        f = moduli.fogli(doc)
        self.assertEqual(riga(f["scarico"][0], f["scarico"][0].prima),
                         ["05/08/2026", "Semilavorato", "1078", "51,20", "551,94"])
        doc, _ = self.apri("prodotto_finito")
        f = moduli.fogli(doc)
        self.assertEqual(riga(f["scarico"][0], f["scarico"][0].prima),
                         ["10/08/2026", "Prodotto finito sfuso", "36", "1510", "543,60"])

    def test_condizionato_in_litri_per_capacita(self):
        doc, _ = self.apri("condizionato")
        f = moduli.fogli(doc)
        self.assertEqual(riga(f["carico"][0], f["carico"][0].prima), ["01/01/2026", "Rimanenza 2025", "21", "21",
                                                                     "100"])
        foglio = f["scarico"][0]
        self.assertIn("0,5 L", riga(foglio, foglio.testa + 1))
        self.assertEqual(riga(foglio, foglio.prima), ["20/08/2026", "Nota di consegna", "12", "Prodotto condizionato",
                                                     "36", "195"])

    def test_contrassegni_con_serie_e_numeri(self):
        doc, _ = self.apri("contrassegni")
        carico, _, scarico, _ = moduli.tabelle_dati(doc)
        r = [x.text.strip() for x in moduli.celle(carico.rows[4]).values()]
        self.assertEqual([x for x in r if x], ["2", "01/08/2026", "DDT 55", "AAH", "320091", "320880", "790"])
        r = [x.text.strip() for x in moduli.celle(scarico.rows[3]).values()]
        self.assertEqual([x for x in r if x], ["1", "20/08/2026", "Nota di consegna 12", "AAH",
                                               "320091", "320480", "390"])

    def test_rimanenze_con_serie(self):
        """Ed: serie e numeri anche per le rimanenze iniziali; se i lotti non fanno la rimanenza, senza serie."""
        self.dati["iniziali"]["contrassegni"]["lotti"] = [
            {"formato": "0.03", "gradazione": "21", "serie": "AFP", "numero_da": 712282, "numero_a": 712285},
            {"formato": "0.03", "gradazione": "21", "serie": "ACH", "numero_da": 282601, "numero_a": 282606}]
        doc, _ = self.apri("contrassegni")
        carico = moduli.tabelle_dati(doc)[0]
        righe = [[x.text.strip() for x in moduli.celle(carico.rows[i]).values() if x.text.strip()] for i in (3, 4)]
        self.assertEqual(righe[0], ["1", "01/01/2026", "Rimanenze iniziali", "AFP", "712282", "712285", "4"])
        self.assertEqual(righe[1], ["2", "01/01/2026", "Rimanenze iniziali", "ACH", "282601", "282606", "6"])
        self.dati["iniziali"]["contrassegni"]["lotti"].pop()
        doc, _ = self.apri("contrassegni")
        r = [x.text.strip() for x in moduli.celle(moduli.tabelle_dati(doc)[0].rows[3]).values() if x.text.strip()]
        self.assertEqual(r, ["1", "01/01/2026", "Rimanenze iniziali", "AFP", "10"])   # la serie del registro

    def test_lotti_dalla_tabella(self):
        import pandas as pd
        import vista_contrassegni as v
        df = pd.DataFrame([["L 0,5", "aah", 320091, 320880], [None, "", None, None],
                           ["L 0,5", "X", 10, 5]], columns=v.COLONNE_LOTTI)
        lotti, errori = v.lotti_da_tabella(df, ["0.5"], ["36"])
        self.assertEqual(lotti, [{"formato": "0.5", "serie": "AAH", "numero_da": 320091, "numero_a": 320880}])
        self.assertEqual(len(errori), 1)

    def test_righe_in_piu(self):
        """Più movimenti di quante righe ha il modello: si aggiungono righe all'ultimo foglio."""
        self.dati["movimenti"] += [c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 9, 1), litri=1.0, grado=96.0)
                                   for _ in range(70)]
        doc, avvisi = self.apri("materie_prime")
        self.assertTrue(any("Righe in più" in a for a in avvisi))
        ultimo = moduli.fogli(doc)["carico"][-1]
        self.assertEqual(riga(ultimo, ultimo.progressivi), ["Progressivi", "595", "571,20"])

    def test_ultimo_numero(self):
        self.assertEqual(c.ultimo_numero(320091, 790), 320880)
        self.assertIsNone(c.ultimo_numero("", 5))


if __name__ == "__main__":
    unittest.main()


class TestDatiMancanti(unittest.TestCase):
    """Ed (10/12/2026): se mancano dati il cruscotto lo dice prima di scaricare il registro ufficiale."""

    def test_cosa_manca(self):
        import datetime as dt
        import contrassegni as c
        import moduli
        dati = c.dati_vuoti()
        dati["movimenti"].append(c.nuovo_movimento(c.ACQUISTO_ALCOL, dt.date(2026, 3, 1), litri=100, grado=96))
        dati["movimenti"].append(c.nuovo_movimento(c.CARICO_CONTRASSEGNI, dt.date(2026, 3, 2), formato=0.5,
                                                   gradazione=21, quantita=50))
        mp = moduli.dati_mancanti("materie_prime", dati, 2026)
        self.assertTrue(any("Dati della ditta" in x for x in mp))
        self.assertTrue(any("Acquisto di alcol del 01/03/2026" in x and "numero del documento" in x for x in mp))
        co = moduli.dati_mancanti("contrassegni", dati, 2026)
        self.assertTrue(any("Acquisto del 02/03/2026" in x and "serie" in x and "numeri" in x for x in co))
        dati["ditta"] = {"nome": "Ditta", "deposito": "Via", "codice": "IT00"}
        dati["movimenti"][0].update(doc_numero="12", doc_data="2026-03-01", mittente="Fornitore")
        dati["movimenti"][1].update(serie="AAH", numero_da=1, numero_a=50)
        self.assertEqual(moduli.dati_mancanti("materie_prime", dati, 2026), [])
        self.assertEqual(moduli.dati_mancanti("contrassegni", dati, 2026), [])

