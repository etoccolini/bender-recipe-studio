# Architettura

Bender Recipe Studio separa tre flussi.

- Lo Studio salva ricette e revisioni in SQLite e offre una PWA senza servizi esterni obbligatori. Le API locali permettono lettura, convalida, porzioni e lista della spesa. Gli import da testo o schema.org Recipe creano passaggi manuali perché i parametri del robot richiedono una scelta esplicita.
- Il compilatore convalida il modello Smart, copia il JSON senza riscrivere il risultato gastronomico e converte i programmi nel payload CookingPilot. La scalatura adegua quantità e carichi indicati. Tempi, temperature e istruzioni testuali richiedono revisione se il cambio di porzioni li rende inadeguati.
- Il caricatore apre un profilo browser dedicato e usa la sessione Lidl dopo accesso interattivo. La pipe resta locale. Il salvataggio usa bozza, dettagli, stato privato e rilettura. Il registro SQLite impedisce più invii impliciti per un errore ambiguo. Il software non avvia il robot.

Il limite dichiarato del boccale è 3 litri. I passaggi riportano anche il limite di carico della rosolatura, il tempo dei programmi, le velocità oraria e antioraria e le temperature del modello. Verifica gli accessori, il tipo di alimento e la tacca reale del boccale. Le indicazioni di lavaggio, risciacquo e riuso del boccale possono essere scritte come passaggi manuali; il prelavaggio ha un programma dedicato.

## Fonti e licenze

- [smart-recipe, MIT](https://github.com/gerkensm/smart-recipe/tree/919b5463643e06a9c6af2d2a8fb252ea2262a63d) per cataloghi, schema strutturato, programmi, limiti e mapping. L’autenticazione di Bender usa il browser normale, e il programma impiega solo le relative protezioni.
- [Unofficial Monsieur Cuisine MCP, Apache-2.0](https://github.com/pgreda/Unofficial-Monsieur-Cuisine-MCP/tree/ed774f18b967ee89177f914b28f4e89f6e0627f1) per il flusso di creazione, modifica della bozza, visibilità privata, categorie e rilettura.
- [Specifiche Monsieur Cuisine Smart](https://www.lidl.com.mt/p/silvercrest-multi-functional-food-processor-monsieur-cuisine-smart/p11082978) e [manuale del modello](https://m.media-amazon.com/images/I/C1uknPU2P0L.pdf) per capacità e programmi.
- [USDA FoodData Central](https://fdc.nal.usda.gov/food-details/174030/nutrients) e [soglia di sicurezza USDA](https://ask.fsis.usda.gov/article/Is-it-dangerous-to-eat-raw-or-undercooked-ground-beef) per la fixture del Chili. Le 510 kcal per persona sono una stima per manzo al 10% di grassi e fagioli cotti scolati, senza contorno. Variano secondo gli ingredienti effettivi.

Il formato del primo esempio è disponibile in `fixtures/`. Lo Studio include una variante del Chili con valori nutrizionali compilati, modificabili nell’editor.
