### Added

- Media library: AVIF images are accepted (some suppliers publish their
  pictures in it), re-encoded in WebP like the others.

### Fixed

- Media library: phone photos carrying extra frames (depth map, preview —
  Pillow format « MPO ») were refused as « format not accepted »; their first
  frame, the photo, is now used.
- Media library: the heights of the widths produced are computed from the
  original size, without a pixel of drift.
