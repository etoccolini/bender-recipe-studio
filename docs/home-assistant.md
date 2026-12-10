# Collegare Home Assistant (Skynet)

Le operazioni locali disponibili sono lettura delle ricette, calcolo delle porzioni e preparazione della lista della spesa. L’account Lidl e il caricatore restano sul desktop. Home Assistant non riceve sessioni, cookie o password del robot.

1. Avvia Studio con `--token-file` e usa una route HTTPS privata raggiungibile da Home Assistant, configurata con `--origin`. La password condivisa resta fuori dal repository. Prova `GET /api/v1/status` con Bearer dal contesto Home Assistant.
2. Collega l’azione HTTP `POST /api/v1/skynet/ingredients` al ricettario e passa l’ID della ricetta. La risposta contiene le quantità **per persona**, come richiesto da uno script che moltiplica per i commensali. Per una lista senza moltiplicazione usa `POST /api/v1/shopping`.
3. Lancia l’azione della spesa con un comando esplicito, dopo aver verificato il numero di porzioni nell’interfaccia. La risposta `daVerificare` contiene ingredienti senza una quantità numerica. Aggiungili a parte se utili.

Esempio per il comando HTTP, da aggiungere a un’installazione autorizzata seguendo il flusso di gestione YAML esistente:

```yaml
rest_command:
  bender_studio_ingredienti:
    url: !secret bender_studio_ingredients_url
    method: POST
    headers:
      authorization: !secret bender_studio_authorization
    content_type: application/json
    payload: '{{ {"id": recipe_id} | to_json }}'
    timeout: 10
```

`bender_studio_ingredients_url` è l’URL privato completo di `/api/v1/skynet/ingredients`. `bender_studio_authorization` contiene `Bearer` seguito dal token. Usa `response_variable` nell’azione Home Assistant e controlla che `status == 200` prima di passare `content.ingredienti` allo script di spesa già esistente. In alternativa l’API può essere consultata da un assistente locale con gli stessi permessi.

Ripristino con rimozione del comando HTTP aggiunto e della sola route privata dedicata. Consuma l’API su richiesta e conserva il controllo del robot sul dispositivo fisico.

[RESTful Command](https://www.home-assistant.io/integrations/rest_command/) · [Liste attività](https://www.home-assistant.io/integrations/todo/)
