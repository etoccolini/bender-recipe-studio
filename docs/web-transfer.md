# Invio web sperimentale, senza Windows

La modalità opt-in riusa il compilatore e il caricatore privato già presenti. Un browser Chromium normale, con sandbox attiva, gira in un display TigerVNC temporaneo. noVNC consente di usare il browser dal telefono, su una seconda scheda della stessa origine HTTPS privata. L'utente verifica la barra degli indirizzi ed effettua personalmente login e verifiche Lidl. Non inviare password Lidl allo Studio, non registrare traffico RFB e non disabilitare le protezioni del sito.

**Stato:** implementazione candidata. Non attivare in produzione prima di collaudare isolamento, proxy, autenticazione WebSocket, pacchetti e trasferimento privato reale.

## Requisiti di staging

- Solo pacchetti di sistema liberi: nginx con auth_request, novnc, tigervnc-standalone-server, websockify, x11-utils, xauth. Chromium e Node.js già richiesti dal caricatore. Nessun servizio a pagamento. Controllare le versioni e disponibilità dei comandi; non aggiungere repository o dipendenze a consumo.
- Linux, servizio dedicato **non root**, HOME e stato privati, senza accesso a file/chiavi/SSH/Codex dell'utente workspace. Conservare e migrare SQLite e registro uploads previa copia verificata; non copiare il profilo browser precedente senza valutazione. Vietare accesso al resto della macchina (filesystem e sessioni), niente shell/terminali/window manager sul display. Non usare --no-sandbox, Xvfb -ac o porte VNC/CDP pubbliche. Lasciare la sandbox Chromium funzionante.
- Directory runtime assoluta /run/bender-web di proprietà utente e gruppo gateway dedicati, modo 0750. Solo il worker nginx deve far parte del gruppo (nessun altro utente non fidato). Il display :97 deve essere libero. Niente porte TCP VNC o WebSocket: RFB privato 0600, socket gateway 0660; processi creati e chiusi per ogni invio.
- Il proxy HTTP deve rimanere su loopback, dietro l'origine Tailscale HTTPS privata già esistente. NON usare Funnel, bind pubblici o modifiche globali alle ACL. Non attivare la route finché i test di accesso non sono passati.
- Studio resta su loopback e richiede il token corrente tramite file 0600. Aggiungere solo in staging: --web-transfer-dir /run/bender-web oltre a --origin, --token-file e --state-dir esistenti. Non combinare con --desktop-transfer.
- Fornire le regole del file web-gateway.nginx.example adattate alla porta reale, origine e path noVNC installato. Validare nginx -t e verificare che la richiesta di autorizzazione preservi Host e Authorization; nessun header Authorization/Cookie deve arrivare a websockify. Tutti gli asset noVNC e l'upgrade WebSocket devono essere autenticati. Il browser deve mantenere la normale autenticazione Basic anche nell'upgrade; se non funziona, correggere e testare, non rimuovere il gate.
- Runtime con KillMode=control-group, limiti misurati su CPU/RAM, riavvio controllato e timeout. Un solo trasferimento. La finestra di login dura massimo 10 minuti; la connessione noVNC viene chiusa prima delle scritture verso Lidl. Il registro esistente impedisce reinvii ambigui e sovrascritture implicite.

## Collaudo prima della produzione

1. python3 -B -m bender.cost_guard ci; node --check bender/static/app.js; node --check bender/browser.mjs. Verificare anche la modalità desktop e il server senza il flag.
2. Avviare un'istanza staging con stato separato e proxy privato. Verificare che anonimi, token Bearer HA, origini WebSocket diverse, accessi fuori dalla fase login e accessi diretti al socket non autorizzato siano negati. Verificare che non esistano listener TCP VNC/CDP/WS. Verificare che si chiudano socket e processi a fine login, su annullamento, errore e timeout.
3. Dal Pixel aprire Studio, importare JSON, salvare, premere Invia a Bender. Aprire il browser Lidl privato. Verificare indirizzo ufficiale, login (eventuale MFA/CAPTCHA manuale) e ritorno all'editor. Tornare allo Studio e confermare una sola volta. Se il sito blocca il browser, fermarsi; nessun aggiramento.
4. Verificare ricevuta private-publish e verified true, assenza di doppioni, nessuna pubblicazione pubblica; controllare la ricetta dal dispositivo fisico. Un esito remoto incerto richiede riconciliazione, non retry ciechi. In caso di problemi usare l'editor ufficiale da browser.
5. Confrontare tempi/risorse del server e regressioni. Solo dopo autorizzazione per il proxy e test positivi effettuare il passaggio dal servizio corrente, preservando il backup dello stato e l'unità precedente. Rollback: ripristinare servizio e proxy precedenti, disattivare la route browser, non cancellare il registro degli upload né ricette Lidl.

Riferimenti: documentazione noVNC embedding e proxy nginx; manuale Debian Xtigervnc e websockify. Il codice non introduce dipendenze Python o Node da registry né costi ricorrenti.
