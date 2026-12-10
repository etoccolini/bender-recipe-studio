"use strict";

const $ = id => document.getElementById(id);
const state = {profile: null, desktop: false, web: false, record: null, page: 1, total: 0, selected: new Map(), shopping: []};
const MODE_LABELS = {
  none: "Istruzione manuale", manualCooking: "Cottura adattata", scale: "Bilancia", turbo: "Turbo",
  roast: "Rosolatura", solidDoughKnead: "Impasto duro", softDoughKnead: "Impasto morbido",
  liquidDoughKnead: "Impasto liquido", steam: "Vapore", sousVide: "Sous-vide", slowCooking: "Cottura lenta",
  cookingEggs: "Cottura uova", precleaning: "Prelavaggio", fermentation: "Fermentazione", riceCooking: "Riso",
  foodProcessor: "Robot da cucina", puree: "Purea", smoothie: "Frullato"
};
const LOCALE_LABELS = {"it-IT": "Italiano", "en-US": "English", "de-DE": "Deutsch", "fr-FR": "Français", "cs-CZ": "Čeština", "pl-PL": "Polski"};
const PARAMETER_LABELS = {minutes: "Minuti", seconds: "Secondi", temperature: "Temperatura (°C)", speed: "Velocità",
  rotationDirection: "Rotazione", grams: "Grammi", duration: "Durata", size: "Grandezza", texture: "Consistenza"};
const PARAMETER_CHOICES = {rotationDirection: [["right", "Oraria"], ["left", "Antioraria"]],
  duration: [["short", "Breve"], ["long", "Lungo"]], size: [["small", "Piccole"], ["medium", "Medie"], ["large", "Grandi"]],
  texture: [["soft", "Morbida"], ["waxy_soft", "Barzotta"], ["hard", "Soda"]]};
const NUTRIENTS = [["calories", "kcal", "kCal"], ["protein", "Proteine (g)", "g"],
  ["carbohydrate", "Carboidrati (g)", "g"], ["fat", "Grassi (g)", "g"]];
let toastTimer;
let filterTimer;
let searchRequest = 0;
let transferTimer;

function el(tag, text, className) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(label, action, className) {
  const node = el("button", label, className);
  node.type = "button";
  node.addEventListener("click", safe(action));
  return node;
}

function safe(callback) {
  return async (...args) => {
    try {
      return await callback(...args);
    } catch (error) {
      notice(error.message || "Operazione non riuscita.", true);
    }
  };
}

function notice(message, error = false) {
  clearTimeout(toastTimer);
  $("notice").textContent = message;
  $("notice").dataset.error = error;
  $("notice").hidden = false;
  toastTimer = setTimeout(() => { $("notice").hidden = true; }, 13_000);
}

async function api(path, method = "GET", data) {
  let response;
  try {
    response = await fetch("/api/v1/" + path, {method, headers: data ? {"Content-Type": "application/json"} : {},
      body: data ? JSON.stringify(data) : undefined});
  } catch {
    throw Error("Studio non raggiungibile. Verifica che il servizio locale sia attivo.");
  }
  const result = await response.json();
  if (!response.ok) throw Error(result.error || "Richiesta non riuscita");
  return result;
}

function switchView(view) {
  for (const name of ["library", "editor", "import", "shopping"]) $(name + "-view").hidden = view !== name;
  for (const node of document.querySelectorAll("nav [data-view]")) {
    if (node.dataset.view === view) node.setAttribute("aria-current", "page");
    else node.removeAttribute("aria-current");
  }
  window.scrollTo({top: 0});
}
async function openView(view) {
  switchView(view);
  if (view === "library") await listRecipes();
  if (view === "shopping") await listShopping();
}

function setOptions(node, choices, current) {
  node.replaceChildren(...choices.map(([value, name]) => {
    const option = el("option", name);
    option.value = value;
    return option;
  }));
  node.value = String(current);
}

function field(title, value, onChange, settings = {}) {
  const label = el("label", title);
  const input = el(settings.options ? "select" : settings.rows ? "textarea" : "input");
  if (settings.options) setOptions(input, settings.options, value);
  else {
    if (settings.rows) input.rows = settings.rows;
    else input.type = settings.type || "text";
    input.value = value ?? "";
    if (settings.max) input.maxLength = settings.max;
  }
  if (settings.type === "number") {
    input.min = 0;
    input.inputMode = "numeric";
  }
  input.addEventListener("input", () => onChange(settings.type === "number" && input.value !== "" ? Number(input.value) : input.value));
  label.append(input);
  return label;
}

function edit(recipe, meta = {}) {
  state.record = {recipe: structuredClone(recipe), categories: meta.categories || [],
    favorite: meta.favorite || false, id: meta.id, version: meta.version};
  const item = state.record.recipe;
  const serving = item.servingSize;
  $("editor-heading").textContent = item.title || "Nuova ricetta";
  $("title").value = item.title;
  $("description").value = item.description || "";
  $("categories").value = state.record.categories.join(", ");
  $("favorite").checked = state.record.favorite;
  setOptions($("locale"), Object.entries(LOCALE_LABELS), item.settings.locale);
  setComplexity(item.settings.complexityId);
  $("portions").value = serving.amount;
  $("target-portions").value = serving.amount;
  $("serving-unit").value = serving.unit;
  $("prep").value = serving.preparationTime;
  $("ready").value = serving.readyInTime;
  $("delete").hidden = !state.record.id;
  const nutrients = el("div", undefined, "fields");
  for (const [name, label, unit] of NUTRIENTS) {
    nutrients.append(field(label, item.nutrients?.find(row => row.name === name)?.amount ?? "", value => {
      item.nutrients = (item.nutrients || []).filter(row => row.name !== name);
      if (value !== "") item.nutrients.push({name, amount: value, unit});
    }, {type: "number"}));
  }
  $("nutrient-fields").replaceChildren(nutrients);
  renderGroups();
  renderSteps();
  switchView("editor");
}

function setComplexity(current) {
  const values = state.profile.locales[$("locale").value];
  setOptions($("complexity"), values.map((value, index) => [value, ["Facile", "Media", "Alta"][index]]), current ?? values[0]);
}

function readEditor() {
  const record = state.record;
  const recipe = record.recipe;
  recipe.title = $("title").value.trim();
  recipe.description = $("description").value.trim();
  recipe.settings = {locale: $("locale").value, complexityId: Number($("complexity").value)};
  recipe.servingSize.amount = Number($("portions").value);
  recipe.servingSize.unit = $("serving-unit").value.trim();
  recipe.servingSize.preparationTime = Number($("prep").value);
  recipe.servingSize.readyInTime = Number($("ready").value);
  record.categories = $("categories").value.split(",").map(value => value.trim()).filter(Boolean);
  record.favorite = $("favorite").checked;
  return record;
}

function addIngredient(group) {
  group.ingredients.push({name: "", amount: "", unit: ""});
  renderGroups();
}

function renderGroups() {
  const groups = state.record.recipe.servingSize.ingredientGroups;
  $("groups").replaceChildren(...groups.map((group, groupIndex) => {
    const container = el("div", undefined, "group");
    const rows = el("div", undefined, "ingredient-rows");
    group.ingredients.forEach((ingredient, index) => {
      const row = el("div", undefined, "line-item");
      const optional = el("label", undefined, "check");
      const check = el("input");
      check.type = "checkbox";
      check.checked = ingredient.isOptional || false;
      check.addEventListener("change", () => { ingredient.isOptional = check.checked; });
      optional.append(check, "Facoltativo");
      const remove = button("−", () => { group.ingredients.splice(index, 1); renderGroups(); });
      remove.setAttribute("aria-label", "Rimuovi ingrediente");
      row.append(field("Ingrediente", ingredient.name, value => { ingredient.name = value; }, {max: 120}),
        field("Quantità", ingredient.amount, value => { ingredient.amount = value; }, {max: 40}),
        field("Unità", ingredient.unit, value => { ingredient.unit = value; }, {max: 30}), optional, remove);
      rows.append(row);
    });
    const controls = el("div", undefined, "actions");
    controls.append(button("Aggiungi ingrediente", () => addIngredient(group)));
    if (groups.length > 1) controls.append(button("Rimuovi gruppo", () => { groups.splice(groupIndex, 1); renderGroups(); }));
    container.append(field("Nome gruppo", group.name, value => { group.name = value; }, {max: 80}), rows, controls);
    return container;
  }));
}

function reorder(items, start, end, render) {
  [items[start], items[end]] = [items[end], items[start]];
  render();
}

function renderSteps() {
  const steps = state.record.recipe.servingSize.steps;
  $("steps").replaceChildren(...steps.map((step, index) => {
    const container = el("div", undefined, "step");
    const tools = el("div", undefined, "section-title");
    const actions = el("div", undefined, "actions");
    const up = button("↑", () => reorder(steps, index, index - 1, renderSteps));
    up.disabled = index === 0;
    up.setAttribute("aria-label", "Sposta passaggio in alto");
    const down = button("↓", () => reorder(steps, index, index + 1, renderSteps));
    down.disabled = index + 1 === steps.length;
    down.setAttribute("aria-label", "Sposta passaggio in basso");
    const remove = button("Rimuovi", () => { steps.splice(index, 1); renderSteps(); });
    actions.append(up, down, remove);
    tools.append(el("strong", "Passaggio " + (index + 1)), actions);
    const currentType = step.mode.type;
    const mode = field("Programma", currentType, type => {
      step.mode = {type, ...state.profile.modes[type]};
      if (type !== "roast") delete step.loadGrams;
      if (!["none", "precleaning"].includes(type)) delete step.bowlAction;
      renderSteps();
    }, {options: Object.keys(state.profile.modes).map(type => [type, MODE_LABELS[type] || type])});
    container.append(tools, field("Titolo", step.title, value => { step.title = value; }, {max: 80}), mode);
    if (["none", "scale", "turbo"].includes(currentType) || step.description) {
      container.append(field("Istruzioni", step.description, value => { step.description = value; }, {rows: 2, max: 240}));
    }
    const settings = el("div", undefined, "fields");
    for (const [key, value] of Object.entries(step.mode)) {
      if (key === "type") continue;
      const temperatureChoices = key === "temperature" ? state.profile.temperatures[currentType].map(temp => [temp, temp]) : null;
      const options = temperatureChoices || PARAMETER_CHOICES[key];
      settings.append(field(PARAMETER_LABELS[key], value, input => {
        step.mode[key] = temperatureChoices ? Number(input) : input;
      }, options ? {options} : {type: "number"}));
    }
    if (!["none", "scale"].includes(currentType)) {
      settings.append(field("Carico boccale (ml)", step.bowlMl, value => {
        if (value === "") delete step.bowlMl;
        else step.bowlMl = value;
      }, {type: "number"}));
    }
    if (currentType === "roast") {
      settings.append(field("Carico da rosolare (g)", step.loadGrams, value => {
        if (value === "") delete step.loadGrams;
        else step.loadGrams = value;
      }, {type: "number"}));
    }
    if (["none", "precleaning"].includes(currentType)) {
      settings.append(field("Gestione boccale", step.bowlAction || "", value => {
        if (value) step.bowlAction = value;
        else delete step.bowlAction;
      }, {options: [["", "—"], ["riutilizzo", "Riutilizzo"], ["risciacquo", "Risciacquo"], ["lavaggio", "Lavaggio"]]}));
    }
    if (settings.childElementCount) container.append(settings);
    return container;
  }));
}

function ingredientSummary(item) {
  const serving = item.servingSize;
  const kcal = item.nutrients?.find(row => row.name === "calories")?.amount;
  return [serving.amount + " " + serving.unit, serving.readyInTime + " min", kcal === undefined ? null : kcal + " kcal/porzione"].filter(Boolean).join(" · ");
}

async function listRecipes() {
  const revision = ++searchRequest;
  const params = new URLSearchParams({q: $("search").value, category: $("category-filter").value,
    favorite: $("favorite-filter").checked ? "1" : "0", page: state.page});
  const data = await api("recipes?" + params);
  if (revision !== searchRequest) return;
  state.total = data.total;
  const selection = $("category-filter").value;
  setOptions($("category-filter"), [["", "Tutte"], ...data.categories.map(value => [value, value])],
    data.categories.includes(selection) ? selection : "");
  $("library-status").textContent = data.total === 1 ? "1 ricetta" : data.total + " ricette";
  $("recipe-list").replaceChildren(...data.items.map(recipeCard));
  if (!data.items.length) {
    const empty = el("div", undefined, "panel");
    empty.append(el("p", params.get("q") || selection ? "Nessuna ricetta corrisponde alla ricerca." : "Il ricettario è vuoto."));
    if (!params.get("q") && !selection) empty.append(button("Apri l’esempio Chili", loadDemo));
    $("recipe-list").append(empty);
  }
  $("pagination").hidden = data.total <= 30;
  $("previous-page").disabled = state.page === 1;
  $("next-page").disabled = state.page * 30 >= data.total;
}

function recipeCard(row) {
  const card = el("article", undefined, "card");
  card.append(el("h3", row.recipe.title), el("p", ingredientSummary(row.recipe), "quiet"));
  if (row.categories.length) card.append(el("p", row.categories.join(" · "), "cats"));
  if (row.recipe.description) card.append(el("p", row.recipe.description));
  const controls = el("div", undefined, "actions");
  const favorite = button(row.favorite ? "★" : "☆", async () => {
    await api("recipes/" + row.id, "PUT", {recipe: row.recipe, categories: row.categories,
      favorite: !row.favorite, version: row.version});
    await listRecipes();
  });
  favorite.setAttribute("aria-label", row.favorite ? "Rimuovi dai preferiti" : "Aggiungi ai preferiti");
  const shop = button(state.selected.has(row.id) ? "✓ Spesa" : "+ Spesa", () => {
    if (state.selected.has(row.id)) state.selected.delete(row.id);
    else state.selected.set(row.id, row.recipe.title);
    shop.textContent = state.selected.has(row.id) ? "✓ Spesa" : "+ Spesa";
    updateShoppingCount();
  });
  controls.append(button("Apri", async () => {
    const latest = await api("recipes/" + row.id);
    edit(latest.recipe, latest);
  }), favorite, shop);
  card.append(controls);
  return card;
}

function updateShoppingCount() {
  $("shopping-count").hidden = state.selected.size === 0;
  $("shopping-count").textContent = state.selected.size;
}

async function listShopping() {
  $("shopping-recipes").replaceChildren(...Array.from(state.selected, ([id, title]) =>
    button(title + " ×", async () => { state.selected.delete(id); updateShoppingCount(); await listShopping(); })));
  const ids = [...state.selected.keys()];
  state.shopping = ids.length ? (await api("shopping", "POST", {ids, includeOptional: $("include-optional").checked})).items : [];
  $("shopping-list").replaceChildren(...state.shopping.map(item => el("li", [item.amount, item.unit, item.name].filter(Boolean).join(" "))));
  if (!state.shopping.length) $("shopping-list").append(el("li", "Aggiungi ricette alla spesa dal ricettario."));
  $("copy-shopping").disabled = $("download-shopping").disabled = !state.shopping.length;
}

function shoppingText() {
  return state.shopping.map(item => [item.amount, item.unit, item.name].filter(Boolean).join(" ")).join("\n") + "\n";
}

function download(name, body, mime) {
  const url = URL.createObjectURL(new Blob([body], {type: mime}));
  const link = el("a");
  link.href = url;
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
function downloadJson(name, data) {
  download(name, JSON.stringify(data, null, 2) + "\n", "application/json");
}

async function save() {
  const {id, version, recipe, categories, favorite} = readEditor();
  const data = id ? await api("recipes/" + id, "PUT", {recipe, categories, favorite, version}) :
    await api("recipes", "POST", {recipe, categories, favorite});
  edit(data.record.recipe, data.record);
  notice(data.duplicate ? "La ricetta era già nel ricettario." : "Ricetta salvata.");
  return data.record;
}

async function exportRecipe() {
  const recipe = readEditor().recipe;
  await api("validate", "POST", {recipe});
  const slug = recipe.title.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
  downloadJson((slug || "ricetta") + ".json", recipe);
}

async function loadDemo() {
  const response = await fetch("/demo.json");
  if (!response.ok) throw Error("Esempio non disponibile.");
  edit(await response.json(), {categories: ["Secondi"]});
}

async function loadImport(kind, value) {
  const result = await api("import", "POST", {kind, value});
  edit(result.recipe);
  if (result.warnings.length) notice(result.warnings.join("\n"));
}

function newRecipe() {
  edit({title: "", description: "", settings: {locale: "it-IT", complexityId: 109},
    servingSize: {amount: 2, unit: "porzioni", preparationTime: 10, readyInTime: 30,
      ingredientGroups: [{name: "Ingredienti", ingredients: [{name: "", amount: "", unit: ""}]}],
      steps: [{title: "", description: "", mode: {type: "none"}}]}});
}

async function updateTransfer() {
  const transfer = await api("transfers");
  const labels = {opening: "Apro il browser.", login: state.web ?
    "Apri il browser Lidl privato, accedi e torna all’editor ufficiale; poi torna a questa scheda per confermare." :
    "Accedi a Lidl nel browser aperto e torna all’editor ufficiale.",
    sending: "Carico e rileggo la ricetta privata.", complete: "Ricetta privata verificata nell’account.",
    cancelling: "Chiudo il browser senza inviare.", cancelled: "Invio annullato."};
  $("transfer-status").textContent = transfer.error || labels[transfer.phase] || "";
  $("continue-transfer").hidden = transfer.phase !== "login";
  $("continue-transfer").dataset.transferId = transfer.id || "";
  $("cancel-transfer").hidden = transfer.phase !== "login";
  $("cancel-transfer").dataset.transferId = transfer.id || "";
  const browser = $("open-vendor-browser");
  browser.hidden = !(state.web && transfer.phase === "login" && transfer.browserPath);
  if (!browser.hidden && transfer.browserPath.startsWith("/browser/vnc.html#")) browser.href = transfer.browserPath;
  if (["opening", "login", "sending", "cancelling"].includes(transfer.phase)) {
    transferTimer = setTimeout(safe(updateTransfer), 1300);
  }
}

async function startTransfer() {
  $("transfer-dialog").showModal();
  if (!state.desktop && !state.web) {
    $("transfer-status").textContent = "Esporta il JSON e aprilo con il caricatore locale sul computer dove accedi a Lidl.";
    return;
  }
  try {
    const active = await api("transfers");
    if (["opening", "login", "sending", "cancelling"].includes(active.phase)) {
      clearTimeout(transferTimer);
      await updateTransfer();
      return;
    }
    const record = await save();
    await api("transfers", "POST", {id: record.id});
    clearTimeout(transferTimer);
    await updateTransfer();
  } catch (error) {
    $("transfer-status").textContent = error.message;
  }
}

function listen(id, action, event = "click") {
  $(id).addEventListener(event, safe(action));
}

async function initialize() {
  const [profile, status] = await Promise.all([api("profile"), api("status")]);
  state.profile = profile;
  state.desktop = status.desktopTransfer === true;
  state.web = status.webTransfer === true;
  $("transfer-hint").hidden = state.desktop || state.web;
  for (const node of document.querySelectorAll("[data-view]")) node.addEventListener("click", safe(() => openView(node.dataset.view)));

  listen("new-recipe", newRecipe);
  listen("locale", () => setComplexity(), "change");
  listen("title", () => { $("editor-heading").textContent = $("title").value.trim() || "Nuova ricetta"; }, "input");
  listen("editor", event => { event.preventDefault(); return save(); }, "submit");
  listen("save", save);
  listen("export", exportRecipe);
  listen("transfer-export", exportRecipe);
  listen("transfer", startTransfer);
  listen("continue-transfer", async () => {
    await api("transfers/continue", "POST", {id: $("continue-transfer").dataset.transferId});
    clearTimeout(transferTimer);
    await updateTransfer();
  });
  listen("cancel-transfer", async () => {
    await api("transfers/cancel", "POST", {id: $("cancel-transfer").dataset.transferId});
    clearTimeout(transferTimer);
    await updateTransfer();
  });
  listen("validate", async () => {
    const {warnings} = await api("validate", "POST", {recipe: readEditor().recipe});
    notice(warnings.length ? warnings.join("\n") : "Ricetta valida per Monsieur Cuisine Smart.");
  });
  listen("delete", async () => {
    const {id, version} = state.record;
    if (!confirm("Eliminare questa ricetta dal ricettario locale?")) return;
    await api("recipes/" + id, "DELETE", {version});
    state.selected.delete(id);
    updateShoppingCount();
    await openView("library");
  });
  listen("scale", async () => {
    const record = readEditor();
    const result = await api("scale", "POST", {recipe: record.recipe, portions: Number($("target-portions").value)});
    edit(result.recipe, record);
    notice(result.warnings.length ? result.warnings.join("\n") : "Quantità e carichi aggiornati.");
  });
  listen("add-group", () => {
    state.record.recipe.servingSize.ingredientGroups.push({name: "", ingredients: [{name: "", amount: "", unit: ""}]});
    renderGroups();
  });
  listen("add-step", () => {
    state.record.recipe.servingSize.steps.push({title: "", description: "", mode: {type: "none"}});
    renderSteps();
  });
  listen("search", () => {
    clearTimeout(filterTimer);
    state.page = 1;
    filterTimer = setTimeout(safe(listRecipes), 200);
  }, "input");
  for (const filter of ["category-filter", "favorite-filter"]) listen(filter, () => { state.page = 1; return listRecipes(); }, "change");
  listen("previous-page", () => { state.page--; return listRecipes(); });
  listen("next-page", () => { state.page++; return listRecipes(); });
  listen("import-kind", () => {
    const url = $("import-kind").value === "url";
    $("import-text-label").hidden = url;
    $("import-url-label").hidden = !url;
  }, "change");
  listen("import-submit", () => loadImport($("import-kind").value, $($("import-kind").value === "url" ? "import-url" : "import-text").value));
  listen("import-demo", loadDemo);
  listen("import-file", () => $("recipe-file").click());
  listen("recipe-file", async () => {
    const file = $("recipe-file").files[0];
    if (file) await loadImport("text", await file.text());
    $("recipe-file").value = "";
  }, "change");
  listen("include-optional", listShopping, "change");
  listen("copy-shopping", async () => { await navigator.clipboard.writeText(shoppingText()); notice("Lista della spesa copiata."); });
  listen("download-shopping", () => download("bender-lista-spesa.txt", shoppingText(), "text/plain"));
  listen("backup-button", () => $("backup-dialog").showModal());
  listen("backup-download", async () => downloadJson("bender-backup.json", await api("backup")));
  listen("backup-restore", () => $("backup-file").click());
  listen("backup-file", async () => {
    const file = $("backup-file").files[0];
    if (!file) return;
    if (file.size > 16 * 1024 * 1024) throw Error("Il backup supera 16 MiB.");
    const result = await api("backup/restore", "POST", JSON.parse(await file.text()));
    $("backup-file").value = "";
    $("backup-dialog").close();
    await openView("library");
    notice(`Ripristinate ${result.created} ricette. Presenti già ${result.duplicates}.`);
  }, "change");
  await listRecipes();
}

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(() => {});
safe(initialize)();
