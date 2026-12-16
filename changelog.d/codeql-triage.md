### Security

- Local file storage: a key always resolves under the storage root, symbolic
  links included.
- Payment webhooks: an unknown provider gets a fixed message; the reason stays
  in the log.
- Logs: the text format writes a message's line breaks as `\n`, like the JSON
  format, so a value cannot forge a log line.

### Changed

- CodeQL reads `.github/codeql/codeql-config.yml`: test code is not analysed,
  and `py/log-injection` and `py/cyclic-import` are left out (the reasons are
  in the file).
- AI writing: the types the content types exchange with the pipeline
  (`Issue`, `TranslationSource`) live in a leaf module, `contracts.py`.
- Groups: a group no longer loads its members and its rules with it (nothing
  read them).

### Fixed

- An infected attachment whose file cannot be deleted is logged instead of
  being passed over in silence.
- Code scanning notes: statements without effect, unused or misnamed
  constants, needless lambdas and `del`, a `== None` test, a star import.
