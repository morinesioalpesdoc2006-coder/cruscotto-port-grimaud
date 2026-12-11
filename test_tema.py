"""Il tema è definito una sola volta (tema.py): config di Streamlit, CSS e PDF devono usare solo quei valori."""
import re
import tomllib
import unittest
from pathlib import Path

import tema

CARTELLA = Path(__file__).parent


class TestTema(unittest.TestCase):
    def test_config_streamlit_usa_solo_colori_del_tema(self):
        config = tomllib.loads((CARTELLA / ".streamlit" / "config.toml").read_text(encoding="utf-8"))["theme"]
        validi = {v.upper() for v in tema.COLORI.values()}
        for chiave, valore in config.items():
            if isinstance(valore, str) and valore.startswith("#"):
                self.assertIn(valore.upper(), validi, f"{chiave} = {valore} non è un colore di tema.py")
        self.assertIn(tema.FONT_TITOLI, config["headingFont"])
        self.assertIn(tema.FONT_TESTO, config["font"])

    def test_nessun_colore_scritto_a_mano(self):
        for nome in ("stile.py", "esporta.py", "cruscotto.py", "vista_contrassegni.py"):
            testo = (CARTELLA / nome).read_text(encoding="utf-8")
            self.assertEqual(re.findall(r"#[0-9A-Fa-f]{6}\b", testo), [], f"colori scritti a mano in {nome}")

    def test_contrasto_sufficiente(self):
        for testo, sfondo in tema.COPPIE_LEGGIBILI:
            self.assertGreaterEqual(tema.contrasto(testo, sfondo), 4.5, f"{testo} su {sfondo}")


if __name__ == "__main__":
    unittest.main()
