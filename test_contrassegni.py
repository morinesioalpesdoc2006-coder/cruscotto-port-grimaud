"""Test dei registri contrassegni con i dati del foglio Cartel2.xlsx (dicembre 2023)."""
# Il foglio del 2023 scriveva 23%, ma la gradazione giusta è sempre 21% (Ed, 9/12/2026).
import copy
import datetime as dt
import json
import os
import tempfile
import threading
import time
import unittest
from unittest import mock
from pathlib import Path

import contrassegni as c

D = dt.date


def dati_foglio() -> dict:
    """Gli stessi numeri del foglio Excel, inseriti come movimenti."""
    dati = c.dati_vuoti()
    dati["iniziali"]["alcol"] = {"data": "2022-07-22", "litri": 198}
    dati["iniziali"]["bottiglie"] = {"data": "2022-11-23", "quantita": {"0.03": 200, "0.5": 1277, "1": 25}}
    mov = dati["movimenti"]
    mov += [
        c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2023, 7, 21), litri=517, documento="fattura"),
        c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2023, 7, 21), litri=42, documento="al dettaglio"),
        c.nuovo_movimento(c.CARICO_BOTTIGLIE, D(2023, 4, 26), formato=0.03, quantita=340, causale=c.CAUSALE_ACQUISTO),
        c.nuovo_movimento(c.CARICO_BOTTIGLIE, D(2023, 10, 24), formato=0.03, quantita=350, causale=c.CAUSALE_ACQUISTO),
        c.nuovo_movimento(c.CARICO_BOTTIGLIE, D(2023, 11, 1), formato=1, quantita=5, causale=c.CAUSALE_RIUTILIZZO),
        c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2023, 6, 27), formato=0.03, gradazione=36, quantita=500),
        c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2023, 6, 27), formato=0.5, gradazione=21, quantita=50),
        c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2023, 6, 27), formato=0.5, gradazione=36, quantita=970),
        c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2023, 6, 27), formato=1, gradazione=36, quantita=30),
        c.nuovo_movimento(c.LAVORAZIONE, D(2023, 7, 25), alcol_litri=559, alcolato_litri=846, percentuale=51.22),
        c.nuovo_movimento(c.LAVORAZIONE, D(2023, 7, 25), alcol_litri=198, alcolato_litri=None, percentuale=None),
        c.nuovo_movimento(c.PRODUZIONE, D(2023, 9, 1), litri={"21": 1235, "36": 301}),
        c.nuovo_movimento(c.SCARICO, D(2023, 12, 1), gradazione=21, bottiglie={"0.03": 0, "0.5": 50, "1": 0}),
        c.nuovo_movimento(c.SCARICO, D(2023, 12, 1), gradazione=36, bottiglie={"0.03": 400, "0.5": 500, "1": 10}),
    ]
    return dati


class TestFoglio(unittest.TestCase):
    def setUp(self):
        self.r = c.riepiloga(dati_foglio())

    def test_alcol(self):
        self.assertEqual(self.r.alcol["iniziale"], 198)
        self.assertEqual(self.r.alcol["totale_acquisti"], 559)
        self.assertEqual(self.r.alcol["totale"], 757)
        self.assertEqual(self.r.alcol["utilizzato"], 757)
        self.assertEqual(self.r.alcol["finale"], 0)

    def test_bottiglie(self):
        b = self.r.bottiglie
        self.assertEqual([b[f]["totale"] for f in ("0.03", "0.5", "1")], [890, 1277, 30])
        self.assertEqual([b[f]["finale"] for f in ("0.03", "0.5", "1")], [490, 727, 20])

    def test_contrassegni(self):
        """Ed (11/12/2026): contrassegni solo per formato (21% e 36% insieme)."""
        r = self.r.contrassegni
        self.assertEqual(r["0.03"]["finale"], 100)
        self.assertEqual(r["0.5"]["finale"], 470)
        self.assertEqual(r["1"]["finale"], 20)
        self.assertEqual(r["0.5"]["utilizzati"], 550)
        self.assertEqual(self.r.contrassegni_chiavi, ["0.02", "0.03", "0.5", "0.7", "1"])

    def test_vecchie_rimanenze_per_gradazione_si_sommano(self):
        dati = c.dati_vuoti()
        dati["iniziali"]["contrassegni"]["quantita"] = {"0.5|21": 7, "0.5|36": 3, "1|36": 2}
        self.assertEqual(c.riepiloga(dati).contrassegni["0.5"]["iniziale"], 10)     # anche senza `completa`
        c.completa(dati)
        self.assertEqual(dati["iniziali"]["contrassegni"]["quantita"], {"0.5": 10, "1": 2})

    def test_scarico_e_prodotto(self):
        s = self.r.scarico
        self.assertEqual(s["21"]["totale_litri"], 25)
        self.assertEqual(s["36"]["litri"], {"0.02": 0, "0.03": 12, "0.5": 250, "0.7": 0, "1": 10})
        self.assertEqual(s["36"]["totale_litri"], 272)
        self.assertEqual(self.r.prodotto["21"]["finale"], 1210)
        self.assertEqual(self.r.prodotto["36"]["finale"], 29)

    def test_semilavorato(self):
        self.assertAlmostEqual(self.r.semilavorato["percentuale_media"], 51.22)
        self.assertAlmostEqual(self.r.semilavorato["anidro_alcolato"], 846 * 0.5122)
        self.assertEqual(len(c.andamento_percentuale(dati_foglio())), 1)

    def test_quadra_con_avviso_dato_mancante(self):
        self.assertTrue(self.r.quadra)
        self.assertEqual([k.livello for k in self.r.controlli], ["avviso"])   # la lavorazione dei 198 L
        self.assertIn("manca", self.r.controlli[0].messaggio)

    def test_excel(self):
        contenuto = c.esporta_excel(dati_foglio(), self.r)
        self.assertTrue(contenuto.startswith(b"PK"))


class TestControlli(unittest.TestCase):
    def test_scarico_oltre_giacenza(self):
        dati = dati_foglio()
        dati["movimenti"].append(c.nuovo_movimento(c.SCARICO, D(2023, 12, 2), gradazione=36,
                                                   bottiglie={"0.03": 0, "0.5": 0, "1": 25}))
        r = c.riepiloga(dati)
        self.assertFalse(r.quadra)
        testi = " ".join(k.messaggio for k in r.controlli if k.livello == "errore")
        self.assertIn("Bottiglie L 1", testi)          # 20 rimaste, 25 scaricate
        self.assertIn("Contrassegni L 1", testi)
        self.assertNotIn("Prodotto finito", testi)      # 25 L < 29 L disponibili

    def test_alcol_mancante(self):
        dati = dati_foglio()
        dati["movimenti"].append(c.nuovo_movimento(c.LAVORAZIONE, D(2023, 12, 3), alcol_litri=10,
                                                   alcolato_litri=15, percentuale=50))
        r = c.riepiloga(dati)
        self.assertFalse(r.quadra)
        self.assertIn("supera quello disponibile di 10 L", r.controlli[-1].messaggio)
        self.assertEqual(r.controlli[-1].registro, "alcol")

    def test_alcol_mai_oltre_il_disponibile(self):
        dati = dati_foglio()
        self.assertEqual(c.errori_alcol(dati), [])
        self.assertEqual(c.alcol_disponibile(dati, D(2023, 7, 21)), 757)   # 198 + 517 + 42
        self.assertEqual(c.alcol_disponibile(dati, D(2023, 7, 20)), 198)   # prima degli acquisti
        # Eliminare un acquisto già usato in lavorazione è un errore.
        senza = dict(dati, movimenti=[m for m in dati["movimenti"] if m.get("litri") != 42])
        errori = c.errori_alcol(senza)
        self.assertEqual(len(errori), 1)
        self.assertIn("supera quello disponibile di 42 L", errori[0])
        # Una lavorazione datata prima dell'acquisto che la copre è un errore anche se il totale torna.
        prima = dati_foglio()
        prima["iniziali"]["alcol"]["litri"] = 0
        prima["movimenti"].append(c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2023, 8, 1), litri=198))
        self.assertEqual(c.riepiloga(prima).alcol["finale"], 0)
        self.assertTrue(c.errori_alcol(prima))
        # Bottiglie sotto zero non sono errori di alcol.
        dati["movimenti"].append(c.nuovo_movimento(c.SCARICO, D(2023, 12, 2), gradazione=36,
                                                   bottiglie={"1": 25}))
        self.assertEqual(c.errori_alcol(dati), [])

    def test_periodo(self):
        """Le rimanenze iniziali di un periodo sono quelle finali del precedente."""
        dati = dati_foglio()
        r = c.riepiloga(dati, da=D(2023, 12, 1), a=D(2023, 12, 31))
        self.assertEqual(r.alcol["iniziale"], 0)
        self.assertEqual(r.alcol["totale_acquisti"], 0)
        self.assertEqual(r.bottiglie["0.03"]["iniziale"], 890)
        self.assertEqual(r.prodotto["36"]["iniziale"], 301)
        self.assertEqual(r.prodotto["36"]["finale"], 29)
        prima = c.riepiloga(dati, a=D(2023, 7, 31))
        self.assertEqual(prima.alcol["finale"], 0)
        self.assertEqual(prima.prodotto["21"]["finale"], 0)

    def test_archivio(self):
        with tempfile.TemporaryDirectory() as cartella:
            archivio = c.Archivio(Path(cartella) / "sotto" / "registri.json")
            self.assertEqual(archivio.carica()["movimenti"], [])
            archivio.salva(dati_foglio())
            self.assertEqual(c.riepiloga(archivio.carica()).bottiglie["0.5"]["finale"], 727)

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

        archivio = c.ArchivioDrive("id-finto", api=DriveFinto())
        self.assertEqual(archivio.carica()["movimenti"], [])          # file appena creato: "{}"
        archivio.salva(dati_foglio())
        self.assertEqual(c.riepiloga(archivio.carica()).bottiglie["0.5"]["finale"], 727)


class TestRettifiche(unittest.TestCase):
    """Rotture, contrassegni deteriorati, cali e conteggi correggono le giacenze e restano nei registri."""

    def setUp(self):
        self.dati = dati_foglio()
        self.dati["movimenti"] += [
            c.nuovo_movimento(c.RETTIFICA, D(2023, 12, 5), registro="bottiglie", formato=0.5, quantita=-7,
                              causale="rottura"),
            c.nuovo_movimento(c.RETTIFICA, D(2023, 12, 5), registro="contrassegni", formato=0.5, gradazione=36,
                              quantita=-10, causale="deterioramento"),
            c.nuovo_movimento(c.RETTIFICA, D(2023, 12, 6), registro="prodotto", gradazione=21, quantita=-2.5,
                              causale="calo"),
            c.nuovo_movimento(c.RETTIFICA, D(2023, 12, 6), registro="bottiglie", formato=1, quantita=3,
                              causale="conteggio di inventario"),
        ]
        self.r = c.riepiloga(self.dati)

    def test_giacenze_corrette(self):
        self.assertEqual(self.r.bottiglie["0.5"]["finale"], 720)
        self.assertEqual(self.r.bottiglie["0.5"]["rettifiche"], -7)
        self.assertEqual(self.r.bottiglie["1"]["finale"], 23)
        self.assertEqual(self.r.contrassegni["0.5"]["finale"], 460)
        self.assertEqual(self.r.prodotto["21"]["finale"], 1207.5)
        self.assertEqual(len(self.r.rettifiche), 4)
        self.assertTrue(self.r.quadra)

    def test_il_registro_somma(self):
        """totale − scaricate + rettifiche = rimanenza finale, come in un registro compilato a mano."""
        for f, v in self.r.bottiglie.items():
            self.assertAlmostEqual(v["totale"] - v["scaricate"] + v["rettifiche"], v["finale"], msg=f)
        for k, v in self.r.contrassegni.items():
            self.assertAlmostEqual(v["totale"] - v["utilizzati"] + v["rettifiche"], v["finale"], msg=k)
        for g, v in self.r.prodotto.items():
            self.assertAlmostEqual(v["totale"] - v["scaricato"] + v["rettifiche"], v["finale"], msg=g)

    def test_descrizione_e_excel(self):
        testi = [c.descrivi(m) for m in self.r.rettifiche]
        self.assertIn("Bottiglie L 0,5: −7 (rottura)", testi)
        self.assertIn("Prodotto finito 21%: −2,5 L (calo)", testi)
        self.assertTrue(c.esporta_excel(self.dati, self.r).startswith(b"PK"))

    def test_rettifica_oltre_la_giacenza_e_segnalata(self):
        self.dati["movimenti"].append(c.nuovo_movimento(c.RETTIFICA, D(2023, 12, 7), registro="alcol",
                                                        quantita=-5, causale="calo"))
        self.assertTrue(c.errori_alcol(self.dati))       # l'alcol era già a zero: non si salva


class TestSempre21(unittest.TestCase):
    """Ed (9/12/2026): la gradazione è sempre 21%, mai 23%."""

    def test_file_nuovo_e_21(self):
        self.assertEqual(c.dati_vuoti()["gradazioni"], [21.0, 36.0])

    def test_ogni_23_diventa_21(self):
        dati = c.dati_vuoti()
        dati["gradazioni"] = [23.0, 36.0]
        dati["iniziali"]["prodotto"]["litri"] = {"23": 10, "36": 5}
        dati["iniziali"]["contrassegni"]["quantita"] = {"0.5|23": 7, "0.5|36": 3}
        dati["movimenti"] = [
            c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 12, 1), formato=0.5, gradazione=23, quantita=10),
            c.nuovo_movimento(c.PRODUZIONE, D(2026, 12, 2), litri={"23": 4, "21": 1})]
        c.completa(dati)
        self.assertEqual(dati["gradazioni"], [21.0, 36.0])
        self.assertEqual(dati["iniziali"]["prodotto"]["litri"], {"21": 10, "36": 5})
        self.assertEqual(dati["iniziali"]["contrassegni"]["quantita"], {"0.5": 10})
        self.assertEqual(dati["movimenti"][0]["gradazione"], 21.0)
        self.assertEqual(dati["movimenti"][1]["litri"], {"21": 5})
        self.assertNotIn("23", c.riepiloga(dati).gradazioni)

    def test_tabella_a_fasce(self):
        import vista_contrassegni as v
        dati = c.dati_vuoti()
        dati["movimenti"] = [c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 12, 1), formato=0.5, gradazione=21,
                                               quantita=40)]
        pagina = v.griglie_html(c.riepiloga(dati))
        self.assertEqual(pagina.count('class="cs-fascia'), 6)          # 5 formati + prodotto finito
        self.assertIn('aria-label="Contrassegni 0,5 L: 40 pezzi"', pagina)
        self.assertNotIn("23%", pagina)


class TestFormatiNuovi(unittest.TestCase):
    """Ed (10/12/2026): bottiglie da 0,02 e 0,7 L con i relativi contrassegni, in tutte le pagine."""

    def test_file_nuovo(self):
        self.assertEqual(c.dati_vuoti()["formati"], [0.02, 0.03, 0.5, 0.7, 1.0])

    def test_archivio_vecchio_li_riceve_una_volta(self):
        dati = c.dati_vuoti()
        dati["versione"], dati["formati"] = 1, [0.03, 0.5, 1.0]
        c.completa(dati)
        self.assertEqual(dati["formati"], [0.02, 0.03, 0.5, 0.7, 1.0])
        r = c.riepiloga(dati)
        self.assertEqual(r.formati, ["0.02", "0.03", "0.5", "0.7", "1"])
        self.assertIn("0.7", r.contrassegni)
        self.assertIn("0.02", r.contrassegni)
        dati["formati"] = [0.03, 0.5, 1.0]          # se poi Ed li toglie dalle impostazioni non tornano
        c.completa(dati)
        self.assertEqual(dati["formati"], [0.03, 0.5, 1.0])

    def test_in_tutte_le_pagine(self):
        import vista_contrassegni as v
        dati = c.dati_vuoti()
        dati["movimenti"] = [c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 12, 1), formato=0.7, gradazione=36,
                                               quantita=12)]
        r = c.riepiloga(dati)
        self.assertIn('aria-label="Contrassegni 0,7 L: 12 pezzi"', v.griglie_html(r))
        self.assertIn("0,02 L", v.griglie_html(r))
        self.assertTrue(c.esporta_excel(dati, r))


def _app_contrassegni():
    import vista_contrassegni as v
    v.mostra()


class TestSerieNelRegistro(unittest.TestCase):
    """Ed (10/12/2026): nel registro Contrassegni una riga Serie fuori dai totali, solo da leggere: la serie si
    scrive in Acquisto contrassegni e si corregge con Modifica."""

    def setUp(self):
        self.dati = c.dati_vuoti()
        self.dati["iniziali"]["contrassegni"] = {"data": "2026-01-01", "quantita": {"0.5|36": 10}, "lotti": [
            {"formato": "0.5", "gradazione": "36", "serie": "AFP", "numero_da": 100, "numero_a": 109}]}

    def test_serie_del_tipo(self):
        self.assertEqual(c.serie_contrassegno(self.dati, "0.5"), "AFP")         # dai lotti in rimanenza
        self.dati["movimenti"].append(c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 3, 1), formato=0.5,
                                                        gradazione=36, quantita=20, serie="AAH"))
        self.assertEqual(c.serie_contrassegno(self.dati, "0.5"), "AAH")         # dall'ultimo acquisto
        self.dati["movimenti"][0]["serie"] = "ACX"                                  # corretta con Modifica
        self.assertEqual(c.serie_contrassegno(self.dati, "0.5"), "ACX")
        self.assertEqual(c.serie_contrassegno(self.dati, "1"), "")

    def test_riga_nella_tabella(self):
        from streamlit.testing.v1 import AppTest

        def app():
            import vista_contrassegni as v
            df = v.tabella({"Acquisti": [5, 0], "Serie": ["AAH", ""], "Totale": [5, 0]}, ["L 0,5", "L 1"], 0,
                           segna=True)
            import streamlit as st
            st.session_state["righe"] = df.to_dict("records")
        at = AppTest.from_function(app, default_timeout=60)
        at.run()
        self.assertFalse(at.exception)
        self.assertEqual(at.session_state["righe"][1], {"Voce": "Serie", "L 0,5": "AAH", "L 1": ""})
        codice = "".join(x.proto.body for x in at.get("html"))
        self.assertNotIn("<input", codice)                        # niente caselle: si legge soltanto
        self.assertIn('<th scope="row" class="mano">Serie', codice.replace('<span class="r1" title="Serie">', ''))

    def test_nel_modulo_ufficiale(self):
        import io
        import moduli
        from docx import Document
        self.dati["iniziali"]["contrassegni"]["lotti"] = []
        self.dati["movimenti"].append(c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 3, 1), formato=0.5,
                                                        gradazione=36, quantita=20, serie="ACX"))
        doc = Document(io.BytesIO(moduli.compila("contrassegni", self.dati, 2026)[0]))
        riga = [x.text.strip() for x in moduli.celle(moduli.tabelle_dati(doc)[0].rows[3]).values() if x.text.strip()]
        self.assertEqual(riga, ["1", "01/01/2026", "Rimanenze iniziali", "ACX", "10"])


class TestRimanenzeBloccate(unittest.TestCase):
    """Ed (10/12/2026): le rimanenze iniziali si scrivono nel registro («Rimanenza iniziale», anche dopo i movimenti)
    o da Modifica; «Dati della ditta e formati» non le tocca."""

    def setUp(self):
        self.cartella = tempfile.TemporaryDirectory()
        self.file = Path(self.cartella.name) / "contrassegni.json"
        dati = c.dati_vuoti()
        dati["iniziali"]["alcol"] = {"data": "2026-01-01", "litri": 25.0, "grado": 96}
        dati["movimenti"] = [c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 1), litri=100.0)]
        self.file.write_text(json.dumps(dati), encoding="utf-8")
        self._prima = os.environ.get("CONTRASSEGNI_FILE")
        os.environ["CONTRASSEGNI_FILE"] = str(self.file)
        import vista_contrassegni as v
        v._apri.clear()

    def tearDown(self):
        if self._prima is None:
            os.environ.pop("CONTRASSEGNI_FILE", None)
        else:
            os.environ["CONTRASSEGNI_FILE"] = self._prima
        self.cartella.cleanup()

    def apri(self, **stato):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_function(_app_contrassegni, default_timeout=60)
        for k, val in stato.items():
            at.session_state[k] = val
        at.run()
        self.assertFalse(at.exception)
        return at

    def salvati(self):
        return json.loads(self.file.read_text(encoding="utf-8"))

    def test_ditta_e_formati_non_toccano_le_rimanenze(self):
        """Ed (10/12/2026): «Dati della ditta e formati» (ex Impostazioni) non ha più le rimanenze iniziali."""
        at = self.apri(vista_contrassegni="Registri")
        self.assertFalse(any(n.label == "Litri idrati" for n in at.number_input))
        self.assertTrue(any("Qui non si modificano i registri" in h.proto.body for h in at.get("html")))
        next(x for x in at.text_input if x.label == "Ditta (denominazione)").set_value("Ditta di prova")
        next(b for b in at.button if b.label == "Salva").click().run()
        self.assertFalse(at.exception)
        salvati = self.salvati()
        self.assertEqual(salvati["ditta"]["nome"], "Ditta di prova")
        self.assertEqual(salvati["iniziali"]["alcol"]["litri"], 25.0)

    def test_correzione_da_modifica(self):
        at = self.apri(contr_modifica="alcol", contr_ritorno="Registri")
        scelta = at.selectbox[0]
        self.assertIn("Rimanenza iniziale · al 01/01/2026", scelta.options)
        scelta.set_value("rimanenza").run()
        litri = next(n for n in at.number_input if n.label == "Litri idrati")
        self.assertFalse(litri.disabled)
        litri.set_value(40.0)
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(self.salvati()["iniziali"]["alcol"]["litri"], 40.0)

    def test_dal_registro_anche_con_movimenti(self):
        """Ed (10/12/2026): la rimanenza iniziale si scrive dal registro anche dopo aver registrato movimenti."""
        at = self.apri(contr_rimanenza="alcol", contr_ritorno="Registri")
        litri = next(n for n in at.number_input if n.label == "Litri idrati")
        self.assertFalse(litri.disabled)
        litri.set_value(55.0)
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(self.salvati()["iniziali"]["alcol"]["litri"], 55.0)

    def test_blocca_e_sblocca(self):
        """Ed (10/12/2026): una volta caricate le rimanenze iniziali si bloccano (per non perderle) e si sbloccano."""
        at = self.apri(contr_rimanenza="alcol", contr_ritorno="Registri")
        next(n for n in at.number_input if n.label == "Litri idrati").set_value(60.0)
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertFalse(at.exception)
        salvati = self.salvati()
        self.assertEqual(salvati["iniziali"]["alcol"]["litri"], 60.0)
        self.assertTrue(salvati["blocchi_iniziali"]["alcol"])          # bloccate subito (casella già spuntata)
        at = self.apri(contr_rimanenza="alcol", contr_ritorno="Registri")
        self.assertTrue(next(n for n in at.number_input if n.label == "Litri idrati").disabled)
        self.assertFalse(any(b.label == "Salva le rimanenze iniziali" for b in at.button))
        next(b for b in at.button if b.label == "Sblocca").click().run()
        self.assertFalse(at.exception)
        self.assertFalse(self.salvati()["blocchi_iniziali"]["alcol"])
        self.assertEqual(self.salvati()["iniziali"]["alcol"]["litri"], 60.0)     # sbloccare non cambia i dati
        at = self.apri(contr_rimanenza="alcol", contr_ritorno="Registri")
        self.assertFalse(next(n for n in at.number_input if n.label == "Litri idrati").disabled)
        self.assertFalse(any(b.label == "Blocca senza cambiare" for b in at.button))   # tolto: basta la casella
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertTrue(self.salvati()["blocchi_iniziali"]["alcol"])

    def test_lotti_a_riquadri(self):
        """Ed (10/12/2026): serie e numeri in campi normali (prima una tabella che non sembrava modificabile)."""
        at = self.apri(contr_rimanenza="contrassegni", contr_ritorno="Registri")
        self.assertEqual(len([x for x in at.text_input if x.label == "Serie"]), 1)
        next(b for b in at.button if b.label == "Aggiungi un lotto").click().run()
        self.assertEqual(len([x for x in at.text_input if x.label == "Serie"]), 2)
        next(b for b in at.button if b.label == "Togli questo lotto").click().run()
        self.assertEqual(len([x for x in at.text_input if x.label == "Serie"]), 1)
        self.assertFalse(any(s.label == "Gradazione" for s in at.selectbox))    # Ed (11/12): niente gradazione
        campo = next(n for n in at.number_input if n.label.startswith("L "))     # prima casella per formato
        campo.set_value(10)
        next(s for s in at.selectbox if s.label == "Formato").set_value(campo.label)
        next(x for x in at.text_input if x.label == "Serie").set_value("aah")
        next(x for x in at.text_input if x.label == "Dal numero").set_value("320091")
        next(x for x in at.text_input if x.label == "Al numero").set_value("320100")
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertFalse(at.exception)
        lotti = self.salvati()["iniziali"]["contrassegni"]["lotti"]
        self.assertEqual([(x["serie"], x["numero_da"], x["numero_a"]) for x in lotti], [("AAH", 320091, 320100)])

    def test_per_cominciare_salta_le_bloccate(self):
        dati = self.salvati()
        dati["blocchi_iniziali"] = {"alcol": True}
        self.file.write_text(json.dumps(dati), encoding="utf-8")
        at = self.apri(contr_iniziali=True, contr_ritorno="Situazione")
        self.assertTrue(next(n for n in at.number_input if n.label == "Litri idrati").disabled)
        next(b for b in at.button if b.label == "Salva le rimanenze iniziali").click().run()
        self.assertFalse(at.exception)
        self.assertEqual(self.salvati()["iniziali"]["alcol"]["litri"], 25.0)

    def test_senza_movimenti_si_scrivono(self):
        dati = self.salvati()
        dati["movimenti"] = []
        self.file.write_text(json.dumps(dati), encoding="utf-8")
        at = self.apri(contr_iniziali=True, contr_ritorno="Situazione")
        self.assertFalse(next(n for n in at.number_input if n.label == "Litri idrati").disabled)


class TestModifica(unittest.TestCase):
    """Ed (10/12/2026): in ogni registro "Modifica" per correggere quanto inserito prima (diverso da Rettifica)."""

    def setUp(self):
        self.cartella = tempfile.TemporaryDirectory()
        self.file = Path(self.cartella.name) / "contrassegni.json"
        dati = c.dati_vuoti()
        dati["movimenti"] = [
            c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 1), litri=100.0, documento="Ft 1"),
            c.nuovo_movimento(c.CARICO_BOTTIGLIE, D(2026, 12, 2), formato=0.5, quantita=10, causale="acquisto"),
            c.nuovo_movimento(c.CARICO_CONTRASSEGNI, D(2026, 12, 2), formato=0.5, gradazione=36, quantita=10),
            c.nuovo_movimento(c.LAVORAZIONE, D(2026, 12, 3), alcol_litri=50.0, alcolato_litri=None,
                              percentuale=None),
            c.nuovo_movimento(c.PRODUZIONE, D(2026, 12, 4), litri={"36": 20.0}),
            c.nuovo_movimento(c.SCARICO, D(2026, 12, 5), gradazione=36, bottiglie={"0.5": 4}),
            c.nuovo_movimento(c.RETTIFICA, D(2026, 12, 6), registro="bottiglie", formato=0.5, quantita=-1,
                              causale="rottura")]
        self.dati = dati
        self.file.write_text(json.dumps(dati), encoding="utf-8")
        self._prima = os.environ.get("CONTRASSEGNI_FILE")
        os.environ["CONTRASSEGNI_FILE"] = str(self.file)
        import vista_contrassegni as v
        v._apri.clear()          # l'archivio in memoria punta al file del test precedente

    def tearDown(self):
        if self._prima is None:
            os.environ.pop("CONTRASSEGNI_FILE", None)
        else:
            os.environ["CONTRASSEGNI_FILE"] = self._prima
        self.cartella.cleanup()

    def apri(self, registro):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_function(_app_contrassegni, default_timeout=60)
        at.session_state["contr_modifica"] = registro
        at.session_state["contr_ritorno"] = "Registri"
        at.run()
        self.assertFalse(at.exception)
        return at

    def salvati(self):
        return {m["id"]: m for m in json.loads(self.file.read_text(encoding="utf-8"))["movimenti"]}

    def campo(self, at, etichetta):
        return next(n for n in at.number_input if n.label == etichetta)

    def salva(self, at):
        next(b for b in at.button if b.label == "Salva modifiche").click()
        at.run()
        self.assertFalse(at.exception)

    def test_ogni_registro_si_apre_con_i_valori_salvati(self):
        for registro in ("alcol", "bottiglie", "contrassegni", "semilavorato", "prodotto", "scarichi"):
            with self.subTest(registro=registro):
                at = self.apri(registro)
                self.assertTrue(any(b.label == "Salva modifiche" for b in at.button))
        self.assertEqual(self.campo(self.apri("alcol"), "Litri idrati").value, 100.0)

    def test_corregge_lo_stesso_movimento(self):
        at = self.apri("alcol")
        self.campo(at, "Litri idrati").set_value(120.0)
        at.run()
        self.salva(at)
        acquisto = self.salvati()[self.dati["movimenti"][0]["id"]]
        self.assertEqual(acquisto["litri"], 120.0)
        self.assertEqual(acquisto["documento"], "Ft 1")
        self.assertEqual(len(self.salvati()), 7)            # nessun movimento nuovo

    def test_completa_la_lavorazione(self):
        at = self.apri("semilavorato")
        self.campo(at, "Alcolato ottenuto (litri)").set_value(80.0)
        self.campo(at, "% alcol").set_value(51.2)
        at.run()
        self.salva(at)
        lav = self.salvati()[self.dati["movimenti"][3]["id"]]
        self.assertEqual((lav["alcolato_litri"], lav["percentuale"]), (80.0, 51.2))

    def test_rettifica_tra_i_dati_del_registro(self):
        at = self.apri("bottiglie")
        voci = at.selectbox[0].options                       # dal più recente: prima la rettifica, poi il carico
        self.assertEqual(len(voci), 3)                       # in fondo la rimanenza iniziale
        self.assertIn("Rettifica", voci[0])
        self.assertIn("Carico bottiglie", voci[1])
        self.assertIn("Rimanenza iniziale", voci[2])

    def test_sotto_zero_chiede_conferma(self):
        at = self.apri("scarichi")
        self.campo(at, "Bottiglie L 0,5").set_value(30)
        at.run()
        self.assertTrue(at.warning)
        self.salva(at)
        self.assertEqual(self.salvati()[self.dati["movimenti"][5]["id"]]["bottiglie"], {"0.5": 4})   # non salvato
        next(x for x in at.checkbox if x.label.startswith("Salva lo stesso")).check()
        at.run()
        self.salva(at)
        self.assertEqual(self.salvati()[self.dati["movimenti"][5]["id"]]["bottiglie"], {"0.5": 30})

    def test_registra_acquisto_alcol_come_il_registro(self):
        from streamlit.testing.v1 import AppTest
        at = AppTest.from_function(_app_contrassegni, default_timeout=60)
        at.session_state["contr_registra"] = True
        at.session_state["contr_tipo"] = c.ACQUISTO_ALCOL
        at.run()
        self.campo(at, "Litri idrati").set_value(150.0)
        next(x for x in at.text_input if x.label == "Numero documento").input("1529")
        next(x for x in at.text_input if x.label == "Mittente (fornitore)").input("Alcoolital Srl")
        at.run()
        next(b for b in at.button if b.label == "Salva acquisto").click()
        at.run()
        self.assertFalse(at.exception)
        nuovo = [m for m in self.salvati().values() if m.get("doc_numero") == "1529"][0]
        self.assertEqual((nuovo["litri"], nuovo["grado"], nuovo["doc_tipo"], nuovo["mittente"]),
                         (150.0, 96.0, "Fatt.", "Alcoolital Srl"))

    def test_note_e_pulsante_in_ogni_registro(self):
        import vista_contrassegni as v
        self.assertEqual(set(v.TIPI_REGISTRO), {"alcol", "bottiglie", "contrassegni", "semilavorato", "prodotto",
                                                 "scarichi"})
        sorgente = Path(v.__file__).read_text(encoding="utf-8")
        self.assertIn('"Modifica", key=f"mod-{registro}"', sorgente)
        self.assertIn("non legate al consumo", v.QUADRETTO_MODIFICA_RETTIFICA)


class TestLitriAnidri(unittest.TestCase):
    """Ed (10/12/2026): alcol in litri idrati con il grado; anidri = idrati × grado / 100 (registro ufficiale)."""

    def setUp(self):
        dati = c.dati_vuoti()
        dati["iniziali"]["alcol"] = {"data": "2025-01-01", "litri": 25.0}          # senza grado: 96
        dati["movimenti"] = [
            c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 7, 15), litri=500.0, grado=96.0, doc_tipo="Fatt.",
                              doc_numero="1401", doc_data="2026-07-15", mittente="Alcoolital Srl"),
            c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 7, 30), litri=150.0, documento="96 gradazione"),
            c.nuovo_movimento(c.LAVORAZIONE, D(2026, 8, 1), alcol_litri=600.0, alcolato_litri=900.0,
                              percentuale=50.0)]
        self.dati = dati
        self.r = c.riepiloga(dati)

    def test_come_il_registro_di_ed(self):
        righe = c.carico_alcol(self.r)
        self.assertEqual([x[6:9] for x in righe[:3]], [[25.0, 96.0, 24.0], [500.0, 96.0, 480.0], [150.0, 96.0, 144.0]])
        self.assertEqual(righe[1][:5], ["15/07/2026", "Fatt.", "1401", "15/07/2026", "Alcoolital Srl"])
        self.assertEqual(righe[2][9], "96 gradazione")             # il vecchio campo documento va nelle note
        self.assertEqual(righe[-1][0], "Totale")
        self.assertAlmostEqual(righe[-1][8], 648.0)

    def test_rimanenze_e_semilavorato(self):
        a = self.r.alcol
        self.assertAlmostEqual(a["finale"], 75.0)
        self.assertAlmostEqual(a["finale_anidri"], 72.0)
        self.assertAlmostEqual(a["utilizzato_anidri"], 576.0)
        l = self.r.lavorazioni[0]
        self.assertEqual((l["alcol_grado"], l["alcol_anidri"]), (96.0, 576.0))

    def test_prodotto_finito_in_litri_anidri(self):
        self.dati["movimenti"].append(c.nuovo_movimento(c.PRODUZIONE, D(2026, 8, 2), litri={"36": 1510.0}))
        r = c.riepiloga(self.dati)
        self.assertAlmostEqual(r.prodotto["36"]["prodotto_anidri"], 543.6)

    def test_contrassegni_utilizzati_dagli_scarichi(self):
        """Ed: 20 bottiglie da 0,5 L al 21% scaricate = 20 contrassegni da 0,5 L utilizzati (per formato)."""
        self.dati["movimenti"].append(c.nuovo_movimento(c.SCARICO, D(2026, 8, 3), gradazione=21,
                                                        bottiglie={"0.5": 20}))
        r = c.riepiloga(self.dati)
        usati = {k: r.contrassegni[k]["utilizzati"] for k in r.contrassegni_chiavi if r.contrassegni[k]["utilizzati"]}
        self.assertEqual(list(usati.values()), [20])
        k = next(iter(usati))
        self.assertEqual(k, "0.5")
        self.assertEqual(r.bottiglie["0.5"]["scaricate"], 20)

    def test_bottiglie_scaricate_senza_gradazione(self):
        """Ed: le bottiglie scaricate sono quelle degli Scarichi, sommando le gradazioni."""
        self.dati["movimenti"] += [
            c.nuovo_movimento(c.SCARICO, D(2026, 8, 3), gradazione=21, bottiglie={"0.5": 20}),
            c.nuovo_movimento(c.SCARICO, D(2026, 8, 4), gradazione=36, bottiglie={"0.5": 10})]
        self.assertEqual(c.riepiloga(self.dati).bottiglie["0.5"]["scaricate"], 30)

    def test_scaricato_del_prodotto_dagli_scarichi(self):
        """Ed: lo Scaricato del Prodotto finito sono i litri degli Scarichi (390 × 0,03 L al 21% = 11,7 L)."""
        self.dati["movimenti"] += [
            c.nuovo_movimento(c.PRODUZIONE, D(2026, 8, 2), litri={"21": 100.0}),
            c.nuovo_movimento(c.SCARICO, D(2026, 8, 3), gradazione=21, bottiglie={"0.03": 390})]
        r = c.riepiloga(self.dati)
        self.assertAlmostEqual(r.scarico["21"]["totale_litri"], 11.7)
        self.assertAlmostEqual(r.prodotto["21"]["scaricato"], 11.7)
        self.assertAlmostEqual(r.prodotto["21"]["finale"], 88.3)

    def test_grado_diverso_e_excel(self):
        self.dati["movimenti"].append(c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 9, 1), litri=100.0, grado=95.0))
        r = c.riepiloga(self.dati)
        self.assertAlmostEqual(r.alcol["finale_anidri"], 72.0 + 95.0)
        self.assertIn("a 95°", c.descrivi(self.dati["movimenti"][-1]))
        from io import BytesIO
        from openpyxl import load_workbook
        foglio = load_workbook(BytesIO(c.esporta_excel(self.dati, r))).active
        testi = [cella.value for riga in foglio.iter_rows() for cella in riga]
        self.assertIn("Litri anidri", testi)
        self.assertIn("Alcoolital Srl", testi)


class TestWord(unittest.TestCase):
    """Ed (10/12/2026): i registri come sulla piattaforma anche in Word."""

    def test_registri_in_word(self):
        import io
        import esporta
        import pandas as pd
        from docx import Document
        df = pd.DataFrame({"Data": ["15/07/2026", "Totale"], "Litri idrati": ["500", "500"],
                           "Litri anidri": ["480", "480"]})
        doc = Document(io.BytesIO(esporta.word("Registri contrassegni", [("Alcol", df)], "Periodo: tutto")))
        self.assertEqual([c.text for c in doc.tables[0].rows[0].cells], ["Data", "Litri idrati", "Litri anidri"])
        self.assertEqual([c.text for c in doc.tables[0].rows[1].cells], ["15/07/2026", "500", "480"])
        self.assertIn("Registri contrassegni", doc.paragraphs[0].text)


class TestCopiaExcel(unittest.TestCase):
    """Ed (9/12/2026): copia Excel dei registri nella cartella, aggiornata man mano."""

    def test_scrive_solo_se_cambia(self):
        import vista_contrassegni as v
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as cartella:
            percorso = Path(cartella) / "Registri contrassegni.xlsx"
            v._SORGENTE["copia_excel"] = str(percorso)
            try:
                dati = c.dati_vuoti()
                dati["movimenti"] = [c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 1), litri=50)]
                v.aggiorna_copia_excel(dati)
                self.assertTrue(load_workbook(percorso).sheetnames)
                percorso.write_bytes(b"segno")                 # se i dati non cambiano non la riscrive
                v.aggiorna_copia_excel(dati)
                self.assertEqual(percorso.read_bytes(), b"segno")
                dati["movimenti"].append(c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 2), litri=5))
                v.aggiorna_copia_excel(dati)
                self.assertNotEqual(percorso.read_bytes(), b"segno")
                self.assertEqual([p.name for p in Path(cartella).iterdir()], [percorso.name])
            finally:
                v._SORGENTE.pop("copia_excel", None)


class TestWhatsApp(unittest.TestCase):
    """Ed (9/12/2026): messaggio sintetico, info principali in grassetto, emoji ed elenchi puntati."""

    def test_prenotazioni_a_blocchi(self):
        import pandas as pd
        import esporta
        df = pd.DataFrame([{"Ospite": "Mario Rossi", "Alloggio": "Panorama", "Arrivo": "24/12/2026",
                            "Partenza": "27/12/2026", "Notti": 3, "Ospiti": 4, "Stato": "Confermata",
                            "Telefono": ""}] * 40)
        testo = esporta.testo_whatsapp("Prenotazioni Alpes d'OC", [("Prenotazioni", df)], "Attive")
        self.assertTrue(testo.startswith("🏡 *Prenotazioni Alpes d'OC*\n_Attive_"))
        self.assertIn("*40 prenotazioni*: ✅ 40 confermata", testo)
        self.assertIn("✅ *Mario Rossi*", testo)
        self.assertIn("📅 *24/12 → 27/12* · 3 notti · 👥 4", testo)
        self.assertLessEqual(len(testo), 1800)
        self.assertTrue(testo.endswith("l'elenco completo è nel PDF_ 📄"))

    def test_registri_solo_rimanenze(self):
        import vista_contrassegni as v
        dati = c.dati_vuoti()
        dati["movimenti"] = [c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 1), litri=50)]
        testo = v.testo_whatsapp_registri(c.riepiloga(dati), "Periodo: tutto il registro")
        self.assertIn("🧪 *Alcol disponibile:* *50 L*", testo)
        self.assertIn("• 0,5 L: *0* ⚠️ esaurito", testo)
        self.assertIn("✅ *Registri in regola*", testo)


class ArchivioLento:
    """Finto Drive condiviso: leggere e scrivere richiede un po' di tempo, come quello vero."""

    def __init__(self, dati):
        self._dati = copy.deepcopy(dati)

    def carica(self):
        time.sleep(0.003)
        return copy.deepcopy(self._dati)

    def salva(self, dati):
        time.sleep(0.003)
        self._dati = copy.deepcopy(dati)


def acquisto(litri):
    return c.nuovo_movimento(c.ACQUISTO_ALCOL, D(2026, 12, 9), litri=litri)


class TestPiuPersoneInsieme(unittest.TestCase):
    """9/12/2026: il cruscotto online è usato da più persone; un salvataggio non deve cancellare quello di un altro."""

    def test_dieci_persone_registrano_insieme_e_non_si_perde_nessun_movimento(self):
        archivio = ArchivioLento(c.dati_vuoti())

        def persona(n):
            base = archivio.carica()             # apre la pagina
            time.sleep(0.01)                     # compila il modulo
            mio = copy.deepcopy(base)
            mio["movimenti"].append(acquisto(n + 1))
            c.salva_unendo(archivio, base, mio)

        fili = [threading.Thread(target=persona, args=(n,)) for n in range(10)]
        for f in fili:
            f.start()
        for f in fili:
            f.join()
        litri = sorted(m["litri"] for m in archivio.carica()["movimenti"])
        self.assertEqual(litri, list(range(1, 11)))

    def test_unione_tiene_le_modifiche_di_tutti(self):
        base = c.dati_vuoti()
        a, b, d = acquisto(10), acquisto(20), acquisto(30)
        base["movimenti"] = [a, b, d]
        # io: tolgo `a`, cambio `b`, aggiungo un movimento e cambio l'alcol iniziale
        mio = copy.deepcopy(base)
        mio["movimenti"] = [dict(b, litri=25), d, acquisto(40)]
        mio["iniziali"]["alcol"] = {"data": "2026-01-01", "litri": 100}
        # un'altra persona, nel frattempo: aggiunge un movimento, cambia `d`, le bottiglie iniziali e si iscrive
        ora = copy.deepcopy(base)
        ora["movimenti"] = [a, b, dict(d, litri=35), acquisto(50)]
        ora["iniziali"]["bottiglie"] = {"data": "2026-01-01", "quantita": {"0.5": 12}}
        ora["notifiche"] = [{"endpoint": "telefono"}]
        unito = c.unisci(base, mio, ora)
        self.assertEqual([m["litri"] for m in unito["movimenti"]], [25, 35, 50, 40])
        self.assertEqual(unito["iniziali"]["alcol"]["litri"], 100)
        self.assertEqual(unito["iniziali"]["bottiglie"]["quantita"], {"0.5": 12})
        self.assertEqual(unito["notifiche"], [{"endpoint": "telefono"}])

    def test_senza_altri_salvataggi_si_salva_quello_che_si_vede(self):
        archivio = ArchivioLento(c.dati_vuoti())
        base = archivio.carica()
        mio = copy.deepcopy(base)
        mio["movimenti"].append(acquisto(7))
        self.assertEqual(c.salva_unendo(archivio, base, mio), mio)

    def test_il_controllo_puo_fermare_il_salvataggio(self):
        archivio = ArchivioLento(c.dati_vuoti())
        base = archivio.carica()
        mio = copy.deepcopy(base)
        mio["movimenti"].append(acquisto(7))
        self.assertIsNone(c.salva_unendo(archivio, base, mio, controlla=lambda ora, nuovi: False))
        self.assertEqual(archivio.carica()["movimenti"], [])


if __name__ == "__main__":
    unittest.main()
