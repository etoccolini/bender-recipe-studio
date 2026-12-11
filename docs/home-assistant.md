# Monsieur Cuisine Smart — Home Assistant integration

## Direct private recipe delivery (experimental)

The Home Assistant extension sends recipes directly to the **Lidl SilverCrest Monsieur Cuisine Smart** account using the existing authenticated cloud client, without a separate desktop browser upload for this workflow. After the appliance synchronizes its account, the private recipe is expected under My Recipes / Le mie ricette. It does not remotely start cooking.

This extension is based on [MrVain74/ha-monsieur-cuisine v0.4.13](https://github.com/MrVain74/ha-monsieur-cuisine/tree/v0.4.13) (MIT license). The original project already provides recipe import; our extension adds Italian locale support, corrected complexity mapping for Italian recipes, safe account selection and a second action to attach a JPEG and publish privately. It is an independent community modification, not endorsed by Lidl, SilverCrest or Tecpal.

**Status:** the local implementation was tested on 11 December 2026: a recipe with guided cooking steps, including reverse rotation, was created and the cloud API read-back confirmed `private-publish`, `it-IT` and an attached cover. Physical appliance synchronization was not independently checked. The public installer is reconstructed from the tested local modifications and has not yet been validated on a fresh Home Assistant installation. It is not a standalone HACS integration.

### Installation preview

Install the upstream integration at version 0.4.13 and configure your own account normally. Download [the extension installer](../integrations/home-assistant/install_monsieur_cuisine_it.py) and run it on the Home Assistant host:

```sh
python3 install_monsieur_cuisine_it.py
python3 install_monsieur_cuisine_it.py --apply
ha core check
```

The first command only checks source anchors and Python syntax. The second backs up and modifies the integration. Restart Home Assistant only after a successful configuration check. An upstream update may overwrite the extension; do not apply this installer to other versions without reviewing the changes. Roll back by restoring the four original files from the printed backup, deleting `bender_cover.py`, checking configuration and restarting.

### Example: send a recipe

In Developer Tools / Actions, preview a schema.org Recipe (or use the upstream URL import):

```yaml
action: monsieur_cuisine.send_recipe
data:
  dry_run: true
  recipe:
    "@type": Recipe
    name: Chickpea and spinach curry
    recipeYield: "1"
    recipeIngredient:
      - 240 g drained chickpeas
      - 150 g frozen spinach
      - 150 g tomato passata
      - 50 ml water
    recipeInstructions:
      - Add spinach, passata and water to the mixing bowl.
      - "Cook: 10 Min./100 °C/Stufe 1/Linkslauf."
      - Add rinsed chickpeas.
      - "Cook: 6 Min./100 °C/Stufe 1/Linkslauf."
```

Review the converted steps (the upstream parser recognizes German program notation such as `Stufe` and `Linkslauf`). Change `dry_run` to false to create the account draft. Record the returned recipe ID.

### Example: publish privately with a cover

Put a JPEG that you have permission to use in `/config/bender_covers/` (create the directory if needed). The current extension marks covers as AI-generated, so use an AI-generated image. Replace the sample ID with the ID returned by the draft action.

```yaml
action: monsieur_cuisine.publish_with_cover
data:
  recipe_id: 12345678
  cover_file: example.jpg
  dry_run: true
```

Alternatively use `cover_base64` instead of `cover_file` (maximum decoded size 5 MiB). Set `dry_run: false` after reviewing the recipe. A successful response should report `status: private-publish`, `language: it-IT`, `has_cover: true`, `verified: true`. The current extension deliberately uses the two-stage draft-and-cover workflow rather than exposing direct publication without a validated cover.

### Security and limitations

- Use an authenticated Home Assistant instance and your own Monsieur Cuisine account; never publish tokens, session cookies, recipe IDs from personal accounts, or actual configurations.
- Images go to the vendor's signed cloud storage URL; recipes are cloud-synchronized, not sent directly over the local network.
- The API is unofficial and subject to change. The cover uploader uses private client methods; validate on a test recipe and check for existing drafts before retrying uncertain results.
- The cover operation currently targets Italian recipes only. Other locales, models and fresh installs need further testing.
- No remote activation of heating or blades is implemented.

---

## Collegare Home Assistant allo Studio (API locale)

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
