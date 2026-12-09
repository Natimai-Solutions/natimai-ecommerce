### Added

- Media library screen (back office → Content → Media library), also shown
  in the image picker of every form:
  - search in the file name and the alternative texts (every language);
  - filters by use, by upload date and « unused » (used nowhere), and sort
    by date, weight or file name;
  - pages of 60 images with « show more » and the total count (the picker
    used to show only the 120 latest images);
  - a denser grid and a detail panel: file, size, use, where the image is
    used (« used by… »), alternative texts, delete;
  - several images selected and deleted at once: those still in use are
    kept and counted.
- API: `GET /admin/media` takes `q`, `unused`, `since` and `sort` and returns
  `{ data, count }`; `GET /admin/media/{id}/uses` lists where an image is
  used; `POST /admin/media/delete` deletes several images. The refusal to
  delete an image in use carries the structured `uses` beside `usages`.

### Changed

- `GET /admin/media` returns `{ data, count }` instead of a bare list.

### Fixed

- An image used only in a product's long description, in a homepage text
  section (any language) or as the shop's logo or icon counted as used
  nowhere: it could be deleted and leave a broken image. These places now
  count as uses.
