### Changed

- AI writing: the shop's instructions for a draft (« Consignes ») are now
  followed. The model reads them as the shop's own guidance, placed last before
  the ask, and they take precedence over the default outline, tone and
  emphasis. What they state about the product (a list of compatible operating
  systems, a use, a warranty) counts as a fact: the model may cite it (`C1`),
  the checker no longer blocks a compatibility or a number that comes from
  them, and a « missing information » note the instructions or the facts typed
  for the request already answer is dropped. Prices, stock, delivery and
  contact details stay forbidden.
- AI writing: product, brand, « Notre sélection » and the shop's other texts
  are written for the customer reading the online store: persuasive, every
  benefit backed by a fact, about the product rather than the manufacturer
  (Icecat company blurbs and brand history stay out), with notes for the shop
  kept in « Informations manquantes », never in the texts. Prompts reworded
  without capitals or « DATA » warnings on the shop's own input; supplier,
  Icecat and website texts are still treated as data. Prompt versions bumped.
- AI review: « Régénérer » starts from the instructions and the facts the
  draft was written with (they were silently dropped), and offers a « Faits à
  ajouter » box next to the missing information; the AI journal keeps the
  facts too. The instructions field says what it does.

### Added

- AI evaluation set: cases with the shop's instructions (an OS list given in
  them, an Icecat text opening on a company blurb, instructions asking for a
  price) and per-case expectations in `scripts/ai_eval.py`.
