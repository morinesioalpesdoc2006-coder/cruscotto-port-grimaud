"""Test dei collegamenti a Google (rete_google.py): più persone insieme e linee cadute."""
import threading
import time
import unittest

import rete_google


class Collegamento:
    """Finto collegamento a Google: si accorge se due richieste lo usano nello stesso momento."""
    creati = 0

    def __init__(self, errori=(), durata=0.0):
        Collegamento.creati += 1
        self.numero = Collegamento.creati
        self.errori = list(errori)
        self.durata = durata
        self.in_uso = False
        self.sovrapposizioni = 0

    def execute(self, num_retries=0):
        if self.in_uso:
            self.sovrapposizioni += 1
        self.in_uso = True
        try:
            time.sleep(self.durata)
            if self.errori:
                raise self.errori.pop(0)
            return {"collegamento": self.numero}
        finally:
            self.in_uso = False


def esegui(collegamenti):
    return rete_google.esegui(collegamenti, lambda collegamento: collegamento, attendi=lambda s: None)


class TestLineaCaduta(unittest.TestCase):
    def test_linea_chiusa_da_windows_si_butta_e_si_riprova_con_una_nuova(self):
        errore = ConnectionAbortedError(10053, "Connessione interrotta dal software del computer host")
        fabbrica = iter([Collegamento([errore]), Collegamento()])
        collegamenti = rete_google.Collegamenti(lambda: next(fabbrica))
        primo = collegamenti.prendi()
        collegamenti.rendi(primo)
        self.assertEqual(esegui(collegamenti), {"collegamento": primo.numero + 1})
        self.assertEqual(collegamenti.aperti, 1)               # quello caduto non c'è più

    def test_dopo_tre_cadute_lerrore_arriva_e_non_restano_collegamenti_rotti(self):
        collegamenti = rete_google.Collegamenti(lambda: Collegamento([ConnectionResetError()]))
        with self.assertRaises(ConnectionResetError):
            esegui(collegamenti)
        self.assertEqual(collegamenti.aperti, 0)

    def test_gli_altri_errori_arrivano_subito_e_il_collegamento_resta(self):
        collegamenti = rete_google.Collegamenti(lambda: Collegamento([ValueError("404 non trovato")]))
        with self.assertRaises(ValueError):
            esegui(collegamenti)
        self.assertEqual(collegamenti.aperti, 1)
        self.assertEqual(esegui(collegamenti)["collegamento"], Collegamento.creati)   # lo stesso, riusato

    def test_attesa_scaduta_non_si_ripete_ma_il_collegamento_si_butta(self):
        collegamenti = rete_google.Collegamenti(lambda: Collegamento([TimeoutError("timed out")]))
        with self.assertRaises(TimeoutError):
            esegui(collegamenti)
        self.assertEqual(collegamenti.aperti, 0)

    def test_oserror_di_windows_con_codice(self):
        errore = OSError()
        errore.winerror = 10054
        self.assertTrue(rete_google.e_linea_caduta(errore))
        self.assertFalse(rete_google.e_linea_caduta(FileNotFoundError("x")))


class TestPiuPersoneInsieme(unittest.TestCase):
    def test_dieci_persone_insieme_mai_due_richieste_sullo_stesso_collegamento(self):
        usati = []
        lucchetto = threading.Lock()

        def crea():
            c = Collegamento(durata=0.01)
            with lucchetto:
                usati.append(c)
            return c

        collegamenti = rete_google.Collegamenti(crea)
        errori = []

        def persona():
            try:
                for _ in range(15):
                    esegui(collegamenti)
            except Exception as e:  # noqa: BLE001
                errori.append(e)

        fili = [threading.Thread(target=persona) for _ in range(10)]
        for f in fili:
            f.start()
        for f in fili:
            f.join()
        self.assertEqual(errori, [])
        self.assertEqual(sum(c.sovrapposizioni for c in usati), 0)
        self.assertLessEqual(len(usati), rete_google.COLLEGAMENTI_MASSIMI)
        self.assertGreater(len(usati), 1)                      # e lavorano davvero in parallelo


if __name__ == "__main__":
    unittest.main()
