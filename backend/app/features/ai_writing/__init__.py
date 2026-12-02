"""AI writing (chantier « IA pour la rédaction », docs/internal/ecommerce/chantiers/CHANTIER_IA_REDACTION.md).

Claude proposes drafts built from the shop's own data only; a human compares,
edits and accepts them field by field. Nothing here writes a public column
except :mod:`app.features.ai_writing.apply`, through the same path as a
manual edit.
"""
