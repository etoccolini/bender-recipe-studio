# Bender Recipe Studio — Monsieur Cuisine Smart

Ricettario self-hosted e open source per Monsieur Cuisine Smart. Importa una ricetta da ChatGPT in JSON, da testo, Markdown o da un URL che espone schema.org Recipe. Modifica ingredienti e passaggi, adatta le quantità per porzione e genera la lista della spesa. Il caricatore trasferisce le ricette private nel tuo account Lidl e le rilegge per verificarle.

## Home Assistant: direct recipe delivery to Monsieur Cuisine Smart

**Experimental community extension:** send guided recipes directly from Home Assistant to your Monsieur Cuisine Smart account, attach a JPEG cover and publish privately in Italian. The local workflow has been verified against the cloud API; the public installer still needs a clean-install test. No remote cooking activation. Based on the MIT-licensed [MrVain74/ha-monsieur-cuisine](https://github.com/MrVain74/ha-monsieur-cuisine).

[Installation, examples and limitations (English)](docs/home-assistant.md#direct-private-recipe-delivery-experimental) · [Extension installer](integrations/home-assistant/install_monsieur_cuisine_it.py)

## Avvio

Su Windows x64, scarica il pacchetto della release, estrailo e apri `Avvia-Studio.cmd`. Servono Python 3.11 o successivo e Chrome, Chromium o Edge. Il runtime Node.js 24 LTS per il caricatore è nel pacchetto Windows.

Da sorgente, su Linux, macOS o Windows:

```sh
python3 -m bender.studio --open
```

Lo Studio si apre su `http://127.0.0.1:8734`. Installalo dal menu del browser. Per aprire il browser Lidl direttamente dallo Studio, aggiungi `--desktop-transfer` e usa un Node.js locale. Su un server headless esporta la ricetta JSON e usa il caricatore sul computer con il browser. Su Windows puoi trascinare il file su `Invia-Ricetta-Bender.cmd`.

## Trasferimento privato

Lo Studio include **Chili con carne gourmet** per due persone, con stima di circa **510 kcal a porzione**. In alternativa usa un JSON già compilato:

```sh
python3 -m bender validate fixtures/chili-con-carne-gourmet.json
python3 -m bender upload fixtures/chili-con-carne-gourmet.json
```

Il caricatore apre un profilo browser dedicato. Accedi con lo stesso account Lidl del robot. Completa eventuali verifiche offerte dal sito, ritorna all’editor e conferma nel terminale o nello Studio. Il risultato atteso è `status: "private-publish"` con `verified: true`. La ricetta poi appare in «Le mie ricette» sullo Smart. Aprila per vedere le istruzioni CookingPilot.

- Il caricatore riprende una bozza riconoscibile. Per un tentativo con esito incerto usa `recover` o `Recupera-Collaudo.cmd` per la fixture originale. Controlla l’elenco nell’editor prima di autorizzare un singolo nuovo invio.
- Il codice 40008 indica una categoria rifiutata. Lo Studio conserva la categoria locale, e il caricatore completa la stessa bozza senza assegnarla sul sito.
- Per modificare una ricetta privata già pubblicata, l’editor Monsieur Cuisine può richiedere una foto di copertina. Il caricatore segnala le ricette omonime con modifiche e conserva la loro versione sul sito.
- In caso di indisponibilità del proxy, apri [l’editor italiano ufficiale](https://www.monsieur-cuisine.com/it/create-recipe?devices=mc-smart), seleziona MC smart, riprendi l’eventuale bozza e completa i passaggi a partire dal JSON. Usa il salvataggio privato.

## Dati e integrazione

Lo Studio usa SQLite nella directory di stato utente. Dal menu Backup puoi esportare e ripristinare ricette, categorie e preferiti. Il caricatore usa un registro SQLite separato e un profilo browser privato. Conserva il registro durante la riconciliazione di tentativi ambigui e tieni il profilo browser fuori dai backup condivisi.

[API locale](docs/api.md) · [Home Assistant](docs/home-assistant.md) · [Architettura e fonti](docs/design.md)

```sh
python3 -B -m bender.cost_guard ci
```

Il progetto ha licenza Apache-2.0. I componenti adattati da smart-recipe conservano la licenza MIT originale. Le licenze del runtime portatile sono incluse nel pacchetto. Il software funziona senza API IA, abbonamenti o servizi di importazione a pagamento.
