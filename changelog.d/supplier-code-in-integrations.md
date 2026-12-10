### Changed

- Back end, internal reorganisation of the supplier code; nothing changes for
  the shop, the back office or the API (same OpenAPI, same error codes, same
  job names):
  - the supplier adapters (registry, contract, Ingram Micro, URL feed, CSV /
    Excel reader) and the Icecat client move from `app/services/` to
    `app/features/integrations/` (`suppliers/` and `services/`);
    `app/services/` is gone;
  - the Icecat field mapping and enrichment triggers live in
    `features/integrations/services/icecat_enrichment.py`, the spec
    re-projection trigger next to the projection: the supplier sync and the AI
    writing no longer import the worker's task modules;
  - the request and the worker read a catalog file through one function
    (antivirus, row cap, column mapping, rows to products);
  - four unused supplier-sync methods of the product CRUD are removed.
