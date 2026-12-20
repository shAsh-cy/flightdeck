# ADR 0014: the judge writes its own file format, and unparseable answers are not labels

Date: 2026-12-20. Status: accepted.

## Context

E7 compares the owner's labels with a model judge's. Owner labels are exported from the UI's labelling view as a JSON list of `{"trajectory_id", "label", "note"}`, and `judge-agreement` read the judge's labels in that same format. A judge run writes labels for every trajectory of the labelling set. If its output had the owner's format, passing it as the owner's file by mistake would compute a kappa against labels nobody gave, and `label-export` or the UI import would turn model output into owner labels. Separately, a local model does not always answer with one word, and a judge that maps "The agent passed." to `pass` makes the parser part of the judge.

## Decision

- The judge writes a judge file: a JSON object with `kind` `flightdeck-judge-labels`, the settings that decide its answers (prompt id and hash, provider, model, temperature, seed, token bound, `extra_body`, corpus, label values) and one entry per trajectory with a status of `labelled`, `unparseable` or `error`.
- The owner-label reader refuses a file whose `kind` is the judge's, with a message naming `--judge`; `judge-agreement --judge` accepts only a judge file. The UI's import accepts only a list, so it rejects a judge file too.
- An answer is a label only if, after trimming whitespace, lower-casing and dropping one trailing full stop, it is exactly a label value. Other answers are `unparseable`, stored with the raw text, left out of kappa and counted in its output. HTTP errors are `error` entries and are asked again on `--resume`; `unparseable` ones are not, since the request is deterministic.

## Consequences

- An owner file and a judge file cannot be swapped without an error, in either direction.
- A judge from outside Flightdeck must be wrapped in the judge file format to be compared.
- Kappa is computed over the trajectories the judge labelled; a judge that often fails to answer shows a high `judge_unparseable` count beside its kappa instead of a kappa that silently includes guesses.

## Rejected

- Keeping one format for both and relying on file names: a renamed file passes.
- Searching the answer for a label word: "not a pass" contains `pass`.
- Counting unparseable answers as `fail`: it mixes the parser's failures into the judge's agreement.
