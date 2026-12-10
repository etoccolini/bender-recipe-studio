# API locale

Base `/api/v1`. I corpi sono in JSON. Le risposte 4xx includono un campo `error`. Il servizio ascolta su loopback. Il browser dello Studio usa la stessa origine; i client di integrazione usano un token Bearer esterno al repository. Con un reverse proxy HTTPS privato il browser usa l’utente `bender` e il token come password HTTP Basic.

| Metodo e percorso | Parametri principali | Risultato |
| --- | --- | --- |
| GET `/status` | — | Disponibilità, versione e trasferimento desktop |
| GET `/profile` | — | Programmi, temperature e lingue disponibili |
| GET `/recipes` | `q`, `category`, `favorite=1`, `page` | 30 ricette per pagina, totale e categorie |
| GET `/recipes/{id}` | — | Ricetta, categorie, preferito, versione |
| POST `/recipes` | `recipe`, `categories`, `favorite` | Record, indicazione di duplicato |
| PUT `/recipes/{id}` | Come POST più `version` | Record aggiornato o conflitto 409 |
| DELETE `/recipes/{id}` | `version` | Rimozione locale |
| GET `/recipes/{id}/export` | — | JSON Smart da consegnare al caricatore |
| POST `/import` | `kind: "text"` o `"url"`, `value` | Bozza e avvisi |
| POST `/validate` | `recipe` | Esito e avvisi |
| POST `/scale` | `recipe`, `portions` | Quantità e carichi adattati, avvisi |
| POST `/shopping` | `ids`, `includeOptional` | Voce, quantità e unità per ingrediente |
| POST `/skynet/ingredients` | `id`, `includeOptional` | `ingredienti` con `nome`, `qta` per persona, `unita`; `daVerificare` per quantità incomplete |
| GET `/backup` | — | Esportazione JSON di tutto il ricettario |
| POST `/backup/restore` | Documento di backup | Conteggi aggiunti e duplicati |
| POST `/transfers` | `id` | Avvia il browser di trasferimento sul desktop |
| GET `/transfers` | — | Fase e ricevuta dell’invio |
| POST `/transfers/continue` | `id` del trasferimento | Conferma browser e avvio del salvataggio privato |

Il Bearer autorizza le letture di stato, profilo, ricette ed esportazione, e i calcoli di validazione, porzioni e spesa. Scritture nel ricettario, ripristino, import via URL e trasferimenti sono riservati allo Studio. Il trasferimento si abilita con `--desktop-transfer`, disponibile sul loopback desktop.

Per l’integrazione locale, genera un file token privato con almeno 32 caratteri casuali. Passa `--token-file /percorso/privato` e invia l’header `Authorization: Bearer …`. Con un proxy privato e TLS, aggiungi `--origin https://<origine-privata>`; il proxy deve preservare `Host`. I browser possono installare la PWA su localhost o HTTPS. Il service worker conserva la shell statica. I dati del ricettario restano in SQLite e richiedono il servizio in esecuzione.
