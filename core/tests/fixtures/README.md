# Golden files

Answers the Python core gave, recorded before it was removed (the generators
ran it through `uv run --project backend`; see the git history before the
core's 0.4 switch). The Rust unit tests compare against them:

| File | Test |
| --- | --- |
| `parser_golden.json` | `matching::parser`: release names under several variant profiles |
| `ingest_golden.json` | `ingest::contract`: release source payload validation |
| `markdown_golden.json` | `markdown`: the renderer |
| `imports_golden.json` | `imports`: CSV, dates and points as Python's `csv`, `datetime` and `Decimal` read them |

They are the regression record now. Change an entry only for a deliberate
change of behaviour, and say so in the commit.
