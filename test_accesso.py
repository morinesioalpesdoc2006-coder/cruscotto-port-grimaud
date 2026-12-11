"""Test del "ricordami su questo telefono" (accesso.py). Avvio: python -m unittest test_accesso.py"""
import unittest

import accesso as a


class TestGettone(unittest.TestCase):
    def test_valido_con_la_stessa_password(self):
        g = a.crea_gettone("segreta", adesso=1000)
        self.assertTrue(a.gettone_valido(g, "segreta", adesso=2000))

    def test_cambiare_password_lo_annulla(self):
        g = a.crea_gettone("segreta", adesso=1000)
        self.assertFalse(a.gettone_valido(g, "nuova", adesso=2000))

    def test_scade(self):
        g = a.crea_gettone("segreta", adesso=1000)
        self.assertFalse(a.gettone_valido(g, "segreta", adesso=1000 + a.DURATA_GIORNI * 86400 + 1))

    def test_ritoccato_o_sbagliato(self):
        g = a.crea_gettone("segreta", adesso=1000)
        corpo, firma = g.split(".")
        falso = a._b64(b'{"s":99999999999,"n":"x"}')
        for prova in (f"{falso}.{firma}", f"{corpo}.{firma[:-2]}xx", "", "abc", "a.b.c", g + "x" * 400):
            self.assertFalse(a.gettone_valido(prova, "segreta", adesso=2000), prova[:30])
        self.assertFalse(a.gettone_valido(g, "", adesso=2000))

    def test_non_contiene_la_password(self):
        g = a.crea_gettone("passwordmoltolunga", adesso=1000)
        self.assertNotIn("passwordmoltolunga", a._da_b64(g.split(".")[0]).decode())

    def test_script_solo_verso_l_app(self):
        s = a.script_consegna("abc.def")
        self.assertIn('"https://morinesioalpesdoc2006-coder.github.io"', s)
        self.assertIn("alpesdoc-ricordami", s)


if __name__ == "__main__":
    unittest.main()
