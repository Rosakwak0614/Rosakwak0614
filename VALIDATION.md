# Validation performed

Checked on 17 December 2026 for the three-project publication package:

- Five classifier unit tests passed for schema semantics, confidence types, topic constraints, removed staff mappings and automated-message collapsing.
- The synthetic conversation dry-run completed without external API calls.
- Included Python source and notebook code cells were checked for Python syntax; IPython magic is excluded from plain Python parsing.
- All local Markdown links resolve within this package.
- Saved notebook outputs and execution counts are empty.
- No original credential JSON, customer conversation corpus, private staff mappings or employer documents are included.

Not performed: full geographic-data notebook execution, database integration tests, live LLM classification, model training/backtesting, or reproduction of the original research results. Dependency lists are based on imports and are not tested lockfiles.

- Student numbers and university login identifiers were removed from the urban notebook; public cell IDs were regenerated.
