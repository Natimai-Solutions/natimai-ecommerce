### Changed

- CI: the end-to-end job, which builds the storefront and back-office images,
  also runs when a pull request changes only `tsconfig.base.json`: the images
  copy it, since the shared packages they compile extend it.
