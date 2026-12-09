### Fixed

- Back office: the short confirmations of the AI help (text accepted,
  translation queued, proposal rejected, batch sent…) and of the dashboard
  never appeared: the Quasar Notify plugin was not loaded. A test now checks
  that every Quasar plugin the code calls is loaded.
- Storefront catalogue: the category shown, when it has sub-categories, was
  drawn as a « back » chip (‹ Réseau) that led to the same page. It is now
  shown selected; only its parents keep the ‹ that goes back up.
