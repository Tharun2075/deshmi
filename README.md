# Dëshmi

Evidence-first question answering over municipal source files: transit feeds, building registers, tree inventories, land-cover rasters, utility workbooks, BIM models and more. Every answer carries evidence lines that point to the file, record, cell or feature it was computed from, and a question the files cannot support gets no answer instead of a guess.

This repository holds the rule-safe "GEN4" build that Team Dëshmi (Dr. Tharun Reddy Kandukuri and Niteesh Kumar Reddy) entered in the **GenAI for Good Challenge: Cities Edition** (IEEE HT x UNDP, hosted on Zindi). It is released under the Apache License 2.0.

## What is in it

| path | what it does |
|---|---|
| `packs/` | 14 source packs (`pk_w*.py`) plus shared readers (`lib_ops.py` operation vocabulary, `lib_schema.py` concept-based header binding, `lib_time.py` time units). Each pack has `match(files)` and `answer(question, context, files)`; see `packs/INTERFACE.md`. Packs make **no model calls**: parsing and arithmetic are deterministic. |
| `packs/combine.py` | Runs the packs over every question in order. A pack answer ships only with at least one evidence line and no unbound-column marker; otherwise the next pack, or the base answer, is used. |
| `tools/merge_base.py` | Merges two base-answer files (model pipeline output) into one base file. |
| `tools/finalize.py` | Strips internal file-id prefixes from answer text (evidence lines keep them). |
| `tools/check_final.sh` | Final gate: official-format validator plus a scan for unbound-column markers. |
| `harness/validate_submission.py` | Checks a submission file against the official structure and Test IDs. |
| `harness/deshmi/generate.py`, `budget.py` | The model loader (one open model of at most 3B parameters, greedy, seeded) and the per-question budget guard (15 calls, 12,000 generated tokens). |
| `tests/` | 388 tests on **synthetic** data made by `tests/gen_synth.py` (invented records, headers renamed in other languages, reworded questions). No contest data is needed. |
| `docs/REVIEWER-NOTE.md` | How the entry was built, the rules it follows, per-pack notes and the generality results. |

## Model

- Generative model: [`openbmb/MiniCPM5-2B`](https://huggingface.co/openbmb/MiniCPM5-2B), about 2.52B parameters, BF16, licence **Apache-2.0**.
- Pinned to Hugging Face commit `42433e90dad95123ab87729fd7011e7110629556` (`REVISIONS` in `harness/deshmi/generate.py`).
- The model weights are not included; `generate.py` downloads them at run time.
- The packs in this repository use no model at all. The model is used only by the base-answer pipeline that produces the fallback answers `combine.py` starts from.

## Contest data is not included

The challenge data (Test/Train questions, `SourceManifest.csv`, source files) is **not** in this repository and must not be added to it. Download it from the competition page on Zindi (GenAI for Good Challenge) after accepting its rules, and unpack it into `./data/` (ignored by git):

```
data/Test.csv
data/Train.csv
data/SampleSubmission.md
data/SourceManifest.csv
data/sources/...
```

## How to run

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt

# 1. tests (no contest data needed)
python -m pytest -q tests

# 2. synthetic generality run (no contest data needed)
python tests/run_gen.py --help

# 3. full build (needs ./data and a base-answer file from the model pipeline)
python packs/combine.py \
  --packs pk_w1a,pk_w1b,pk_w2a,pk_w2b,pk_w3a,pk_w3b,pk_w4a,pk_w4b,pk_w5a,pk_w5b,pk_w6a,pk_w6b,pk_w7a,pk_w7b \
  --base base.md --out sub.md --trace trace.jsonl
python -I tools/finalize.py sub.md sub-final.md
bash tools/check_final.sh sub-final.md
```

`combine.py` resolves `data/` relative to the repository root (the parent of `packs/`).

## Licence

Apache License 2.0, see `LICENSE` and `NOTICE`. Third-party packages, model weights and contest data keep their own licences.
