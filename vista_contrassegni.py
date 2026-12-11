"""Sezione "Contrassegni" del cruscotto: registri alcol, bottiglie, contrassegni, semilavorato, prodotto finito."""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import html
import json
import os
import re
import threading
from pathlib import Path

import pandas as pd
import streamlit as st

import contrassegni as c
import esporta
import moduli
import stile

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]


_SORGENTE: dict = {}   # id del file su Drive e credenziali, impostati da mostra()


@st.cache_resource
def _apri(id_drive: str | None, credenziali: str | None, versione: int = 0):
    return c.ArchivioDrive(id_drive, credenziali) if id_drive else c.Archivio()


def archivio():
    # `versione` cambia quando contrassegni.py viene ricaricato: senza, resterebbe in memoria l'archivio
    # creato col codice vecchio (e le sue correzioni ai dati, es. 23% → 21%, non si vedrebbero)
    return _apri(_SORGENTE.get("id_drive"), _SORGENTE.get("credenziali"), versione=id(c.completa))


def salva(dati: dict, messaggio: str, in_cima: bool = True) -> None:
    """Salva solo se l'alcol usato non supera mai quello disponibile; altrimenti mostra l'errore e non salva.
    Più persone insieme (9/12/2026): `c.salva_unendo` rilegge i dati appena prima di scrivere e tiene anche ciò che
    altri hanno salvato nel frattempo (prima veniva sovrascritto)."""
    nuovi_errori: list[str] = []

    def controlla(ora: dict, nuovi: dict) -> bool:
        nuovi_errori.extend(e for e in c.errori_alcol(nuovi) if e not in set(c.errori_alcol(ora)))
        return not nuovi_errori

    salvati = c.salva_unendo(archivio(), st.session_state.get("contr_base"), dati, controlla)
    if salvati is None:
        st.error("**Non salvato.** L'alcol usato non può superare quello disponibile.\n\n"
                 + "\n".join(f"- {e}" for e in nuovi_errori))
        return
    aggiorna_copia_excel(salvati)
    if ritorno := st.session_state.get("contr_ritorno"):    # dopo una registrazione si torna da dove si era
        st.session_state["contr_vista_dopo"] = ritorno       # partiti (Situazione o Registri)
    lascia_vista()
    if in_cima:
        st.session_state["contr_in_cima"] = True             # il messaggio di conferma è in cima: si vede
        st.session_state["contr_avviso"] = messaggio
    else:                     # si resta dove si era (es. la riga Serie): conferma in un avviso a comparsa
        st.session_state["contr_toast"] = messaggio
    st.session_state["contr_versione"] = st.session_state.get("contr_versione", 0) + 1   # svuota i campi
    st.rerun()


_COPIA_SCRITTA: dict[str, str] = {}     # percorso → impronta dei dati già scritti nella copia


_COPIA_IN_SCRITTURA = threading.Lock()   # una scrittura della copia alla volta (più persone insieme)


def percorso_copia() -> Path | None:
    valore = _SORGENTE.get("copia_excel")
    if not valore:
        return None
    percorso = Path(valore)
    return percorso if percorso.is_absolute() else Path(__file__).parent / percorso


def aggiorna_copia_excel(dati: dict) -> None:
    """Richiesta di Ed (9/12/2026): una copia Excel dei registri nella cartella, aggiornata man mano che si
    compilano. Si riscrive solo se i dati sono cambiati. Se il file è aperto in Excel non si può: lo si dice."""
    percorso = percorso_copia()
    if percorso is None:
        return
    impronta = hashlib.sha256(json.dumps(dati, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    with _COPIA_IN_SCRITTURA:
        if _COPIA_SCRITTA.get(str(percorso)) == impronta and percorso.exists():
            return
        try:
            percorso.parent.mkdir(parents=True, exist_ok=True)
            provvisorio = percorso.with_name(f"~{percorso.stem}.tmp")
            provvisorio.write_bytes(c.esporta_excel(dati, c.riepiloga(dati)))
            os.replace(provvisorio, percorso)
        except OSError:
            st.toast(f"Non riesco ad aggiornare la copia «{percorso.name}»: se è aperta in Excel, chiudila. "
                     "Ci riprovo alla prossima apertura.", icon=":material/warning:")
            return
        _COPIA_SCRITTA[str(percorso)] = impronta


def chiave(nome: str) -> str:
    """Chiave dei campi: cambia dopo ogni salvataggio, così i moduli ripartono vuoti."""
    return f"{nome}-{st.session_state.get('contr_versione', 0)}"


def leggi_numeri(testo: str) -> list[float]:
    return [float(x.strip().replace(",", ".")) for x in testo.replace(";", " ").split() if x.strip()]


def tabella(righe: dict[str, list], colonne: list[str], decimali: int = 2, prima: str = "Voce",
            fisse: bool = False, segna: bool = False) -> pd.DataFrame:
    """Mostra la tabella e la restituisce (con la prima colonna `prima`) per le esportazioni. `fisse`: colonne di
    larghezza fissa, così due tabelle una sotto l'altra con le stesse colonne restano allineate."""
    def testo(x):
        if x is None or (isinstance(x, float) and pd.isna(x)):
            return "—"
        return c.numero(x, decimali) if isinstance(x, (int, float)) else x

    df = pd.DataFrame.from_dict({k: [testo(x) for x in v] for k, v in righe.items()}, orient="index",
                                columns=colonne)
    tabella_html(df, testa_indice="" if prima == "Voce" else prima, fisse=fisse, segna=segna)
    return df.reset_index(names=prima)


RIGHE_FORTI = ("Totale", "Rimanenza finale")
# Ed (10/12/2026): nel registro Contrassegni la serie degli acquisti, fuori dai totali. È un dato scritto a mano
# (colore «Da scrivere a mano»), ma in «Acquisto contrassegni»: nella tabella non si cambia, si corregge con Modifica.
RIGA_SERIE = "Serie"
RIGA_RETTIFICHE = "Rettifiche (±)"
# Intestazioni più corte solo sullo schermo (Excel e PDF tengono quelle complete)
BREVI = {"Alcol scaricato L": "Alcol usato L", "Totale scarico": "Totale", "Gradazione": "Grado"}
NUMERO = re.compile(r"-?[\d.]+(,\d+)?%?|—|")
# Ed (10/12/2026): nei registri si distingue a colpo d'occhio ciò che si scrive a mano (bianco, matita) da ciò che
# il cruscotto calcola da solo (grigio, lucchetto). Righe e colonne calcolate:
AUTO_RIGHE = {"Totale", "Totale acquisti", "Scaricato in lavorazione", "Scaricate", "Utilizzati", "Scaricato",
              "Rimanenza finale", "di cui litri anidri"}
AUTO_COLONNE = {"Litri anidri", "Esito", "Alcol usato L anidri", "Alcol L", "Totale",
                "Litri scaricati (bottiglie × capacità)"}
LEGENDA_CELLE = ('<div class="legenda-celle">'
                 '<span class="lc-mano">Da scrivere a mano</span>'
                 '<span class="lc-auto">Si compila da solo</span>'
                 '</div>')


def tabella_html(df: pd.DataFrame, indice: bool = True, testa_indice: str = "", fisse: bool = False,
                 segna: bool = False) -> None:
    """Tabella che sta nello schermo del telefono: il testo va a capo, i numeri sono allineati a destra,
    totali e rimanenze finali in grassetto, valori sotto zero in rosso. Niente scorrimento laterale."""
    colonne = [col for col in df.columns if any(str(x).strip() for x in df[col])]   # niente colonne vuote
    numeriche = {col: all(NUMERO.fullmatch(str(x)) for nome, x in df[col].items() if str(nome) != RIGA_SERIE)
                 for col in colonne}

    def attributo(classi: list[str]) -> str:
        return ' class="' + " ".join(classi) + '"' if classi else ""

    def automatica(col, riga) -> bool:
        return segna and (str(col) in AUTO_COLONNE or str(riga) in AUTO_RIGHE)

    def r1(testo: str) -> str:
        """Ed (10/12/2026): tutto al massimo su una riga; se non ci sta, i puntini (testo intero al passaggio)."""
        testo = html.escape(testo)
        return f'<span class="r1" title="{testo}">{testo}</span>'

    # Ed (10/12/2026): niente lucchetti e matite accanto al testo, bastano il colore e la legenda
    lucchetto = matita = ""

    def cella(x, col, riga) -> str:
        testo = str(x)
        if str(riga) == RIGA_SERIE:      # la serie (lettere): a destra come i numeri della colonna
            return f'<td class="num">{r1(testo or "—")}</td>'
        classi = ["num"] if numeriche[col] else []
        if automatica(col, riga):
            classi.append("auto")
        # In rosso solo le giacenze sotto zero: una rettifica in meno (−3 bottiglie rotte) non è un errore.
        if (testo.startswith("-") and str(riga) != RIGA_RETTIFICHE) or testo == "Sotto zero":
            classi.append("neg")
        return f"<td{attributo(classi)}>{r1(testo)}</td>"

    def testa_colonna(col) -> str:
        classi = (["num"] if numeriche[col] else []) + (["auto"] if segna and str(col) in AUTO_COLONNE else [])
        segno = lucchetto if "auto" in classi else ""
        return f"<th{attributo(classi)}>{r1(BREVI.get(str(col), str(col)))}{segno}</th>"

    testa = (f"<th>{r1(BREVI.get(testa_indice, testa_indice))}</th>" if indice else "") + "".join(
        testa_colonna(col) for col in colonne)
    corpo = []
    for nome, riga in df.iterrows():
        forte = ' class="forte"' if indice and str(nome) in RIGHE_FORTI else ""
        if indice and (str(nome).startswith("di cui") or str(nome) == RIGA_SERIE):   # non entra nei totali
            forte = ' class="dicui"'
        inizio = ""
        if indice:
            if segna:      # riga tutta calcolata → grigia col lucchetto; altrimenti si scrive a mano → matita
                tutta = all(automatica(col, nome) for col in colonne)
                segno, classe = (lucchetto, ' class="auto"') if tutta else (matita, ' class="mano"')
            else:
                segno, classe = "", ""
            inizio = f'<th scope="row"{classe}>{r1(str(nome))}{segno}</th>'
        corpo.append(f"<tr{forte}>{inizio}{''.join(cella(riga[col], col, nome) for col in colonne)}</tr>")
    densa = " densa" if len(colonne) + indice >= 5 else ""      # tante colonne: più compatta sul telefono
    densa += " fisse" if fisse else ""
    codice = (f'<div class="tabella-box"><table class="tabella{densa}" lang="it"><thead><tr>{testa}</tr></thead>'
              f'<tbody>{"".join(corpo)}</tbody></table></div>')
    st.html(codice)


# --------------------------------------------------------------------------- #
# Periodo e controlli
# --------------------------------------------------------------------------- #
def scegli_periodo(dati: dict) -> tuple[dt.date | None, dt.date | None]:
    modo = st.segmented_control("Periodo", ["Tutto il registro", "Un mese", "Un anno", "Date a scelta"],
                                default="Tutto il registro", key="contr_periodo") or "Tutto il registro"
    oggi = dt.date.today()
    anni = sorted({int(m["data"][:4]) for m in dati["movimenti"]} | {oggi.year}, reverse=True)
    if modo == "Un mese":
        c1, c2 = st.columns(2)
        anno = c1.selectbox("Anno", anni)
        mese = c2.selectbox("Mese", range(1, 13), index=oggi.month - 1, format_func=lambda m: MESI[m - 1])
        fine = (dt.date(anno + (mese == 12), mese % 12 + 1, 1) - dt.timedelta(days=1))
        return dt.date(anno, mese, 1), fine
    if modo == "Un anno":
        anno = st.selectbox("Anno", anni)
        return dt.date(anno, 1, 1), dt.date(anno, 12, 31)
    if modo == "Date a scelta":
        c1, c2 = st.columns(2)
        return (c1.date_input("Dal", dt.date(oggi.year, 1, 1), format="DD/MM/YYYY"),
                c2.date_input("Al", oggi, format="DD/MM/YYYY"))
    return None, None


def mostra_controlli(r: c.Riepilogo) -> None:
    errori = [k for k in r.controlli if k.livello == "errore"]
    avvisi = [k for k in r.controlli if k.livello == "avviso"]
    if errori:
        st.error("**I registri non quadrano.**\n\n" + "\n".join(f"- {k.messaggio}" for k in errori))
    else:
        st.html(f'<div class="cs-ok">{stile.icona("check_circle")}I registri quadrano: nessuna giacenza sotto zero.'
                '</div>')
    if avvisi:
        st.warning("\n".join(f"- {k.messaggio}" for k in avvisi))


# --------------------------------------------------------------------------- #
# Schede
# --------------------------------------------------------------------------- #
# Ed (10/12/2026): la differenza tra Modifica e Rettifica in un quadretto a parte, uguale nelle note di ogni registro
QUADRETTO_MODIFICA_RETTIFICA = (
    '<div class="cs-quadretto"><div class="cs-quadretto-tit">Modifica o Rettifica?</div><ul class="cs-elenco">'
    "<li><b>Modifica</b> = per correggere o eliminare un dato inserito in precedenza (data, quantità, note…), per "
    "esempio un errore di battitura.</li>"
    "<li><b>Rettifica</b> = per le variazioni della giacenza non legate al consumo: rotture, cali, smarrimenti, "
    "contrassegni deteriorati, conteggio di inventario. Non c'è nel Semilavorato e negli Scarichi, che non hanno "
    "giacenza.</li></ul></div>")


def inserisci_a_mano(registro: str, tipo: str, giacenza: bool = True, note: tuple[str, ...] = (),
                     dati: dict | None = None) -> None:
    """In fondo a un registro, le note e i pulsanti per scrivere a mano i suoi dati (quelli che nell'Excel non sono
    formule): la rimanenza iniziale, il movimento del registro, la modifica di quanto inserito e, se il registro
    ha una giacenza, la rettifica (rotture, cali, contrassegni deteriorati o smarriti, conteggio di inventario)."""
    st.html(LEGENDA_CELLE)
    st.markdown("**Note**" + "".join(f"\n- {r}" for r in note))
    st.html(QUADRETTO_MODIFICA_RETTIFICA)
    with st.container(horizontal=True, key=f"inserisci-{registro}"):     # sul telefono uno sotto l'altro
        if giacenza:   # Ed (10/12/2026): primo pulsante, sempre presente (anche dopo i movimenti); col lucchetto
            # se le rimanenze iniziali di questo registro sono bloccate
            st.button("Rimanenze iniziali", key=f"ini-{registro}",
                      icon=":material/lock:" if dati is not None and bloccata(dati, registro) else ":material/edit:",
                      on_click=apri_rimanenza, args=(registro,), width="stretch")
        st.button(c.NOMI_TIPI[tipo], key=f"ins-{registro}", icon=":material/add:", on_click=apri_registra,
                  args=(tipo, "Registri"), width="stretch")
        st.button("Modifica", key=f"mod-{registro}", icon=":material/edit_note:", on_click=apri_modifica,
                  args=(registro,), width="stretch")
        if giacenza:
            st.button("Rettifica", key=f"ret-{registro}", icon=":material/exposure:", on_click=apri_registra,
                      args=(c.RETTIFICA, "Registri", registro), width="stretch")


def rettifiche(registro: dict[str, dict]) -> list[tuple[str, str]]:
    """La riga "Rettifiche (±)" di un registro, solo se nel periodo c'è almeno una rettifica."""
    return [("Rettifiche (±)", "rettifiche")] if any(v["rettifiche"] for v in registro.values()) else []


def tabella_registro(*args, **kw) -> pd.DataFrame:
    """Tabella di un registro: celle da scrivere a mano e celle calcolate distinte (vedi AUTO_RIGHE)."""
    return tabella(*args, segna=True, **kw)


def vista_registri(dati: dict, r: c.Riepilogo) -> None:
    """Ogni registro è una scheda che si apre (come "Gruppo d'acquisto" con la freccia): nel titolo il dato
    che serve di più, dentro la tabella completa e i pulsanti per inserire a mano i dati."""
    F = [c.etichetta_formato(f) for f in r.formati]
    G = [c.etichetta_gradazione(g) for g in r.gradazioni]
    n = lambda x, d=2: c.numero(x, d)  # noqa: E731
    tabelle: list[tuple[str, pd.DataFrame]] = []

    a = r.alcol
    with st.expander(f"**Alcol** · rimanenza {n(a['finale'])} L idrati ({n(a['finale_anidri'])} L anidri)",
                     icon=":material/science:"):
        # Ed (10/12/2026): come il registro ufficiale "Materie prime – carico", con litri idrati, grado e anidri
        st.markdown("**Materie prime – carico**")
        righe = {}
        for valori in c.carico_alcol(r):
            nome, k = valori[0], 2
            while nome in righe:            # due acquisti nello stesso giorno: le righe devono restare distinte
                nome, k = f"{valori[0]} ({k})", k + 1
            righe[nome] = ["" if v is None else v for v in valori[1:]]
        tabelle.append(("Alcol – materie prime (carico)",
                        tabella_registro(righe, c.COLONNE_CARICO_ALCOL[1:], prima=c.COLONNE_CARICO_ALCOL[0])))
        st.markdown("**Riepilogo**")
        righe = {"Rimanenza iniziale": [a["iniziale"], a["iniziale_anidri"], ""],
                 "Totale acquisti": [a["totale_acquisti"], a["totale_acquisti_anidri"], ""],
                 "Totale": [a["totale"], a["totale_anidri"], ""],
                 "Scaricato in lavorazione": [a["utilizzato"], a["utilizzato_anidri"], ""]}
        if a["rettifiche"]:
            righe["Rettifiche (±)"] = [a["rettifiche"], a["rettifiche_anidri"], ""]
        righe["Rimanenza finale"] = [a["finale"], a["finale_anidri"], "OK" if a["finale"] >= 0 else "Sotto zero"]
        tabelle.append(("Alcol – riepilogo (litri)", tabella_registro(righe, ["Litri idrati", "Litri anidri", "Esito"])))
        inserisci_a_mano("alcol", dati=dati, tipo=c.ACQUISTO_ALCOL, note=(
            "**Litri idrati** = litri di alcol come acquistato; **Grado** = % di alcol (di solito 96).",
            "**Litri anidri** = litri idrati × grado / 100, calcolati da soli.",))

    bottiglie = sum(r.bottiglie[f]["finale"] for f in r.formati)
    with st.expander(f"**Bottiglie** · rimanenza {n(bottiglie, 0)} pezzi", icon=":material/wine_bar:"):
        voci = [("Rimanenza iniziale", "iniziale"), ("Acquisti", "acquisti"), ("Ristoro/riutilizzo", "riutilizzo"),
                ("Totale", "totale"), ("Scaricate", "scaricate"), *rettifiche(r.bottiglie),
                ("Rimanenza finale", "finale")]
        tabelle.append(("Bottiglie (pezzi)",
                        tabella_registro({v: [r.bottiglie[f][k] for f in r.formati] for v, k in voci}, F, 0)))
        inserisci_a_mano("bottiglie", dati=dati, tipo=c.CARICO_BOTTIGLIE, note=(
            "**Scaricate** si compila da solo: sono le bottiglie del registro **Scarichi** (tabella In bottiglie), "
            "stessa capacità, **senza distinguere la gradazione** (si sommano 21% e 36%). Es. 20 bottiglie da 0,5 L "
            "al 21% + 10 al 36% = 30 bottiglie da 0,5 L scaricate.",
            "Qui si registrano a mano solo i **Carichi** (acquisto o ristoro/riutilizzo) e le eventuali rettifiche.",))

    contrassegni = sum(r.contrassegni[k]["finale"] for k in r.contrassegni_chiavi)
    with st.expander(f"**Contrassegni** · rimanenza {n(contrassegni, 0)} pezzi", icon=":material/sell:"):
        voci = [("Rimanenza iniziale", "iniziale"), ("Acquisti", "acquisti"), ("Totale", "totale"),
                ("Utilizzati", "utilizzati"), *rettifiche(r.contrassegni), ("Rimanenza finale", "finale")]
        # Ed (11/12/2026): una tabella sola, per formato. I contrassegni non si distinguono per gradazione (nemmeno
        # nel registro n. 5 delle Dogane).
        righe_c = {}
        for v, k in voci:
            righe_c[v] = [r.contrassegni[c.kc(f)][k] for f in r.formati]
            if k == "acquisti":     # Ed (10/12/2026): la serie degli acquisti, che non entra nei totali
                righe_c[RIGA_SERIE] = [c.serie_contrassegno(dati, c.kc(f)) for f in r.formati]
        tabelle.append(("Contrassegni (pezzi)", tabella_registro(righe_c, F, 0)))
        inserisci_a_mano("contrassegni", dati=dati, tipo=c.CARICO_CONTRASSEGNI, note=(
            "**Serie** si scrive a mano in **Acquisto contrassegni** (o nella rimanenza iniziale) e qui compare "
            "da sola. Se è sbagliata si corregge con **Modifica**. **Non entra nei totali**: serve per i registri "
            "ufficiali.",
            "**Utilizzati** si compila da solo: è lo scarico di bottiglie del registro **Scarichi** (tabella In "
            "bottiglie), stessa capacità, qualunque gradazione. Es. 20 bottiglie da 0,5 L al 21% + 10 al 36% "
            "scaricate = 30 contrassegni da 0,5 L utilizzati.",
            "I contrassegni si contano **per capacità**, senza distinguere la gradazione, come nel registro n. 5 "
            "delle Dogane.",
            "Qui si registrano a mano solo gli **Acquisti** (e le eventuali rettifiche).",))

    quante = len(r.lavorazioni)
    with st.expander(f"**Semilavorato** · {quante} lavorazion{'e' if quante == 1 else 'i'}",
                     icon=":material/science:"):
        st.caption("Processo produttivo, senza rimanenza.")
        if r.lavorazioni:
            righe = {}
            for l in r.lavorazioni:
                base = c.data_it(l["data"])
                nome, k = base, 2
                while nome in righe:        # più lavorazioni nello stesso giorno: righe distinte
                    nome, k = f"{base} ({k})", k + 1
                righe[nome] = [l["alcol_litri"], l["alcol_grado"], l["alcol_anidri"], l["alcolato_litri"], l["anidro"],
                               l["percentuale"], l["note"]]
            s = r.semilavorato
            righe["Totale"] = [s["alcol_litri"], "", s["alcol_anidri"], s["alcolato_litri"], s["anidro_alcolato"],
                               s["percentuale_media"], ""]
            tabelle.append(("Prodotto semilavorato", tabella_registro(
                righe, ["Alcol usato L idrati", "Grado", "Alcol usato L anidri", "Alcolato L", "Alcol L", "% alcol",
                        "Note"], prima="Lavorazione")))
            st.caption(f"Alcol L nell'alcolato: {n(s['anidro_alcolato'])} L · nel prodotto finito del periodo: "
                       f"{n(s['anidro_prodotto'])} L (litri × gradazione). % media ponderata sui litri.")
        else:
            st.caption("Nessuna lavorazione nel periodo.")
        # Note richieste da Ed (10/12/2026): da dove viene ogni colonna
        inserisci_a_mano("semilavorato", c.LAVORAZIONE, giacenza=False, note=(
            "**Alcol usato L idrati** = scarico di alcol del registro Alcol, con il suo **Grado**; "
            "**Alcol usato L anidri** = idrati × grado / 100.",
            "**Alcolato L** inserito a mano.",
            "**Alcol L** calcolato di conseguenza (Alcolato × % alcol), dal momento che la **% alcol** è il "
            "rapporto tra Alcol L e Alcolato."))

    finito = sum(r.prodotto[g]["finale"] for g in r.gradazioni)
    with st.expander(f"**Prodotto finito** · rimanenza {n(finito)} L", icon=":material/water_drop:"):
        voci = [("Rimanenza iniziale", "iniziale"), ("Prodotto", "prodotto"), ("di cui litri anidri", "prodotto_anidri"),
                ("Totale", "totale"), ("Scaricato", "scaricato"), *rettifiche(r.prodotto),
                ("Rimanenza finale", "finale")]
        tabelle.append(("Prodotto finito (litri)",
                        tabella_registro({v: [r.prodotto[g][k] for g in r.gradazioni] for v, k in voci}, G)))
        # Ed (10/12/2026)
        inserisci_a_mano("prodotto", dati=dati, tipo=c.PRODUZIONE, note=(
            "**di cui litri anidri** = Prodotto × gradazione / 100: l'alcol contenuto nel prodotto finito di "
            "nuova produzione. È una parte del Prodotto, non si somma nel Totale.",
            "L'**Alcol L** del Semilavorato deve essere sempre uguale o maggiore dei **Litri anidri** del Prodotto "
            "finito.",
            "**Scaricato** si compila da solo: sono i litri scaricati del registro **Scarichi** (bottiglie × "
            "capacità), per gradazione.",
            "**Rimanenza finale** = Totale − Scaricato (± eventuali rettifiche): il prodotto finito che resta, al "
            "netto degli scarichi.",))

    scaricate = sum(r.scarico[g]["bottiglie"][f] for g in r.gradazioni for f in r.formati)
    with st.expander(f"**Scarichi** · {n(scaricate, 0)} bottiglie", icon=":material/local_shipping:"):
        # Ed (10/12/2026): prima i litri di prodotto finito scaricati (senza suddivisione per bottiglia), poi in
        # quali bottiglie sono stati messi
        st.markdown("**In litri**")
        tabelle.append(("Scarico prodotto finito in litri", tabella_registro(
            {c.etichetta_gradazione(g): [r.scarico[g]["totale_litri"]] for g in r.gradazioni},
            ["Litri scaricati (bottiglie × capacità)"], prima="Gradazione")))
        st.markdown("**In bottiglie**")
        tabelle.append(("Scarico prodotto in bottiglie", tabella_registro(
            {c.etichetta_gradazione(g): [r.scarico[g]["bottiglie"][f] for f in r.formati]
             + [sum(r.scarico[g]["bottiglie"].values())] for g in r.gradazioni},
            F + ["Totale"], 0, prima="Gradazione")))
        inserisci_a_mano("scarichi", c.SCARICO, giacenza=False, note=(
            "Si compila **solo la tabella In bottiglie** (pulsante «Scarico prodotto in bottiglie»): quante "
            "bottiglie di ogni formato, per gradazione.",
            "**In litri** si calcola da solo: capacità della bottiglia × numero di bottiglie. Es. 390 bottiglie da "
            "0,03 L al 21% = 11,7 litri scaricati al 21%.",
            "I litri scaricati sono la parte dei litri del Prodotto finito che viene scaricata e imbottigliata.",))

    st.write("")
    periodo = f"Periodo: dal {r.da:%d/%m/%Y} al {r.a:%d/%m/%Y}" if r.da and r.a else "Periodo: tutto il registro"
    # Ed (10/12/2026): due tipi di registri da scaricare, da distinguere bene, chiamati entrambi "registri"
    st.markdown("#### Scarica i registri")
    esporta.barra("Registri contrassegni", tabelle, sottotitolo=periodo, chiave="registri",
                  excel_pronto=c.esporta_excel(dati, r), whatsapp_pronto=testo_whatsapp_registri(r, periodo),
                  intestazione="**1 · Registri del cruscotto** — le tabelle che vedi qui sopra, per consultarle, "
                               "stamparle o inviarle")
    moduli_ufficiali(dati)


def moduli_ufficiali(dati: dict) -> None:
    """Ed (10/12/2026): i suoi 5 moduli Word dell'Agenzia delle Dogane compilati con i dati dei registri, per anno
    (esercizio). Il registro Bottiglie non serve."""
    with st.container(key="barra-moduli"):
        st.markdown("**2 · Registri ufficiali** — i tuoi moduli dell'Agenzia delle Dogane compilati con questi "
                    "dati (Word, uno per registro), da stampare, firmare e far vidimare")
        anni = sorted({int(m["data"][:4]) for m in dati["movimenti"]} | {dt.date.today().year}, reverse=True)
        anno = st.selectbox("Esercizio (anno)", anni, key="moduli_anno")
        avvisi = []
        # Ed (10/12/2026): se mancano dati lo si dice PRIMA di scaricare: il registro incompleto si apre in una
        # finestra con l'elenco di cosa manca, e da lì si può scaricare lo stesso.
        mancanti = {k: moduli.dati_mancanti(k, dati, anno) for k in moduli.MODELLI}
        incompleti = [k for k, m in mancanti.items() if m]
        if incompleti:
            st.html(stile.info(f"<b>Mancano dei dati</b> in {len(incompleti)} registr"
                               f"{'o' if len(incompleti) == 1 else 'i'} (con il segnale di attenzione): toccalo "
                               "per vedere cosa manca e dove completarlo prima di scaricarlo.", "warning"))
        with st.container(horizontal=True, key="moduli-pulsanti"):
            for chiave in moduli.MODELLI:
                try:
                    documento, avvisi_modulo = moduli.compila(chiave, dati, anno)
                except Exception as e:          # un modulo che non si compila non blocca gli altri
                    st.error(f"{moduli.NOMI[chiave]}: non sono riuscito a compilarlo ({e}).")
                    continue
                avvisi += [f"{moduli.NOMI[chiave]}: {a}" for a in avvisi_modulo if "ditta" not in a]
                if mancanti[chiave]:
                    if st.button(moduli.NOMI[chiave], key=f"modulo-{chiave}", icon=":material/warning:",
                                 width="stretch", help="Mancano dei dati: tocca per vedere quali"):
                        dialogo_mancanti(chiave, anno, mancanti[chiave], documento)
                    continue
                st.download_button(moduli.NOMI[chiave], documento, file_name=moduli.nome_file(chiave, anno),
                                   mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                   key=f"modulo-{chiave}", on_click="ignore", icon=":material/description:",
                                   width="stretch")
        for a in avvisi:
            st.caption(a)
        st.caption("Uguali ai modelli che hai caricato, compilati con i movimenti dell'anno scelto: rimanenze al "
                   "1° gennaio, acquisti, lavorazioni, produzioni e scarichi (con serie e numeri dei contrassegni), "
                   "Riporti e Progressivi di ogni foglio. Le date di vidimazione e le firme restano da completare "
                   "a mano.")


@st.dialog("Mancano dei dati", width="medium")
def dialogo_mancanti(chiave: str, anno: int, mancanti: list[str], documento: bytes) -> None:
    st.markdown(f"**{moduli.NOMI[chiave]}** ({anno}): prima di stamparlo completa questi dati, poi riscaricalo.")
    st.markdown("\n".join(f"- {x}" for x in mancanti))
    st.caption("Se ti serve subito puoi scaricarlo lo stesso: i campi mancanti restano vuoti da scrivere a mano.")
    with st.container(horizontal=True, wrap=False, key="scelta-mancanti"):
        st.download_button("Scarica lo stesso", documento, file_name=moduli.nome_file(chiave, anno),
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           key=f"modulo-comunque-{chiave}", on_click="ignore", icon=":material/download:",
                           width="stretch")
        if st.button("Chiudi e completo i dati", key="chiudi-mancanti", width="stretch"):
            st.rerun()


def testo_whatsapp_registri(r: c.Riepilogo, periodo: str) -> str:
    """Messaggio WhatsApp dei registri: solo le rimanenze, in grassetto, e se i registri quadrano."""
    def q(valore: float, decimali: int = 0, unita: str = "") -> str:
        testo = f"*{c.numero(valore, decimali)}{unita}*"
        return testo + (" ⚠️ esaurito" if valore == 0 else " ❗ sotto zero" if valore < 0 else "")

    righe = ["📒 *Registri contrassegni*", f"_{periodo}_", "",
             f"🧪 *Alcol disponibile:* {q(r.alcol['finale'], 2, ' L')}"]
    if r.formati:
        righe += ["", "🍾 *Bottiglie*"] + [f"• {c.numero(float(f), 3)} L: {q(r.bottiglie[f]['finale'])}"
                                         for f in r.formati]
    if r.formati:
        righe += ["", "🏷️ *Contrassegni*"] + [f"• {c.numero(float(f), 3)} L: {q(r.contrassegni[c.kc(f)]['finale'])}"
                                             for f in r.formati]
    if r.gradazioni:
        righe += ["", "💧 *Prodotto finito*"] + [f"• {c.etichetta_gradazione(g)}: {q(r.prodotto[g]['finale'], 2, ' L')}"
                                               for g in r.gradazioni]
    errori = [k.messaggio for k in r.controlli if k.livello == "errore"]
    avvisi = [k.messaggio for k in r.controlli if k.livello == "avviso"]
    righe.append("")
    if errori:
        righe += ["❌ *I registri non quadrano:*"] + [f"• {m}" for m in errori[:5]]
    elif avvisi:
        righe += ["⚠️ *Da verificare:*"] + [f"• {m}" for m in avvisi[:5]]
    else:
        righe.append("✅ *Registri in regola*")
    righe.append("_Il dettaglio completo è nel PDF_ 📄")
    return "\n".join(righe)


def campo_numero(dove, etichetta: str, chiave_campo: str, intero: bool = False, **altri) -> float:
    """Campo numerico che parte VUOTO (Ed, 9/12/2026: scrivendo, lo 0 già presente non deve restare).
    Vuoto vale 0."""
    valore = dove.number_input(etichetta, min_value=0 if intero else 0.0, step=1 if intero else 1.0, value=None,
                               placeholder="0", key=chiave_campo, **altri)
    return valore or 0


def grado_ultimo(dati: dict) -> float:
    """Grado dell'ultimo alcol acquistato (proposto nelle lavorazioni); se non c'è, 96."""
    acquisti = [m for m in c.ordina(dati["movimenti"]) if m["tipo"] == c.ACQUISTO_ALCOL]
    return c.grado_alcol(acquisti[-1] if acquisti else dati["iniziali"]["alcol"])


def campo_grado(dove, chiave_campo: str, valore: float, etichetta: str = "Grado (% di alcol)") -> float:
    return float(dove.number_input(etichetta, min_value=0.1, max_value=100.0, step=0.1, format="%.1f",
                                   value=float(valore), key=chiave_campo))


def campi_acquisto_alcol(k, data: dt.date, m: dict | None = None) -> dict:
    """Campi dell'acquisto di alcol come nel registro "Materie prime – carico" (Ed, 10/12/2026); `m` = valori
    già salvati (modifica)."""
    m = m or {}
    c1, c2 = st.columns(2)
    if m:
        litri = float(c1.number_input("Litri idrati", min_value=0.0, step=1.0, value=float(m.get("litri") or 0),
                                      key=k("l")))
    else:
        litri = campo_numero(c1, "Litri idrati", k("l"))
    grado = campo_grado(c2, k("g"), c.grado_alcol(m))
    st.caption(f"Litri anidri (idrati × grado / 100): **{c.numero(c.anidri(litri, grado))}**")
    d1, d2, d3 = st.columns(3)
    tipi = c.TIPI_DOCUMENTO
    doc_tipo = d1.selectbox("Tipo documento", tipi, key=k("t"),
                            index=tipi.index(m["doc_tipo"]) if m.get("doc_tipo") in tipi else 0)
    doc_numero = d2.text_input("Numero documento", m.get("doc_numero", ""), key=k("nu"), placeholder="es. 1401")
    doc_data = d3.date_input("Data documento", dt.date.fromisoformat(m["doc_data"]) if m.get("doc_data") else data,
                             format="DD/MM/YYYY", key=k("dd"))
    e1, e2 = st.columns(2)
    mittente = e1.text_input("Mittente (fornitore)", m.get("mittente", ""), key=k("mi"),
                             placeholder="es. Alcoolital Srl")
    tipologia = e2.text_input("Tipologia del prodotto", m.get("tipologia") or c.TIPOLOGIA_ALCOL, key=k("tp"))
    campi = {"litri": litri, "grado": grado, "doc_tipo": doc_tipo, "doc_numero": doc_numero.strip(),
             "doc_data": doc_data.isoformat() if doc_data else None, "mittente": mittente.strip(),
             "tipologia": tipologia.strip() or c.TIPOLOGIA_ALCOL}
    if m.get("documento"):              # acquisti registrati prima del 10/12/2026: testo libero
        campi["documento"] = st.text_input("Documento (scritto prima, testo libero)", m["documento"],
                                           key=k("doc")).strip()
    return campi


def campi_lotto(k, quantita: int, m: dict | None = None, titolo: str = "") -> dict:
    """Serie e primo numero dei contrassegni (Ed, 10/12/2026: servono nel modulo ufficiale dei Contrassegni);
    l'ultimo numero si calcola da solo: primo + quantità − 1."""
    m = m or {}
    c1, c2, c3 = st.columns(3)
    serie = c1.text_input(f"Serie{titolo}", m.get("serie", ""), key=k("se"), placeholder="es. AAH")
    da = c2.text_input(f"Dal numero{titolo}", "" if m.get("numero_da") is None else str(m["numero_da"]),
                       key=k("da"), placeholder="es. 320091")
    da = "".join(ch for ch in da if ch.isdigit())
    a = c.ultimo_numero(da, quantita)
    c3.text_input(f"Al numero{titolo} (da solo)", "" if a is None else str(a), key=k(f"a{a}"), disabled=True)
    return {"serie": serie.strip().upper(), "numero_da": int(da) if da else None, "numero_a": a}


def campi_documento_scarico(k, data: dt.date, m: dict | None = None) -> dict:
    """Documento dello scarico (es. Nota di consegna n. …), come nei moduli ufficiali (Ed, 10/12/2026)."""
    m = m or {}
    d1, d2, d3 = st.columns(3)
    tipi = c.TIPI_DOCUMENTO_SCARICO
    doc_tipo = d1.selectbox("Tipo documento", tipi, key=k("t"),
                            index=tipi.index(m["doc_tipo"]) if m.get("doc_tipo") in tipi else 0)
    doc_numero = d2.text_input("Numero documento", m.get("doc_numero", ""), key=k("nu"))
    doc_data = d3.date_input("Data documento", dt.date.fromisoformat(m["doc_data"]) if m.get("doc_data") else data,
                             format="DD/MM/YYYY", key=k("dd"))
    return {"doc_tipo": doc_tipo, "doc_numero": doc_numero.strip(),
            "doc_data": doc_data.isoformat() if doc_data else None}


def lotti_scarico(k, bottiglie: dict, m: dict | None = None) -> dict:
    """Per ogni formato scaricato, la serie e i numeri dei contrassegni messi sulle bottiglie."""
    lotti = {}
    vecchi = (m or {}).get("lotti", {})
    for f, n in bottiglie.items():
        if n:
            st.markdown(f"Contrassegni usati sulle bottiglie **{c.etichetta_formato(f)}** ({n})")
            lotti[f] = campi_lotto(lambda nome, f=f: k(f"{nome}_{f}"), n, vecchi.get(f))
    return lotti


def campo_note(chiave_campo: str, esempio: str = "facoltative") -> str:
    return st.text_area("Note", key=chiave(chiave_campo), height=80, placeholder=esempio).strip()


def manca(messaggio: str) -> None:
    st.error(messaggio, icon=":material/info:")


# I pulsanti "Salva" restano SEMPRE attivi e i valori si controllano alla pressione. Prima erano spenti finché
# la quantità era 0: un numero appena scritto entra però solo con Invio o uscendo dal campo, quindi il tocco
# su "Salva" andava a vuoto (problema di Ed con gli acquisti di alcol, 9/12/2026).
def vista_registra(dati: dict) -> None:
    formati = [c.kf(f) for f in dati["formati"]]
    gradazioni = [c.kg(g) for g in dati["gradazioni"]]
    attuale = c.riepiloga(dati)       # giacenze di oggi, per i suggerimenti
    # Il tipo arriva già scelto dal pulsante premuto (apri_registra); se manca, il primo.
    tipo = st.pills("Cosa vuoi registrare?", list(c.NOMI_TIPI), format_func=c.NOMI_TIPI.get, key="contr_tipo",
                    default=None if "contr_tipo" in st.session_state else list(c.NOMI_TIPI)[0])
    if tipo is None:
        st.info("Scegli qui sopra cosa vuoi registrare.")
        return
    data = st.date_input("Data", dt.date.today(), format="DD/MM/YYYY", key=chiave("data"))

    if tipo == c.ACQUISTO_ALCOL:
        campi = campi_acquisto_alcol(lambda nome: chiave(f"al_{nome}"), data)
        note = campo_note("al_n")
        st.caption(f"Alcol in giacenza oggi: {c.numero(attuale.alcol['finale'])} L idrati "
                   f"({c.numero(attuale.alcol['finale_anidri'])} L anidri)")
        if st.button("Salva acquisto", type="primary", key=chiave("al_salva")):
            if campi["litri"] <= 0:
                manca("Scrivi i litri idrati di alcol acquistati.")
                return
            dati["movimenti"].append(c.nuovo_movimento(tipo, data, **campi, note=note))
            salva(dati, f"Registrato acquisto di {c.numero(campi['litri'])} L di alcol a "
                        f"{c.numero(campi['grado'])}°.")

    elif tipo == c.CARICO_BOTTIGLIE:
        c1, c2, c3 = st.columns(3)
        formato = c1.selectbox("Formato", formati, format_func=c.etichetta_formato, key=chiave("bo_f"))
        quantita = campo_numero(c2, "Bottiglie", chiave("bo_q"), intero=True)
        causale = c3.selectbox("Causale", [c.CAUSALE_ACQUISTO, c.CAUSALE_RIUTILIZZO], key=chiave("bo_c"))
        documento = st.text_input("Fattura / documento", key=chiave("bo_d"))
        note = campo_note("bo_n")
        if st.button("Salva carico", type="primary", key=chiave("bo_salva")):
            if quantita <= 0:
                manca("Scrivi quante bottiglie carichi.")
                return
            dati["movimenti"].append(c.nuovo_movimento(tipo, data, formato=float(formato), quantita=int(quantita),
                                                       causale=causale, documento=documento.strip(), note=note))
            salva(dati, f"Registrate {quantita} bottiglie {c.etichetta_formato(formato)} ({causale}).")

    elif tipo == c.CARICO_CONTRASSEGNI:
        c1, c2, c3 = st.columns(3)
        formato = c1.selectbox("Formato", formati, format_func=c.etichetta_formato, key=chiave("co_f"))
        quantita = campo_numero(c2, "Contrassegni", chiave("co_q"), intero=True)   # niente gradazione (Ed, 11/12)
        lotto = campi_lotto(lambda nome: chiave(f"co_{nome}"), quantita)
        documento = st.text_input("Documento di carico", key=chiave("co_d"))
        note = campo_note("co_n")
        if st.button("Salva acquisto", type="primary", key=chiave("co_salva")):
            if quantita <= 0:
                manca("Scrivi quanti contrassegni hai acquistato.")
                return
            dati["movimenti"].append(c.nuovo_movimento(tipo, data, formato=float(formato), quantita=int(quantita),
                                                       documento=documento.strip(), **lotto, note=note))
            salva(dati, f"Registrati {quantita} contrassegni {c.etichetta_formato(formato)}.")

    elif tipo == c.LAVORAZIONE:
        disponibile = max(c.alcol_disponibile(dati, data), 0.0)
        c1, c2, c3 = st.columns(3)
        alcol = c1.number_input("Alcol scaricato (litri idrati)", min_value=0.0, step=1.0, value=disponibile,
                                key=chiave("la_a"), help="Proposto: tutto l'alcol disponibile alla data scelta.")
        grado = campo_grado(st, chiave("la_g"), grado_ultimo(dati), "Grado dell'alcol scaricato (% di alcol)")
        st.caption(f"Alcol scaricato in litri anidri: **{c.numero(c.anidri(alcol, grado))}**")
        senza_alcolato = st.checkbox("Non conosco ancora l'alcolato ottenuto (lo completo dopo da «Movimenti»)",
                                     key=chiave("la_m"))
        alcolato = campo_numero(c2, "Alcolato ottenuto (litri)", chiave("la_l"), disabled=senza_alcolato)
        perc = c3.number_input("% alcol dell'alcolato", min_value=0.0, max_value=100.0, step=0.01, format="%.2f",
                               value=None, placeholder="0", key=chiave("la_p"), disabled=senza_alcolato) or 0
        note = campo_note("la_n")
        st.caption(f"Alcol disponibile al {data:%d/%m/%Y}: {c.numero(disponibile)} L")
        troppo = alcol > disponibile + c.TOLLERANZA
        if troppo:
            st.error(f"L'alcol usato ({c.numero(alcol)} L) supera quello disponibile al {data:%d/%m/%Y} "
                     f"({c.numero(disponibile)} L). Registra prima l'acquisto mancante o correggi i litri.")
        if not senza_alcolato and alcolato and perc:
            st.caption(f"Alcol L nell'alcolato: {c.numero(alcolato * perc / 100)} L")
        if st.button("Salva lavorazione", type="primary", key=chiave("la_salva")):
            if troppo:
                return
            if alcol <= 0:
                manca("Scrivi i litri di alcol scaricati.")
                return
            if not senza_alcolato and (alcolato <= 0 or perc <= 0):
                manca("Scrivi i litri di alcolato e la sua % di alcol, oppure spunta «Non conosco ancora "
                      "l'alcolato ottenuto».")
                return
            dati["movimenti"].append(c.nuovo_movimento(
                tipo, data, alcol_litri=alcol, grado=grado, alcolato_litri=None if senza_alcolato else alcolato,
                percentuale=None if senza_alcolato else perc, note=note))
            salva(dati, f"Registrata la lavorazione di {c.numero(alcol)} L di alcol.")

    elif tipo == c.PRODUZIONE:
        st.caption("Litri di prodotto finito ottenuti dall'alcolato, per gradazione.")
        colonne = st.columns(len(gradazioni))
        litri = {g: campo_numero(col, f"Litri al {c.etichetta_gradazione(g)}", chiave(f"pr_{g}"))
                 for g, col in zip(gradazioni, colonne)}
        note = campo_note("pr_n")
        puro = sum(l * float(g) / 100 for g, l in litri.items())
        if puro:
            st.caption(f"Alcol nel prodotto: {c.numero(puro)} L")
        if st.button("Salva produzione", type="primary", key=chiave("pr_salva")):
            if not any(litri.values()):
                manca("Scrivi i litri di prodotto finito di almeno una gradazione.")
                return
            dati["movimenti"].append(c.nuovo_movimento(tipo, data, litri={g: l for g, l in litri.items() if l},
                                                       note=note))
            salva(dati, "Registrata la produzione: " + ", ".join(
                f"{c.numero(l)} L al {c.etichetta_gradazione(g)}" for g, l in litri.items() if l) + ".")

    elif tipo == c.SCARICO:
        gradazione = st.selectbox("Gradazione", gradazioni, format_func=c.etichetta_gradazione, key=chiave("sc_g"))
        colonne = st.columns(len(formati))
        bottiglie = {f: campo_numero(col, f"Bottiglie {c.etichetta_formato(f)}", chiave(f"sc_{f}"), intero=True)
                     for f, col in zip(formati, colonne)}
        documento = campi_documento_scarico(lambda nome: chiave(f"sc_doc_{nome}"), data)
        lotti = lotti_scarico(lambda nome: chiave(f"sc_lo_{nome}"), bottiglie)
        note = campo_note("sc_n")
        litri = sum(float(f) * n for f, n in bottiglie.items())
        disp_prodotto = attuale.prodotto.get(gradazione, {}).get("finale", 0.0)
        st.info(f"Scarico: **{c.numero(litri)} L** al {c.etichetta_gradazione(gradazione)} "
                f"(prodotto finito disponibile: {c.numero(disp_prodotto)} L)")
        problemi = []
        if litri > disp_prodotto + c.TOLLERANZA:
            problemi.append(f"prodotto finito: servono {c.numero(litri)} L, ce ne sono {c.numero(disp_prodotto)}")
        for f, n in bottiglie.items():
            if n > attuale.bottiglie.get(f, {}).get("finale", 0):
                problemi.append(f"bottiglie {c.etichetta_formato(f)}: ne restano "
                                f"{c.numero(attuale.bottiglie.get(f, {}).get('finale', 0), 0)}")
            k = c.kc(f, gradazione)
            if n > attuale.contrassegni.get(k, {}).get("finale", 0):
                problemi.append(f"contrassegni {c.etichetta_contrassegno(k)}: ne restano "
                                f"{c.numero(attuale.contrassegni.get(k, {}).get('finale', 0), 0)}")
        if problemi:
            st.warning("Con questo scarico i registri non quadrerebbero:\n" + "\n".join(f"- {p}" for p in problemi))
        forza = bool(problemi) and st.checkbox("Registra lo stesso (sistemerò i carichi mancanti)",
                                               key=chiave("sc_forza"))
        if st.button("Salva scarico", type="primary", key=chiave("sc_salva")):
            if litri <= 0:
                manca("Scrivi quante bottiglie scarichi.")
                return
            if problemi and not forza:
                manca("Sistema i registri o spunta «Registra lo stesso».")
                return
            dati["movimenti"].append(c.nuovo_movimento(tipo, data, gradazione=float(gradazione),
                                                       bottiglie={f: int(n) for f, n in bottiglie.items() if n},
                                                       **documento, lotti=lotti, note=note))
            salva(dati, f"Registrato lo scarico di {c.numero(litri)} L al {c.etichetta_gradazione(gradazione)}.")

    elif tipo == c.RETTIFICA:
        modulo_rettifica(dati, data, formati, gradazioni, attuale)


def modulo_rettifica(dati: dict, data: dt.date, formati: list[str], gradazioni: list[str], attuale) -> None:
    """Correzione di una giacenza: rotture, contrassegni deteriorati o smarriti, cali, conteggio di inventario."""
    st.caption("Per correggere una giacenza: bottiglie rotte, contrassegni deteriorati o smarriti, cali, "
               "oppure quando il conteggio di magazzino non coincide con il registro.")
    registri = list(c.REGISTRI_RETTIFICA)
    preferito = st.session_state.get("contr_rett_registro")
    registro = st.selectbox("Cosa correggi", registri, format_func=c.REGISTRI_RETTIFICA.get, key=chiave("re_r"),
                            index=registri.index(preferito) if preferito in registri else 0)
    campi, chiave_g = {}, None
    if registro in ("bottiglie", "contrassegni"):
        campi["formato"] = float(st.selectbox("Formato", formati, format_func=c.etichetta_formato,
                                              key=chiave("re_f")))
    if registro == "prodotto":
        campi["gradazione"] = float(st.selectbox("Gradazione", gradazioni, format_func=c.etichetta_gradazione,
                                                 key=chiave("re_g")))
    prova = {"registro": registro, **campi}
    chiave_g = c.chiave_rettifica(prova)
    giacenza = (attuale.alcol["finale"] if registro == "alcol"
                else getattr(attuale, registro).get(chiave_g, {}).get("finale", 0.0))
    litri = registro in ("alcol", "prodotto")
    unita = "litri" if litri else "pezzi"

    verso = st.segmented_control("Correzione", ["Tolgo", "Aggiungo"], default="Tolgo", key=chiave("re_v"),
                                 help="«Tolgo» per rotture, perdite e cali; «Aggiungo» se al conteggio ce ne sono "
                                      "di più di quanti dice il registro.") or "Tolgo"
    c1, c2 = st.columns(2)
    quanto = campo_numero(c1, f"Quantità ({unita})", chiave("re_q"), intero=not litri)
    causali = c.CAUSALI_RETTIFICA[registro]
    causale = c2.selectbox("Causale", causali, key=chiave("re_c"),
                           index=causali.index("conteggio di inventario") if verso == "Aggiungo" else 0)
    note = st.text_input("Note (es. verbale, come è successo)", key=chiave("re_n"))
    delta = float(quanto) * (-1 if verso == "Tolgo" else 1)
    dopo = giacenza + delta
    decimali = 2 if litri else 0
    st.info(f"Giacenza oggi: **{c.numero(giacenza, decimali)}** {unita} → dopo la rettifica: "
            f"**{c.numero(dopo, decimali)}** {unita}")
    if dopo < -c.TOLLERANZA:
        st.error("Non si può togliere più di quanto c'è in giacenza.")
    if st.button("Salva rettifica", type="primary", key=chiave("re_salva")):
        if quanto <= 0:
            manca("Scrivi la quantità da correggere.")
            return
        if dopo < -c.TOLLERANZA:
            return
        movimento = c.nuovo_movimento(c.RETTIFICA, data, registro=registro, quantita=delta, causale=causale,
                                      note=note.strip(), **campi)
        dati["movimenti"].append(movimento)
        salva(dati, f"Registrata la rettifica: {c.descrivi(movimento)}.")


ICONE_TIPI = {c.ACQUISTO_ALCOL: "shopping_cart", c.CARICO_BOTTIGLIE: "wine_bar",
              c.CARICO_CONTRASSEGNI: "sell", c.LAVORAZIONE: "science", c.PRODUZIONE: "water_drop",
              c.SCARICO: "local_shipping", c.RETTIFICA: "exposure"}
PILLOLE_TIPI = {"Alcol": c.ACQUISTO_ALCOL, "Bottiglie": c.CARICO_BOTTIGLIE, "Contrassegni": c.CARICO_CONTRASSEGNI,
                "Lavorazioni": c.LAVORAZIONE, "Produzione": c.PRODUZIONE, "Scarichi": c.SCARICO,
                "Rettifiche": c.RETTIFICA}
MESI_MAIUSCOLI = [m.upper() for m in MESI]


def valore_movimento(m: dict) -> tuple[str, str]:
    """Il numero a destra della riga (come l'importo di un ordine) e la sua classe."""
    t = m["tipo"]
    if t == c.ACQUISTO_ALCOL:
        return f"+{c.numero(m['litri'])} L", "piu"
    if t in (c.CARICO_BOTTIGLIE, c.CARICO_CONTRASSEGNI):
        return f"+{c.numero(m['quantita'], 0)}", "piu"
    if t == c.LAVORAZIONE:
        if m.get("alcolato_litri") is None:
            return "Da completare", "att"
        return f"{c.numero(m['alcolato_litri'])} L", ""
    if t == c.PRODUZIONE:
        return f"+{c.numero(sum(float(x or 0) for x in m['litri'].values()))} L", "piu"
    if t == c.SCARICO:
        return f"−{c.numero(sum(float(n or 0) for n in m['bottiglie'].values()), 0)}", "meno"
    if t == c.RETTIFICA:
        return c.quantita_rettifica(m), "piu" if float(m["quantita"]) > 0 else "meno"
    return "", ""


def movimenti_html(movimenti: list[dict]) -> str:
    """Movimenti raggruppati per mese (dal più recente): riga con icona, tipo, descrizione e valore a destra."""
    pezzi, mese = [], None
    for m in movimenti:
        if m["data"][:7] != mese:
            if mese is not None:
                pezzi.append("</div>")
            mese = m["data"][:7]
            pezzi.append(f'<div class="cs-mese">{MESI_MAIUSCOLI[int(mese[5:7]) - 1]} {mese[:4]}</div>'
                         '<div class="cs-lista">')
        valore, classe = valore_movimento(m)
        note = f" · {html.escape(m['note'])}" if m.get("note") else ""
        pezzi.append(
            f'<div class="cs-riga"><div class="cs-ico">{stile.icona(ICONE_TIPI.get(m["tipo"], "inventory_2"))}</div>'
            f'<div class="cs-riga-testo"><div class="cs-riga-tit">{html.escape(c.NOMI_TIPI[m["tipo"]])}</div>'
            f'<div class="cs-riga-sotto">{html.escape(c.descrivi(m))}</div>'
            f'<div class="cs-riga-meta">{c.data_it(m["data"])}{note} · rif. {html.escape(m["id"][:4])}</div></div>'
            f'<div class="cs-riga-val {classe}">{html.escape(valore)}</div></div>')
    if mese is not None:
        pezzi.append("</div>")
    return "".join(pezzi)


def vista_movimenti(dati: dict) -> None:
    movimenti = list(reversed(c.ordina(dati["movimenti"])))
    if not movimenti:
        st.info("Nessun movimento registrato.")
        return
    scelta = st.pills("Tipo di movimento", ["Tutti", *PILLOLE_TIPI], default="Tutti", key="contr_tipo",
                      label_visibility="collapsed") or "Tutti"
    tipi = [] if scelta == "Tutti" else [PILLOLE_TIPI[scelta]]
    scelti = [m for m in movimenti if not tipi or m["tipo"] in tipi]
    elenco = pd.DataFrame([{"Data": c.data_it(m["data"]), "Tipo": c.NOMI_TIPI[m["tipo"]],
                            "Descrizione": c.descrivi(m), "Note": m.get("note", ""), "Rif.": m["id"][:4]}
                           for m in scelti], columns=["Data", "Tipo", "Descrizione", "Note", "Rif."])
    if not scelti:
        st.info("Nessun movimento di questo tipo.")
        return
    completa_prima = st.session_state.get("contr_completa", False)   # arrivo da "Completa il dato"
    if completa_prima:
        with st.container(key="card-completa"):
            modifica_movimento(dati, scelti)
    st.html(movimenti_html(scelti))
    if not completa_prima:
        with st.expander("Correggi o elimina un movimento", icon=":material/edit:"):
            modifica_movimento(dati, scelti)
    esporta.barra("Movimenti contrassegni", [("Movimenti", elenco)], chiave="movimenti",
                  sottotitolo="Tipi: " + (", ".join(c.NOMI_TIPI[t] for t in tipi) if tipi else "tutti"),
                  tabelle_whatsapp=[("Movimenti", elenco[["Data", "Tipo", "Descrizione"]])])


def modifica_movimento(dati: dict, scelti: list[dict], rimanenza: str | None = None) -> None:
    """Scelta di un movimento da completare, correggere o eliminare (parte dalle lavorazioni incomplete).
    Con `rimanenza` (gruppo) in fondo all'elenco c'è anche la rimanenza iniziale di quel registro."""
    etichette = {m["id"]: f"{c.data_it(m['data'])} · {c.NOMI_TIPI[m['tipo']]} · {c.descrivi(m)} (#{m['id'][:4]})"
                 for m in scelti}
    if rimanenza:
        data_ini = dati["iniziali"][rimanenza].get("data")
        etichette["rimanenza"] = "Rimanenza iniziale" + (f" · al {c.data_it(data_ini)}" if data_ini else "")
    da_completare = [m["id"] for m in scelti if m["tipo"] == c.LAVORAZIONE and m.get("alcolato_litri") is None]
    scelta = st.selectbox("Seleziona un dato da modificare" + (" o eliminare" if scelti else ""), list(etichette),
                          format_func=etichette.get, index=scelti.index(next(
                              m for m in scelti if m["id"] == da_completare[0])) if da_completare else 0)
    if scelta == "rimanenza":
        modulo_rimanenza(dati, rimanenza)
        return
    m = next(x for x in dati["movimenti"] if x["id"] == scelta)
    modulo_modifica(dati, m)

    if st.button("Elimina movimento", key=f"cancella-del{scelta}", icon=":material/delete:"):
        st.session_state["contr_elimina"] = scelta
    if st.session_state.get("contr_elimina") == scelta:
        st.warning(f"Eliminare «{etichette[scelta]}»? Non si può annullare.")
        if st.button("Sì, elimina", key=f"definitivo-del{scelta}"):
            dati["movimenti"] = [x for x in dati["movimenti"] if x["id"] != scelta]
            st.session_state.pop("contr_elimina", None)
            salva(dati, "Movimento eliminato.")


def _con_extra(valori: list[str], extra, chiave_fn) -> list[str]:
    """Valori impostati più quelli del movimento (un formato tolto dalle impostazioni resta modificabile)."""
    return sorted(set(valori) | {chiave_fn(x) for x in extra}, key=float)


def modulo_modifica(dati: dict, m: dict) -> None:
    """Correzione di un dato inserito in precedenza (Ed, 10/12/2026): gli stessi campi della registrazione, già
    compilati con i valori salvati. Il movimento resta lo stesso (stesso riferimento), cambiano solo i valori."""
    t = m["tipo"]

    def k(nome: str) -> str:
        return chiave(f"mod_{nome}_{m['id']}")

    formati = _con_extra([c.kf(f) for f in dati["formati"]],
                         ([m["formato"]] if "formato" in m else []) + list(m.get("bottiglie", {})), c.kf)
    gradazioni = _con_extra([c.kg(g) for g in dati["gradazioni"]],
                            ([m["gradazione"]] if "gradazione" in m else [])
                            + (list(m["litri"]) if t == c.PRODUZIONE else []), c.kg)
    nuovo = copy.deepcopy(m)
    problema = ""
    st.markdown(f"**Modifica: {c.NOMI_TIPI[t].lower()}**")
    nuovo["data"] = st.date_input("Data", dt.date.fromisoformat(m["data"]), format="DD/MM/YYYY",
                                  key=k("data")).isoformat()

    def numero(dove, etichetta, valore, nome, intero=False, **altri):
        if intero:
            return int(dove.number_input(etichetta, min_value=0, step=1, value=int(valore or 0), key=k(nome),
                                         **altri))
        return float(dove.number_input(etichetta, min_value=0.0, step=1.0, value=float(valore or 0), key=k(nome),
                                       **altri))

    def scegli(dove, etichetta, valori, attuale, etichetta_fn, nome):
        return dove.selectbox(etichetta, valori, format_func=etichetta_fn, key=k(nome),
                              index=valori.index(attuale) if attuale in valori else 0)

    if t == c.ACQUISTO_ALCOL:
        nuovo.update(campi_acquisto_alcol(lambda nome: k(f"al_{nome}"), dt.date.fromisoformat(nuovo["data"]), m))
        problema = "" if nuovo["litri"] > 0 else "Scrivi i litri idrati di alcol acquistati."

    elif t == c.CARICO_BOTTIGLIE:
        c1, c2, c3 = st.columns(3)
        nuovo["formato"] = float(scegli(c1, "Formato", formati, c.kf(m["formato"]), c.etichetta_formato, "bo_f"))
        nuovo["quantita"] = numero(c2, "Bottiglie", m["quantita"], "bo_q", intero=True)
        causali = [c.CAUSALE_ACQUISTO, c.CAUSALE_RIUTILIZZO]
        nuovo["causale"] = scegli(c3, "Causale", causali, m.get("causale"), str, "bo_c")
        nuovo["documento"] = st.text_input("Fattura / documento", m.get("documento", ""), key=k("bo_d")).strip()
        problema = "" if nuovo["quantita"] > 0 else "Scrivi quante bottiglie hai caricato."

    elif t == c.CARICO_CONTRASSEGNI:
        c1, c2, c3 = st.columns(3)
        nuovo["formato"] = float(scegli(c1, "Formato", formati, c.kf(m["formato"]), c.etichetta_formato, "co_f"))
        nuovo.pop("gradazione", None)            # Ed (11/12/2026): i contrassegni non hanno gradazione
        nuovo["quantita"] = numero(c2, "Contrassegni", m["quantita"], "co_q", intero=True)
        nuovo.update(campi_lotto(lambda nome: k(f"co_{nome}"), nuovo["quantita"], m))
        nuovo["documento"] = st.text_input("Documento di carico", m.get("documento", ""), key=k("co_d")).strip()
        problema = "" if nuovo["quantita"] > 0 else "Scrivi quanti contrassegni hai acquistato."

    elif t == c.LAVORAZIONE:
        c1, c2, c3 = st.columns(3)
        nuovo["alcol_litri"] = numero(c1, "Alcol scaricato (litri idrati)", m["alcol_litri"], "la_a")
        nuovo["grado"] = campo_grado(st, k("la_g"), c.grado_alcol(m), "Grado dell'alcol scaricato (% di alcol)")
        alcolato = numero(c2, "Alcolato ottenuto (litri)", m.get("alcolato_litri"), "la_l")
        perc = float(c3.number_input("% alcol", min_value=0.0, max_value=100.0, step=0.01, format="%.2f",
                                     value=float(m.get("percentuale") or 0), key=k("la_p")))
        if alcolato or perc:            # tutti e due a zero: la lavorazione resta da completare
            nuovo["alcolato_litri"], nuovo["percentuale"] = alcolato, perc
        else:
            nuovo["alcolato_litri"], nuovo["percentuale"] = None, None
        senza = dict(dati, movimenti=[x for x in dati["movimenti"] if x["id"] != m["id"]])
        disponibile = c.alcol_disponibile(senza, dt.date.fromisoformat(nuovo["data"]))
        st.caption(f"Alcol disponibile al {c.data_it(nuovo['data'])}: {c.numero(disponibile)} L"
                   + (f" · Alcol L nell'alcolato: {c.numero(alcolato * perc / 100)} L" if alcolato and perc
                      else ""))
        if nuovo["alcol_litri"] <= 0:
            problema = "Scrivi i litri di alcol scaricati."
        elif (alcolato or perc) and not (alcolato and perc):
            problema = "Scrivi sia i litri di alcolato sia la sua % di alcol (oppure lasciali tutti e due a 0)."

    elif t == c.PRODUZIONE:
        colonne = st.columns(len(gradazioni))
        litri = {g: numero(col, f"Litri al {c.etichetta_gradazione(g)}", m["litri"].get(g, 0), f"pr_{g}")
                 for g, col in zip(gradazioni, colonne)}
        nuovo["litri"] = {g: l for g, l in litri.items() if l}
        problema = "" if nuovo["litri"] else "Scrivi i litri di prodotto finito di almeno una gradazione."

    elif t == c.SCARICO:
        nuovo["gradazione"] = float(scegli(st, "Gradazione", gradazioni, c.kg(m["gradazione"]),
                                           c.etichetta_gradazione, "sc_g"))
        colonne = st.columns(len(formati))
        bottiglie = {f: numero(col, f"Bottiglie {c.etichetta_formato(f)}", m["bottiglie"].get(f, 0), f"sc_{f}",
                               intero=True) for f, col in zip(formati, colonne)}
        nuovo["bottiglie"] = {f: n for f, n in bottiglie.items() if n}
        nuovo.update(campi_documento_scarico(lambda nome: k(f"sc_doc_{nome}"),
                                             dt.date.fromisoformat(nuovo["data"]), m))
        nuovo["lotti"] = lotti_scarico(lambda nome: k(f"sc_lo_{nome}"), nuovo["bottiglie"], m)
        problema = "" if nuovo["bottiglie"] else "Scrivi quante bottiglie hai scaricato."

    elif t == c.RETTIFICA:
        registro = m["registro"]
        litri = registro in ("alcol", "prodotto")
        st.caption(f"Cosa corregge: {c.voce_rettifica(m)}")
        verso = st.segmented_control("Correzione", ["Tolgo", "Aggiungo"], key=k("re_v"),
                                     default="Tolgo" if float(m["quantita"]) < 0 else "Aggiungo") or "Tolgo"
        c1, c2 = st.columns(2)
        quanto = numero(c1, f"Quantità ({'litri' if litri else 'pezzi'})", abs(float(m["quantita"])), "re_q",
                        intero=not litri)
        nuovo["causale"] = scegli(c2, "Causale", c.CAUSALI_RETTIFICA[registro], m.get("causale"), str, "re_c")
        nuovo["quantita"] = quanto * (-1 if verso == "Tolgo" else 1)
        problema = "" if quanto > 0 else "Scrivi la quantità da correggere."

    nuovo["note"] = st.text_area("Note", m.get("note", ""), key=k("note"), height=80).strip()
    if not nuovo["note"] and "note" not in m:
        nuovo.pop("note")

    # Se la modifica fa andare sotto zero una giacenza lo si dice prima, come per lo scarico.
    prova = dict(dati, movimenti=[nuovo if x["id"] == m["id"] else x for x in dati["movimenti"]])
    prima = {x.messaggio for x in c.riepiloga(dati).controlli if x.livello == "errore"}
    nuovi = [x.messaggio for x in c.riepiloga(prova).controlli if x.livello == "errore" and x.messaggio not in prima]
    if nuovi:
        st.warning("Con questa modifica i registri non quadrerebbero:\n" + "\n".join(f"- {x}" for x in nuovi))
    forza = bool(nuovi) and st.checkbox("Salva lo stesso (sistemerò gli altri dati)", key=k("forza"))
    if st.button("Salva modifiche", type="primary", key=k("salva"), icon=":material/check:"):
        if problema:
            manca(problema)
            return
        if nuovo == m:
            st.info("Non hai cambiato nulla.")
            return
        if nuovi and not forza:
            manca("Sistema i dati o spunta «Salva lo stesso».")
            return
        m.clear()
        m.update(nuovo)
        salva(dati, f"Modifica salvata: {c.NOMI_TIPI[t].lower()} del {c.data_it(nuovo['data'])}.")


# Ed (10/12/2026): da ogni registro, "Modifica" apre i dati inseriti a mano in quel registro
TIPI_REGISTRO = {"alcol": (c.ACQUISTO_ALCOL,), "bottiglie": (c.CARICO_BOTTIGLIE,),
                 "contrassegni": (c.CARICO_CONTRASSEGNI,), "semilavorato": (c.LAVORAZIONE,),
                 "prodotto": (c.PRODUZIONE,), "scarichi": (c.SCARICO,)}
NOMI_REGISTRI = {"alcol": "Alcol", "bottiglie": "Bottiglie", "contrassegni": "Contrassegni",
                 "semilavorato": "Semilavorato", "prodotto": "Prodotto finito", "scarichi": "Scarichi"}


def movimenti_del_registro(dati: dict, registro: str) -> list[dict]:
    """Movimenti inseriti in un registro (con le sue rettifiche), dal più recente."""
    return [m for m in reversed(c.ordina(dati["movimenti"]))
            if m["tipo"] in TIPI_REGISTRO[registro] or (m["tipo"] == c.RETTIFICA and m.get("registro") == registro)]


def vista_modifica(dati: dict, registro: str) -> None:
    st.caption("Scegli il dato da correggere: i campi si aprono già compilati.")
    scelti = movimenti_del_registro(dati, registro)
    if not scelti and registro not in GRUPPI_RIMANENZA:
        st.info(f"Nel registro {NOMI_REGISTRI[registro]} non c'è ancora nessun dato inserito da modificare.")
        return
    modifica_movimento(dati, scelti, rimanenza=registro if registro in GRUPPI_RIMANENZA else None)


def vista_percentuale(dati: dict) -> None:
    andamento = c.andamento_percentuale(dati)
    if not andamento:
        st.info("Nessuna lavorazione con la % di alcol registrata.")
        return
    df = pd.DataFrame(andamento)
    df["data"] = pd.to_datetime(df["data"])
    media = (sum(a["percentuale"] * a["alcolato_litri"] for a in andamento)
             / sum(a["alcolato_litri"] for a in andamento))
    c1, c2, c3 = st.columns(3)
    c1.metric("Ultima lavorazione", f"{c.numero(andamento[-1]['percentuale'])}%",
              delta=(f"{c.numero(andamento[-1]['percentuale'] - andamento[-2]['percentuale'])} punti"
                     if len(andamento) > 1 else None))
    c2.metric("Media ponderata", f"{c.numero(media)}%")
    c3.metric("Lavorazioni", len(andamento))
    import altair as alt
    grafico = alt.Chart(df).mark_line(point=alt.OverlayMarkDef(size=80)).encode(
        x=alt.X("data:T", title="Data lavorazione", axis=alt.Axis(format="%d/%m/%Y")),
        y=alt.Y("percentuale:Q", title="% alcol dell'alcolato", scale=alt.Scale(zero=False, padding=20),
                  axis=alt.Axis(format=".2f")),
        tooltip=[alt.Tooltip("data:T", title="Data", format="%d/%m/%Y"),
                 alt.Tooltip("percentuale:Q", title="% alcol", format=".2f"),
                 alt.Tooltip("alcolato_litri:Q", title="Alcolato L")])
    st.altair_chart(grafico, width="stretch")
    elenco = pd.DataFrame([{"Data": c.data_it(a["data"]), "Alcol L": c.numero(a["alcol_litri"]),
                            "Alcolato L": c.numero(a["alcolato_litri"]), "% alcol": c.numero(a["percentuale"])}
                           for a in reversed(andamento)])
    tabella_html(elenco, indice=False)
    esporta.barra("Percentuale alcol delle lavorazioni", [("Lavorazioni", elenco)], chiave="percentuale",
                  sottotitolo=f"Media ponderata: {c.numero(media)}%")


def sezione_iniziali(chiave_sezione: str, icona: str, titolo: str, spiegazione: str):
    """Riquadro di una sezione delle rimanenze iniziali (richiesta di Ed, 9/12/2026: sezioni riconoscibili):
    bianco, con icona e titolo grandi come nei registri e una riga che dice cosa scrivere."""
    riquadro = st.container(key=f"ini-sez-{chiave_sezione}")
    riquadro.html(f'<div class="ini-tit">{stile.icona(icona)}{html.escape(titolo)}</div>'
                  f'<div class="ini-sotto">{html.escape(spiegazione)}</div>')
    return riquadro


COLONNE_LOTTI = ["Formato", "Serie", "Dal numero", "Al numero"]


def campi_lotti_iniziali(lotti: list[dict], formati: list[str], gradazioni: list[str], pre: str,
                         bloccato: bool) -> pd.DataFrame:
    """Serie e numeri dei contrassegni in rimanenza: un riquadro per lotto (formato, serie, primo e ultimo
    numero; niente gradazione, Ed 11/12/2026), con «Aggiungi un lotto» e «Togli». Restituisce le righe nella forma
    di `lotti_da_tabella`."""
    chiave = f"{pre}_righe_lotti"
    if chiave not in st.session_state:          # righe: numeri progressivi; i primi sono i lotti già salvati
        st.session_state[chiave] = list(range(max(len(lotti), 1)))
    righe = st.session_state[chiave]
    nomi_f = [c.etichetta_formato(f) for f in formati]
    st.markdown("**Serie e numeri dei contrassegni**")
    if not bloccato:
        st.caption("Un riquadro per ogni lotto, es. serie AAH dal 320091 al 320880. I pezzi si contano da soli "
                   "(ultimo − primo + 1) e in tutto devono fare la rimanenza scritta sopra. Se non li hai, lascia "
                   "vuoto.")
    valori = []
    for n, r in enumerate(righe, start=1):
        x = lotti[r] if r < len(lotti) else {}
        k = lambda nome: f"{pre}_lot_{r}_{nome}"  # noqa: E731
        with st.container(border=True, key=f"lotto-{pre}-{r}"):
            st.html(f'<div class="lotto-tit">Lotto {n}</div>')
            f_att = c.etichetta_formato(x["formato"]) if x.get("formato") else None
            formato = st.selectbox("Formato", nomi_f, index=nomi_f.index(f_att) if f_att in nomi_f else None,
                                   placeholder="Scegli", key=k("f"), disabled=bloccato)
            c3, c4, c5 = st.columns(3)
            serie = c3.text_input("Serie", x.get("serie", ""), placeholder="es. AAH", key=k("s"), disabled=bloccato)
            da = c4.text_input("Dal numero", "" if x.get("numero_da") is None else str(x["numero_da"]),
                               placeholder="es. 320091", key=k("da"), disabled=bloccato)
            a = c5.text_input("Al numero", "" if x.get("numero_a") is None else str(x["numero_a"]),
                              placeholder="es. 320880", key=k("a"), disabled=bloccato)
            da = int("".join(ch for ch in da if ch.isdigit()) or 0) or None
            a = int("".join(ch for ch in a if ch.isdigit()) or 0) or None
            if da and a and a >= da:
                st.caption(f"{c.numero(a - da + 1, 0)} contrassegni")
            if not bloccato and len(righe) > 1:
                st.button("Togli questo lotto", key=f"cancella-lotto-{pre}-{r}", icon=":material/delete:",
                          on_click=lambda r=r: st.session_state[chiave].remove(r))
        valori.append({"Formato": formato, "Serie": serie, "Dal numero": da, "Al numero": a})
    if not bloccato:
        st.button("Aggiungi un lotto", key=f"{pre}_aggiungi_lotto", icon=":material/add:",
                  on_click=lambda: st.session_state[chiave].append(max(st.session_state[chiave], default=-1) + 1))
    return pd.DataFrame(valori, columns=COLONNE_LOTTI)


def lotti_da_tabella(df: pd.DataFrame, formati: list[str], gradazioni: list[str]) -> tuple[list[dict], list[str]]:
    """Le righe scritte da Ed → lotti {formato, serie, numero_da, numero_a}; più gli errori."""
    per_formato = {c.etichetta_formato(f): f for f in formati}
    lotti, errori = [], []
    for n, riga in enumerate(df.to_dict("records"), start=1):
        vuota = all(v is None or (isinstance(v, float) and pd.isna(v)) or str(v).strip() == "" for v in riga.values())
        if vuota:
            continue
        try:
            da, a = int(riga["Dal numero"]), int(riga["Al numero"])
        except (TypeError, ValueError):
            errori.append(f"Lotto {n}: scrivi il primo e l'ultimo numero.")
            continue
        if a < da:
            errori.append(f"Lotto {n}: l'ultimo numero è più piccolo del primo.")
            continue
        if riga.get("Formato") not in per_formato:
            errori.append(f"Lotto {n}: scegli il formato.")
            continue
        lotti.append({"formato": per_formato[riga["Formato"]],
                      "serie": str(riga.get("Serie") or "").strip().upper(), "numero_da": da, "numero_a": a})
    return lotti, errori


# Ed (10/12/2026): «Dati della ditta e formati» (prima "Impostazioni") non modifica i registri. Le rimanenze
# iniziali si scrivono sempre nel registro ("Rimanenza iniziale") o, all'inizio, tutte insieme da "Per cominciare".
GRUPPI_RIMANENZA = {"alcol": "Alcol", "bottiglie": "Bottiglie", "contrassegni": "Contrassegni",
                    "prodotto": "Prodotto finito"}
SPIEGAZIONI_RIMANENZA = {"alcol": ("science", "Litri di alcol in magazzino alla data."),
                         "bottiglie": ("wine_bar", "Bottiglie vuote, per formato."),
                         "contrassegni": ("sell", "Contrassegni non ancora usati, per formato."),
                         "prodotto": ("water_drop", "Litri pronti da imbottigliare, per gradazione.")}
TITOLO_DITTA = "Dati della ditta e formati"
NOTE_IMPOSTAZIONI = (
    '<div class="note-impostazioni"><strong>Note</strong><ul>'
    "<li><b>Qui non si modificano i registri.</b> Si scrivono i dati della ditta per i registri ufficiali e si "
    "scelgono formati e gradazioni: nessuna di queste cose cambia le quantità.</li>"
    "<li>Le <b>rimanenze iniziali</b> (con serie e numeri dei contrassegni) si scrivono e si correggono "
    "<b>nel registro</b> (Alcol, Bottiglie, Contrassegni o Prodotto finito) con il pulsante <b>«Rimanenza "
    "iniziale»</b>, anche dopo aver registrato dei movimenti: le giacenze del registro si ricalcolano da quella "
    "data.</li>"
    "<li>Per le <b>differenze reali</b> (rotture, cali, contrassegni persi o in più, conteggio di inventario) usa "
    "<b>Rettifica</b>: resta scritta nel registro con data e causale.</li>"
    "<li>L'alcol non può mai andare sotto zero, nemmeno correggendo la rimanenza iniziale.</li>"
    "</ul></div>")


def bloccata(dati: dict, gruppo: str) -> bool:
    """Ed (10/12/2026): le rimanenze iniziali di un registro, una volta caricate, si possono bloccare (e sbloccare)
    per non cancellarle o cambiarle per sbaglio. Stato in `dati["blocchi_iniziali"][gruppo]`."""
    return bool(dati.get("blocchi_iniziali", {}).get(gruppo))


def imposta_blocco(dati: dict, gruppo: str, bloccare: bool) -> None:
    dati.setdefault("blocchi_iniziali", {})[gruppo] = bloccare


def campi_rimanenza(dati: dict, gruppo: str, formati: list[str], gradazioni: list[str], bloccato: bool = False,
                    pre: str = "ini"):
    """Campi della rimanenza iniziale di un registro, già compilati. Restituisce una funzione che, al
    salvataggio, dà (valore da salvare, errori, avvisi). `bloccato` = campi grigi, solo da leggere."""
    ini = dati["iniziali"][gruppo]
    icona, spiegazione = SPIEGAZIONI_RIMANENZA[gruppo]
    with sezione_iniziali(f"{pre}-{gruppo}", icona, GRUPPI_RIMANENZA[gruppo], spiegazione):
        if bloccato:
            st.caption("Bloccata: per cambiarla tocca «Sblocca» nel registro, alla voce «Rimanenze iniziali».")
        valore = dt.date.fromisoformat(ini["data"]) if ini.get("data") else None
        nome = "prodotto finito" if gruppo == "prodotto" else gruppo
        if gruppo == "alcol":
            c1, c2 = st.columns(2)
            d = c1.date_input(f"Data rimanenza {nome}", valore, format="DD/MM/YYYY", key=f"{pre}_d_{gruppo}",
                              disabled=bloccato)
            litri = c2.number_input("Litri idrati", min_value=0.0, step=1.0, value=float(ini.get("litri") or 0),
                                    key=f"{pre}_l_alcol", disabled=bloccato)
            grado = float(st.number_input("Grado (% di alcol)", min_value=0.1, max_value=100.0, step=0.1,
                                          format="%.1f", value=float(c.grado_alcol(ini)), key=f"{pre}_g_alcol",
                                          disabled=bloccato))
        else:
            d = st.date_input(f"Data rimanenza {nome}", valore, format="DD/MM/YYYY", key=f"{pre}_d_{gruppo}",
                              disabled=bloccato)
        if gruppo == "bottiglie":
            q = {f: col.number_input(c.etichetta_formato(f), min_value=0, step=1,
                                     value=int(ini["quantita"].get(f, 0)), key=f"{pre}_b{f}", disabled=bloccato)
                 for f, col in zip(formati, st.columns(len(formati)))}
        elif gruppo == "contrassegni":
            # Ed (11/12/2026): per formato, senza distinguere la gradazione
            q = {c.kc(f): col.number_input(c.etichetta_formato(f), min_value=0, step=1,
                                           value=int(ini["quantita"].get(c.kc(f), 0)), key=f"{pre}_c{c.kc(f)}",
                                           disabled=bloccato)
                 for f, col in zip(formati, st.columns(len(formati)))}
            # Ed (10/12/2026): serie e numeri dei contrassegni in rimanenza, per il modulo ufficiale. Prima una
            # tabella modificabile (st.data_editor): Ed: "non sembra modificabile" → un riquadro per lotto con
            # campi normali, «Aggiungi un lotto» e «Togli».
            tabella_l = campi_lotti_iniziali(ini.get("lotti", []), formati, gradazioni, pre, bloccato)
        elif gruppo == "prodotto":
            q = {g: col.number_input(f"Litri al {c.etichetta_gradazione(g)}", min_value=0.0, step=1.0,
                                     value=float(ini["litri"].get(g, 0)), key=f"{pre}_p{g}", disabled=bloccato)
                 for g, col in zip(gradazioni, st.columns(len(gradazioni)))}

    def costruisci() -> tuple[dict, list[str], list[str]]:
        data = d.isoformat() if d else None
        if gruppo == "alcol":
            return {"data": data, "litri": litri, "grado": grado}, [], []
        if gruppo == "bottiglie":
            return {"data": data, "quantita": {f: n for f, n in q.items() if n}}, [], []
        if gruppo == "prodotto":
            return {"data": data, "litri": {g: x for g, x in q.items() if x}}, [], []
        lotti, errori = lotti_da_tabella(tabella_l, formati, gradazioni)
        diversi = [c.etichetta_contrassegno(k) for k, n in q.items()
                   if any(c.kc(x["formato"]) == k for x in lotti)
                   and sum(x["numero_a"] - x["numero_da"] + 1 for x in lotti if c.kc(x["formato"]) == k) != n]
        avvisi = ["Attenzione: per " + ", ".join(diversi) + " i numeri dei lotti non fanno la rimanenza scritta."
                  ] if diversi else []
        return {"data": data, "quantita": {k: n for k, n in q.items() if n}, "lotti": lotti}, errori, avvisi
    return costruisci


def modulo_rimanenza(dati: dict, gruppo: str) -> None:
    """La rimanenza iniziale di un registro: dal pulsante «Rimanenze iniziali» del registro o da Modifica. Ed
    (10/12/2026): si scrive e si corregge sempre, anche dopo aver registrato dei movimenti; una volta caricata si
    può bloccare (campi grigi, niente salvataggio) e sbloccare."""
    formati = [c.kf(f) for f in dati["formati"]]
    gradazioni = [c.kg(g) for g in dati["gradazioni"]]
    nome = GRUPPI_RIMANENZA[gruppo]
    if bloccata(dati, gruppo):
        stile_info = "Rimanenze iniziali **bloccate**: non si possono cambiare né cancellare per sbaglio. Per " \
                     "correggerle tocca «Sblocca»."
        st.info(stile_info, icon=":material/lock:")
        campi_rimanenza(dati, gruppo, formati, gradazioni, bloccato=True, pre="modini")
        with st.container(key=f"conferma-sblocca-{gruppo}"):
            if st.button("Sblocca", key=f"sblocca-{gruppo}", icon=":material/lock_open:", width="stretch"):
                imposta_blocco(dati, gruppo, False)
                salva(dati, f"Rimanenze iniziali {nome} sbloccate: ora si possono cambiare.")
        return
    st.info("Cambiando la rimanenza iniziale si ricalcolano tutte le giacenze del registro da quella data. Per "
            "le differenze reali (rotture, cali, contrassegni persi) usa invece «Rettifica».", icon=":material/info:")
    # Senza st.form: «Aggiungi un lotto» deve poter aggiungere subito un riquadro (in un form non si può)
    costruisci = campi_rimanenza(dati, gruppo, formati, gradazioni, pre="modini")
    blocca_dopo = st.checkbox("Bloccale dopo il salvataggio (consigliato)", value=True, key=f"modini_blocca_{gruppo}")
    if st.button("Salva le rimanenze iniziali", type="primary", key=f"salva-ini-{gruppo}"):
        valore, errori, avvisi = costruisci()
        if errori:
            st.error("\n".join(f"- {e}" for e in errori))
            return
        dati["iniziali"][gruppo] = valore
        imposta_blocco(dati, gruppo, blocca_dopo)
        salva(dati, f"Rimanenze iniziali {nome} salvate" + (" e bloccate." if blocca_dopo else ".")
              + "".join(f" {a}" for a in avvisi))


def vista_ditta_formati(dati: dict) -> None:
    """«Dati della ditta e formati» (Ed, 10/12/2026: prima "Impostazioni", con dentro anche le rimanenze iniziali,
    che ora stanno solo nei registri): dati della ditta per i registri ufficiali, formati e gradazioni."""
    st.caption("I dati della ditta per i registri ufficiali e i formati e le gradazioni che usi. Le rimanenze "
               "iniziali si scrivono nei registri (vedi le note in fondo).")
    with st.form("contr_impostazioni"):
        ditta = dati.get("ditta", {})
        with sezione_iniziali("ditta", "badge", "Dati della ditta", "Per i registri ufficiali compilati (copertina e "
                              "piè di pagina di ogni foglio)."):
            nome_ditta = st.text_input("Ditta (denominazione)", ditta.get("nome", ""))
            c1, c2 = st.columns([2, 1])
            deposito = c1.text_input("Deposito sito in", ditta.get("deposito", ""),
                                     placeholder="Comune (provincia) – via e numero")
            codice = c2.text_input("Codice ditta", ditta.get("codice", ""))
        with sezione_iniziali("impostazioni", "tune", "Formati e gradazioni",
                              "Le capienze delle bottiglie e le gradazioni che usi."):
            c1, c2 = st.columns(2)
            formati_txt = c1.text_input("Formati bottiglie (litri, separati da ;)",
                                        "; ".join(c.numero(f, 3) for f in dati["formati"]))
            grad_txt = c2.text_input("Gradazioni del prodotto finito (%, separate da ;)",
                                     "; ".join(c.numero(g) for g in dati["gradazioni"]))
        if st.form_submit_button("Salva", type="primary"):
            try:
                nuovi_formati, nuove_grad = leggi_numeri(formati_txt), leggi_numeri(grad_txt)
            except ValueError:
                st.error("Formati e gradazioni: scrivi solo numeri separati da ; (es. 0,03; 0,5; 1).")
                return
            if not nuovi_formati or not nuove_grad:
                st.error("Serve almeno un formato e una gradazione.")
                return
            dati["formati"], dati["gradazioni"] = sorted(nuovi_formati), sorted(nuove_grad)
            dati["ditta"] = {"nome": nome_ditta.strip(), "deposito": deposito.strip(), "codice": codice.strip().upper()}
            salva(dati, "Dati della ditta e formati salvati.")
    st.html(NOTE_IMPOSTAZIONI)
    st.caption(f"I dati sono salvati {archivio().descrizione}.")


def vista_rimanenze_iniziali(dati: dict) -> None:
    """«Per cominciare»: tutte le rimanenze iniziali insieme (alcol, bottiglie, contrassegni, prodotto finito). Le
    stesse si scrivono e si correggono anche una per una dal registro («Rimanenza iniziale»)."""
    st.caption("Le rimanenze da cui partono i registri. Poi registra acquisti, lavorazioni e scarichi come "
               "movimenti. Puoi sempre cambiarle dal registro, con il pulsante «Rimanenza iniziale».")
    formati = [c.kf(f) for f in dati["formati"]]
    gradazioni = [c.kg(g) for g in dati["gradazioni"]]
    costruisci = {g: campi_rimanenza(dati, g, formati, gradazioni, bloccato=bloccata(dati, g))
                  for g in GRUPPI_RIMANENZA}
    blocca_dopo = st.checkbox("Bloccale dopo il salvataggio (consigliato)", value=True, key="ini_blocca")
    if st.button("Salva le rimanenze iniziali", type="primary", key="salva-ini-tutte"):
        nuove, avvisi = {}, []
        for g, fn in costruisci.items():
            if bloccata(dati, g):          # bloccate: restano come sono
                continue
            valore, errori, attenzione = fn()
            if errori:
                st.error(f"{GRUPPI_RIMANENZA[g]}:\n" + "\n".join(f"- {e}" for e in errori))
                return
            nuove[g], avvisi = valore, avvisi + attenzione
        dati["iniziali"].update(nuove)
        for g in nuove:
            imposta_blocco(dati, g, blocca_dopo)
        salva(dati, "Rimanenze iniziali salvate" + (" e bloccate." if blocca_dopo else ".")
              + "".join(f" {a}" for a in avvisi))
    st.caption("Formati e gradazioni si scelgono in Registri → Strumenti → «Dati della ditta e formati».")


# --------------------------------------------------------------------------- #
@st.cache_data(ttl=120, show_spinner=False)
def da_verificare(id_drive: str | None, credenziali: str | None) -> int | None:
    """Quanti controlli dei registri chiedono attenzione (errori e avvisi); None se i dati non si leggono."""
    _SORGENTE.update(id_drive=id_drive, credenziali=credenziali)
    try:
        return len(c.riepiloga(archivio().carica()).controlli)
    except Exception:  # noqa: BLE001
        return None


VISTE = ["Situazione", "Movimenti", "Registri"]


def vai_a(vista: str) -> None:
    st.session_state["vista_contrassegni"] = vista
    lascia_vista()


def lascia_vista() -> None:
    for nome in ("contr_registra", "contr_iniziali", "contr_rimanenza", "contr_modifica", "contr_ritorno",
                 "contr_completa"):
        st.session_state.pop(nome, None)
    for nome in [k for k in st.session_state if str(k).endswith("_righe_lotti")]:   # riquadri dei lotti: si
        st.session_state.pop(nome, None)                                              # ripartirà dai dati salvati


def completa_dato() -> None:
    vai_a("Movimenti")
    st.session_state["contr_completa"] = True


def apri_registra(tipo: str | None = None, ritorno: str = "Situazione", registro: str | None = None) -> None:
    """Apre "Registra un movimento" con il tipo già scelto (per la rettifica anche il registro da correggere);
    salvato o annullato, si torna a `ritorno`."""
    st.session_state.update(contr_registra=True, contr_ritorno=ritorno, contr_in_cima=True,
                            contr_tipo=tipo or list(c.NOMI_TIPI)[0], contr_rett_registro=registro)


def apri_modifica(registro: str) -> None:
    """Apre a schermo intero la modifica dei dati inseriti in un registro; salvato o annullato, si torna ai Registri."""
    st.session_state.update(contr_modifica=registro, contr_ritorno="Registri", contr_in_cima=True)
    st.session_state.pop("contr_elimina", None)


def apri_rimanenza(gruppo: str) -> None:
    """Pulsante «Rimanenza iniziale» di un registro: la sua rimanenza, sempre modificabile (Ed, 10/12/2026)."""
    st.session_state.update(contr_rimanenza=gruppo, contr_ritorno="Registri", contr_in_cima=True)


def apri_iniziali(ritorno: str = "Situazione") -> None:
    """«Per cominciare»: tutte le rimanenze iniziali insieme, a schermo intero."""
    st.session_state.update(contr_iniziali=True, contr_ritorno=ritorno, contr_in_cima=True)


def torna_in_cima() -> None:
    """Una volta sola, dopo aver aperto una pagina o salvato: la pagina riparte dall'inizio, non da metà."""
    if st.session_state.pop("contr_in_cima", False):
        volte = st.session_state["contr_cime"] = st.session_state.get("contr_cime", 0) + 1
        with st.container(key="contr-in-cima"):
            st.html(f'<script>/* {volte} */ document.querySelector(\'[data-testid="stMain"]\')?.scrollTo(0, 0);'
                    "</script>", unsafe_allow_javascript=True)


def vuoto(dati: dict) -> bool:
    """Ancora nessun dato: né movimenti né rimanenze iniziali."""
    ini = dati["iniziali"]
    return not (dati["movimenti"] or ini["alcol"].get("litri") or ini["bottiglie"].get("quantita")
                or ini["contrassegni"].get("quantita") or ini["prodotto"].get("litri"))


ICONA_BOTTIGLIA = "liquor"
GOCCE = ("humidity_low", "humidity_mid", "humidity_high")       # goccia sempre più piena = più gradi


def gradino(i: int, n: int, gradini: int) -> int:
    """Posizione della voce i di n su una scala di `gradini` (estremi inclusi): con 2 voci primo e ultimo."""
    return 0 if n <= 1 else round(i * (gradini - 1) / (n - 1))


def goccia(g: str, gradazioni: list[str]) -> str:
    """Gradazione con la sua goccia: mezza vuota per la più bassa, piena per la più alta (a tinta unica)."""
    i, n = gradazioni.index(g), len(gradazioni)
    return f'{stile.icona(GOCCE[gradino(i, n, len(GOCCE))])}{html.escape(c.etichetta_gradazione(g))}'


def formato_html(f: str, formati: list[str]) -> str:
    """Bottiglia disegnata più grande quanto più è capiente, sopra i litri."""
    i, n = formati.index(f), len(formati)
    dimensione = 1.2 + (i / (n - 1) if n > 1 else 1) * 0.9
    return (f'<div class="cs-formato"><span class="ico" aria-hidden="true" style="font-size:{dimensione:.2f}rem">'
            f'{ICONA_BOTTIGLIA}</span>{html.escape(c.numero(float(f), 3))} L</div>')


def cella_html(valore: float, descrizione: str, unita: str = "", decimali: int = 0, sopra: str = "") -> str:
    """Una rimanenza: il numero e sotto, piccolo, l'unità o lo stato (esaurito, sotto zero)."""
    if valore < 0:
        stato, sotto = " neg", "sotto zero"
    elif valore == 0:
        stato, sotto = " zero", "esaurito"
    else:
        stato, sotto = "", unita
    testo = f"{descrizione}: {c.numero(valore, decimali)} {unita or ''}".strip()
    return (f'<div class="cs-cella{stato}" title="{html.escape(testo)}" aria-label="{html.escape(testo)}">'
            + (f'<div class="cs-int-grado">{sopra}</div>' if sopra else "")
            + f'<div class="cs-num">{c.numero(valore, decimali)}</div>'
            f'<div class="cs-nota">{html.escape(sotto)}</div></div>')


def alcol_html(dati: dict, r: c.Riepilogo) -> str:
    """Scheda grande dell'alcol disponibile con lo stato dei registri (come la tessera socio)."""
    errori = any(k.livello == "errore" for k in r.controlli)
    avvisi = any(k.livello == "avviso" for k in r.controlli)
    chip = ('<span class="cs-chip c-neg">Non quadra</span>' if errori else
            '<span class="cs-chip c-att">Da verificare</span>' if avvisi else
            f'<span class="cs-chip c-ok">{stile.icona("check_circle")}In regola</span>')
    alcol = r.alcol["finale"]
    acquisti = [m["data"] for m in dati["movimenti"] if m["tipo"] == c.ACQUISTO_ALCOL]
    ultimo = f'<div class="cs-hero-sotto">Ultimo acquisto: {c.data_it(max(acquisti))}</div>' if acquisti else ""
    return (f'<div class="cs-hero{" neg" if alcol < 0 else ""}"><div class="cs-hero-testa">'
            f'<div class="cs-hero-et">Alcol disponibile</div>{chip}</div>'
            f'<div class="cs-hero-num">{c.numero(alcol)} <small>litri</small></div>{ultimo}</div>')


def griglie_html(r: c.Riepilogo) -> str:
    """Bottiglie, contrassegni e prodotto finito in una tabella a fasce (richiesta di Ed, 9/12/2026): una fascia
    per ogni formato di bottiglia con bottiglie e contrassegni (Ed, 11/12/2026: contrassegni solo per formato), poi il
    prodotto finito con una cella per gradazione, ciascuna con la sua goccia."""
    F, G = r.formati, r.gradazioni
    if not F and not G:
        return ""
    colonne = "grid-template-columns: minmax(4.4rem, 1fr) repeat(2, minmax(0, 1.25fr))"
    intestazione = (f'<div class="cs-intest" style="{colonne}"><span style="grid-column: 2">Bottiglie</span>'
                    '<span style="grid-column: 3">Contrassegni</span></div>')
    fasce = []
    for f in F:
        nome = f"{c.numero(float(f), 3)} L"
        celle = [cella_html(r.bottiglie[f]["finale"], f"Bottiglie {nome}", "pezzi"),
                 cella_html(r.contrassegni[c.kc(f)]["finale"], f"Contrassegni {nome}", "pezzi")]
        fasce.append(f'<div class="cs-fascia" style="{colonne}">{formato_html(f, F)}{"".join(celle)}</div>')
    if G:
        col_p = f"grid-template-columns: minmax(4.4rem, 1fr) repeat({len(G)}, minmax(0, 1.25fr))"
        prodotto = "".join(cella_html(r.prodotto[g]["finale"], f"Prodotto finito {c.etichetta_gradazione(g)}",
                                      "litri", 2, sopra=goccia(g, G)) for g in G)
        fasce.append(f'<div class="cs-fascia cs-prodotto" style="{col_p}"><div class="cs-formato">'
                     f'{stile.icona("water_drop")}Prodotto finito</div>{prodotto}</div>')
    return ('<div class="cs-sezione">Bottiglie, contrassegni e prodotto finito</div>'
            f'<div class="cs-matrice">{intestazione}{"".join(fasce)}</div>')


def vista_situazione(dati: dict) -> None:
    """Prima schermata: rimanenze a oggi ben visibili, cosa c'è da verificare, il pulsante per registrare."""
    r = c.riepiloga(dati)
    st.html('<div class="cs-titolo">Rimanenze a oggi</div>')
    st.html(alcol_html(dati, r))
    if vuoto(dati):
        with st.container(key="card-inizia-contrassegni"):
            st.html('<div class="cs-card-tit">Per cominciare</div><div class="cs-card-testo">Scrivi a mano le '
                    "rimanenze di partenza (alcol, bottiglie, contrassegni, prodotto finito). Poi registra ogni "
                    "acquisto, lavorazione e scarico: totali e rimanenze si calcolano da soli.</div>")
            st.button("Inserisci le rimanenze iniziali", key="contr-inizia", icon=":material/edit:",
                      on_click=apri_iniziali, width="stretch")
    # Richiesta di Ed (9/12/2026): spiegato e con la stessa grafica di "Per cominciare", subito sotto
    with st.container(key="card-registra-contrassegni"):
        st.html('<div class="cs-card-tit">Registra un movimento</div><div class="cs-card-testo">Ogni volta che '
                "compri alcol, bottiglie o contrassegni, fai una lavorazione, produci o imbottigli (scarico), "
                "scrivilo qui con la data: registri e rimanenze si aggiornano da soli.</div>")
        st.button("Registra un movimento", key="registra-movimento", icon=":material/add:",
                  on_click=apri_registra, width="stretch")
    errori = [k for k in r.controlli if k.livello == "errore"]
    avvisi = [k for k in r.controlli if k.livello == "avviso"]
    if errori:
        with st.container(key="card-errori-contrassegni"):
            st.html('<div class="cs-card-tit t-neg">I registri non quadrano</div><ul class="cs-elenco">'
                    + "".join(f"<li>{html.escape(k.messaggio)}</li>" for k in errori) + "</ul>")
            st.button("Controlla i movimenti", key="contr-vai-movimenti", icon=":material/list:",
                      on_click=vai_a, args=("Movimenti",), width="stretch")
    if avvisi:
        with st.container(key="card-avvisi-contrassegni"):
            st.html('<div class="cs-card-tit t-att">Da verificare</div><ul class="cs-elenco">'
                    + "".join(f"<li>{html.escape(k.messaggio)}</li>" for k in avvisi) + "</ul>")
            st.button("Completa il dato", key="contr-completa", icon=":material/edit:", on_click=completa_dato,
                      width="stretch")
    st.html(griglie_html(r))


def mostra(id_drive: str | None = None, credenziali: str | None = None, copia_excel: str | None = None) -> None:
    """id_drive: file dei dati su Google Drive (se manca, file locale dati/contrassegni.json).
    copia_excel: dove tenere la copia Excel dei registri (solo sul PC: [contrassegni] copia_excel in config.toml)."""
    _SORGENTE.update(id_drive=id_drive, credenziali=credenziali, copia_excel=copia_excel)
    try:
        dati = archivio().carica()
    except Exception as errore:  # noqa: BLE001
        st.error("Non riesco a leggere i dati dei Contrassegni da Google Drive. Controlla la connessione a "
                 "internet e riprova tra poco; se il problema resta, chiedi aiuto.")
        st.caption(f"Dettaglio tecnico: {type(errore).__name__}: {str(errore)[:200]}")
        return
    st.session_state["contr_base"] = copy.deepcopy(dati)   # com'erano all'apertura: serve a salva()
    aggiorna_copia_excel(dati)        # anche i movimenti registrati dal telefono finiscono nella copia
    torna_in_cima()
    if messaggio := st.session_state.pop("contr_avviso", None):
        st.success(messaggio)
    if messaggio := st.session_state.pop("contr_toast", None):
        st.toast(messaggio, icon=":material/check_circle:")

    if (st.session_state.get("contr_registra") or st.session_state.get("contr_iniziali")
            or st.session_state.get("contr_rimanenza") in GRUPPI_RIMANENZA
            or st.session_state.get("contr_modifica") in TIPI_REGISTRO):
        ritorno = st.session_state.get("contr_ritorno", "Situazione")
        # Ed (10/12/2026): «← Indietro» con carattere e colore di «← Home» (CSS st-key-indietro-…)
        with st.container(key="indietro-contrassegni"):
            st.button("Indietro", key="contr-indietro", icon=":material/arrow_back:", on_click=vai_a, args=(ritorno,),
                      help="Torna ai registri" if ritorno == "Registri" else "Torna alla situazione")
        if st.session_state.get("contr_registra"):
            st.subheader("Registra un movimento")
            vista_registra(copy.deepcopy(dati))
        elif (gruppo := st.session_state.get("contr_rimanenza")) in GRUPPI_RIMANENZA:
            st.subheader(f"Rimanenze iniziali · {GRUPPI_RIMANENZA[gruppo]}")
            modulo_rimanenza(copy.deepcopy(dati), gruppo)
        elif registro := st.session_state.get("contr_modifica"):
            st.subheader(f"Modifica · {NOMI_REGISTRI[registro]}")
            vista_modifica(copy.deepcopy(dati), registro)
        else:
            st.subheader("Rimanenze iniziali")
            vista_rimanenze_iniziali(copy.deepcopy(dati))
        return

    if dopo := st.session_state.pop("contr_vista_dopo", None):   # dopo un salvataggio: la vista di partenza
        st.session_state["vista_contrassegni"] = dopo
    st.session_state.setdefault("vista_contrassegni", VISTE[0])
    vista = st.segmented_control("Cosa vuoi vedere", VISTE, key="vista_contrassegni", label_visibility="collapsed",
                                 width="stretch", on_change=lascia_vista) or VISTE[0]
    # Ogni vista lavora su una copia: una modifica rifiutata non deve restare nei dati mostrati altrove.
    if vista == "Situazione":
        vista_situazione(dati)
    elif vista == "Movimenti":
        vista_movimenti(copy.deepcopy(dati))
    else:
        da, a = scegli_periodo(dati)
        r = c.riepiloga(dati, da, a)
        mostra_controlli(r)
        with st.container(key="schede-registri"):
            st.html('<div class="cs-sezione">Registri</div>')
            st.caption("Apri un registro per scrivere a mano i suoi dati (acquisti, carichi, rimanenza iniziale, "
                       "rettifiche): totali e rimanenze finali si calcolano da soli.")
            vista_registri(dati, r)
            st.html('<div class="cs-sezione">Strumenti</div>')
            with st.expander("**Andamento % alcol** dell'alcolato", icon=":material/show_chart:"):
                vista_percentuale(dati)
            with st.expander(f"**{TITOLO_DITTA}** · anagrafica, formati, gradazioni", icon=":material/badge:"):
                vista_ditta_formati(copy.deepcopy(dati))
