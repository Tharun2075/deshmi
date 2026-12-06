# Source packs
One pack = one Python file packs/pk_<slug>.py that answers every question about one KIND of source set.

## Interface (exact)
    def match(files: list[pathlib.Path]) -> bool
        True when these source files are the kind this pack reads. Decide from CONTENT read at run time
        (columns, keys, sheet headers, GeoJSON properties, GTFS standard file names). Never by SRC id,
        never by a Test-specific file name.
    def answer(question: str, context: str, files: list[pathlib.Path]) -> dict | None
        -> {"answer": "<full sentences>", "evidence": ["SRC_x | <file>, <sheet/cell/row/feature> | <what it shows>", ...]}
        None only if the pack crashes on this question; otherwise ALWAYS answer (see Scoring).
`files` are absolute paths under data/sources (name SRC_<id>__<original>); the SRC id for evidence is the part before "__".

## Scoring facts (why this shape)
- score = 0.8*correct + 0.2*correct*evidence, LLM judge per asked element. A refusal scores 0, a wrong answer scores 0:
  there is no penalty for a best guess, so give the best-supported answer, never "not determinable" unless the question
  itself asks whether the data supports a use (trap/caveat questions: say plainly what the field really records, with the
  metadata/column as evidence).
- Answer EVERY asked element, in order, as natural full sentences, numbers as the source shows them (2 decimals unless
  the Context says otherwise; keep intermediates unrounded). No label fragments, no bare numbers, no lists of alternatives,
  no "Calculated: ... [ratio]" dumps, no tautologies.

## Rules (organiser, hard)
- Allowed: read Test questions and Test sources to design readers, calculators, regex/prompt templates.
- Not allowed in code/prompts/data: Test IDs, Case_IDs, answers, numbers copied from Test wording as defaults, SRC ids,
  lookup tables keyed on question text. Every number in an answer is computed from the files at run time; every
  parameter (year, threshold, name, column) is parsed from the question at run time.
- Generative model: optional, only the local 2B via v7/llm (<= 15 calls, <= 12k generated tokens per question). Prefer code.
- Licences: stdlib, pandas, numpy, openpyxl, odfpy, shapely, pyproj, rasterio, pyogrio/fiona, ifcopenshell, laspy (all
  permissive) if already installed in v6/.venv; nothing GPL.

## Run
    v6/.venv/bin/python packs/combine.py --packs pk_a,pk_b --out out/BET7/sub-<tag>.md
    -> answers every Test row a matching pack covers, F5 for the rest; prints per-pack covered/answered/crashed.
