# Reviewer note: GEN4 entry (source packs over a lab-rebuilt base)

## 1. Rules this code follows (verbatim)

Thread 35998, host answer (daniil_zindi, 2026-11-13), point 1:
> "1. Tools and prompts. You may inspect Test sources and questions to build reusable readers, calculators, retrieval tools and prompts. Your pipeline must derive answers from the sources. Hard-coded answers, Test ID lookups and training or model adaptation on Test material are prohibited."

Same answer, point 2:
> "Non-generative OCR, parsing and indexing are outside the model budget. If a question uses output from your declared generative model, count the full preprocessing call and its generated tokens against that question’s 15-call and 12,000-token limits."

Thread 36722, host answer (2026-12-01):
> "Hi, yes, this is allowed. You may inspect Test question wording to build reusable calculators, but please consider whether they will also work with new questions and datasets. Results must be calculated from the source data, without hard-coded answers, Test ID lookups, or training models on Test materials."

Thread 36088, host answer (2026-11-17):
> "For code review, fresh cases may use different records or datasets, so please make your solution work with new inputs and avoid hard-coding Test IDs or answers."

Competition rules page:
> "To process test materials and produce answers, you may use one generative model with no more than 3 billion parameters, with a maximum of 15 model calls and 12,000 generated tokens per question, including thinking, retries and self-checks."
> "Other tools for retrieval, OCR, embeddings, reranking, spatial analysis and calculations are permitted, provided they do not invoke additional generative models."
> "Test sources are inference-only. OCR, parsing, indexing, retrieval, spatial analysis and calculations are permitted without training or adapting models on Test materials."
> "Organisers may run the submitted solution on fresh cases to verify execution and compliance. A lower accuracy on fresh cases alone is not grounds for disqualification."

## 2. Architecture

The GEN4 entry is `frozen/GEN4-cand-e4da360f/sub-final.md` (sha256 e4da360f45aa4b399813819933194a6c34e06fb4b22419f72776d093ddccd528, 600 rows). It is built in four steps.

| step | code | input | output |
|---|---|---|---|
| 1. base model answers | `v7/` (ftC run) and `v6/` (F2b and F4 runs), then `out/F4-drop/build_f5.py` | Test sources | `v7/out/ft-test-submission.md` and a file historically named "F5" |
| 2. merge | `frozen/U4-0.9494-ce7f8a5a/merge_base.py` | the two files of step 1 | the base file (GEN4: `base-lab.md`) |
| 3. packs | `packs/combine.py` over 14 packs | base file + sources | `sub.md` |
| 4. finalize + gate | `frozen/U4-0.9494-ce7f8a5a/finalize.py`, then `check_final.sh` | `sub.md` | `sub-final.md` |

### 2.1 The base chain (true names)

The file historically named "F5" (`out/F5/submission-F5.md`) is misnamed. It is the output of `out/F4-drop/build_f5.py`, not of an F5 model run. There was no F5 run in the shipped base.
What that file holds:
1. The F2b run: `v6/` with `V6_SHIP_FAMILIES=tables,raster,docs`, other V6_* unset; MiniCPM5-2B, bf16, vLLM, temp 0.
2. The F4 run: the same, with `V6_SHIP_FAMILIES=tables,raster,docs,vector`.
3. `build_f5.py` takes the F2b answers and swaps in 17 F4 rows (route v6, family tables/docs, where F4 did not route v6).

`merge_base.py` then merges the v7 ftC output with that file. `packs/combine.py` still names `out/F5/submission-F5.md` as its default `--base`; GEN4 passes `--base base-lab.md` instead.

### 2.2 Packs

`packs/combine.py` reads each question row, maps its Source_IDs to files through `data/SourceManifest.csv`, and tries the packs in a fixed order. For each pack:
1. `match(files)` decides from the file contents and format whether the pack can read these sources.
2. `answer(question, context, files)` uses a reader for that source family (GTFS, IFC, GeoJSON/GeoPackage, raster with legend, workbook, sqlite graph, ...).
3. It picks the operation (count, sum, share, difference, threshold, ...) from a plain operation vocabulary (`packs/lib_ops.py`).
4. It finds fields by concept with `packs/lib_schema.bind(headers, concept)`, which scores header word-pieces; it does not use full source column names.
5. It reads parameters (years, thresholds, names, units) from the question text and finds time units with `packs/lib_time.py`.
6. It computes the value from the files and writes the evidence lines from the cells, records or features it actually read.
7. The guard `_usable` (section 3) checks the answer. If it fails, the next pack is tried.

If no pack answers, combine.py copies that row's block from the base file. In GEN4, 321 of 600 rows come from packs (`rows=600 from_packs=321`).

### 2.3 Lab rerun of the base (out/GEN-1205/r3/REPORT.md)

We reran the F2b + F4 + build_f5 chain on the original lab machine (spark3, GB10 GPU; CUDA vLLM, bf16, guided; 5 shards, util 0.10, temp 0).
Code used: F4 from snapshot 0391dc49 (code HASH 834da5a99c362182). F2b from `v6/run_v6.py` in the lab backup made just after F2b, `v6-pre-F3-20261203T093404Z.tgz` (code HASH f456bee66aec2944). 0 data files are newer than the original runs.

| check | result |
|---|---|
| F2b answers vs original F2b traces | 600/600 identical |
| F4 answers vs original F4 traces | 598/600; both differing rows are outside the swap set |
| build_f5 swap set (original / lab / common) | 17 / 17 / 17 |
| rebuilt "F5" file vs `out/F5/submission-F5.md` | 600/600 identical |
| the 169 rows the final file takes from that file | 169/169 identical |
| rebuilt base vs `out/BET7/base-v7f5.md` | 600/600 identical |
| final answers vs control c78cde01 (same packs) | 600/600 identical |
| final sha256 | a913c5ab..., not c78cde01: bytes differ |

All answers reproduce. The evidence bytes do not:
- The original F2b shards crashed in write_submission. The F2b submission was then rebuilt from traces, with no model, by patched code. That rebuild code was not kept, so some evidence bullet text differs (claim wording and extra whole-file bullets).
- The run date is written into evidence lines (for example `date(timestamp) == 2026-12-06` in the rerun, `2026-12-03` in the original).

No answer text differs. No tuning, no answer edits and no retries with other settings were made.

GEN4 uses the lab-rebuilt base (`frozen/GEN4-cand-e4da360f/base-lab.md`, byte-identical to `out/GEN-1205/r3/base-lab.md`). So every byte of GEN4's base comes from handed-in code, except the run date in the evidence lines.

### 2.4 Commands

Lab (copied from out/GEN-1205/r3/REPORT.md):
```
ssh spark3 'cd ~/deshmi && nohup bash r3-chain.sh > r3-chain.log 2>&1 &'
# inside r3-chain.sh, per run r in f2b f4 (folder ~/deshmi/r3-$r, V6_* unset, V6_SHIP_FAMILIES set as above):
./l15-shard-r3.sh 5 0.10 out/r3/traces-$r out/r3/$r-lab.md
# Mac side, after the copy-back:
bash out/GEN-1205/r3/finish.sh      # -> out/GEN-1205/r3/FINISH.txt
```
`finish.sh` runs `build_f5_r3.py` (a copy of `out/F4-drop/build_f5.py` with only the input and output paths changed) and then:
```
python3 -I frozen/U4-0.9494-ce7f8a5a/merge_base.py v7/out/ft-test-submission.md out/GEN-1205/r3/f5drop-lab.md out/GEN-1205/r3/base-lab.md
```
GEN4 from the frozen base (entry folder; rerun 2026-12-06, gives sha256 e4da360f45aa4b39...):
```
v6/.venv/bin/python packs/combine.py --packs pk_w1a,pk_w1b,pk_w2a,pk_w2b,pk_w3a,pk_w3b,pk_w4a,pk_w4b,pk_w5a,pk_w5b,pk_w6a,pk_w6b,pk_w7a,pk_w7b --base frozen/GEN4-cand-e4da360f/base-lab.md --out sub.md --trace trace.jsonl
python3 -I frozen/U4-0.9494-ce7f8a5a/finalize.py sub.md sub-final.md
bash frozen/GEN4-cand-e4da360f/check_final.sh sub-final.md      # -> rows=600 nul_rows=0 [] / CHECK_FINAL OK
shasum -a 256 sub-final.md
```

## 3. Per pack (one row each; reuse paragraph and synthetic result below the table)

| pack | source family | reusable on | operations | dropped and why |
|---|---|---|---|---|
| pk_w1a | HTML pages + research-paper PDFs | any paper PDF with "label n (p%)" tables | row sum (gap/balance), lookup, bands (exact/min/max), count from n x % | topic routing, 3 paper-specific handlers, 30 source-sentence regexes, 5 DROP items (DROP lines 845/900/917 among them), passage fallback: all tied to one source's wording |
| pk_w1b | GTFS zips + 3D building tiles (3DBAG-style) | any GTFS feed + 3D building tiles; keys and top LoD read from the file | stop-count difference, building count, max roof height | fixed construction-year field (now found by value shape); answers for unknown questions or empty feeds (now no answer) |
| pk_w2a | municipal tree register | any single point layer of trees, crown/trunk headers in any language | count, year threshold, min/max/earliest/latest, mean, value filter, null-genus count, licence name/url | "tall" synonym, named-zone regex, 5 source-phrase patterns, fixed layer names, German licence regex: source wording; an answer that needs a concept no header binds (now no answer, no claim) |
| pk_w2b | sqlite street/building graph | any nodes/edges sqlite graph with Building nodes, keys in any language | count, share with attribute, count_where (plus roof planes, storeys, height) | 15 source-phrase route regexes, fixed phrase picks: source wording; plain-total fallback (now no answer) |
| pk_w3a | GTFS feed | any GTFS feed | path search (fastest/step-free/lift-free), service days, durations UTC/local, stop/trip counts, route type, fare lookup, zero-time links | 4 feed-sentence patterns, a fixed verdict, per-question routing phrases (now operation + header tokens); radius answers (now no answer) |
| pk_w3b | load / time-series CSV | any wide time-series CSV/TXT with a timestamp column and "<word> <n>" entity columns, any separator or decimal comma | peak/min per entity, energy total (power x interval), ranking; step read from the time labels; power unit only when a header or the publisher metadata names kW | fixed column prefix, a fixed /4 constant, routing phrases; an assumed kW unit (now no answer when the files do not name kW) |
| pk_w4a | tree register + tree inventory GeoJSON | any register + inventory point layers sharing an id key | count, set difference, count_where district, planting-year threshold | word routes and phrase list, register-count fallback, one phrase route |
| pk_w4b | bike-share daily/hourly CSV | any UCI-style CSV with metadata | month total, busiest/quietest hour, days over/under threshold, mean on a flag, date of max/min | casual/registered regex, fixed "still needed" list (now computed) |
| pk_w5a | building register (RNB-style) | any building register; fields bound by concept, geometry by value | count, filtered count, join, no-address / total-address | 8 single-row handlers, a generic text fallback (now no answer), unsourced claims (now the guide is quoted) |
| pk_w5b | building energy benchmarking table | any one-CSV building record table (+ optional dictionary workbook) | count, count where category, sum, mean, min/max with id; code legend only when a legend is loaded | fixed-header and source-prefix routes, a first-letter code rule |
| pk_w6a | land-cover raster with legend | any land-cover raster with legend | share, extreme, change, lookup, caveat; legend classes, years and boundary read at run time | fixed metadata answers (now lookup only) |
| pk_w6b | UCI energy-efficiency CSV | any workbook + CSV twin + variable catalogue, or a plain design-variant table | units, missing, join/diff, share, compare, pareto, mean/max/min/count where | fixed variable names, phrase routes; coded headers without a catalogue now give no answer |
| pk_w7a | IFC building model (STEP text, no ifcopenshell) + modelling-requirements workbook | any IFC model (IFC2x3/IFC4) with area quantities under any name | space/storey counts, per-storey and whole-model area totals, net floor area; area quantity picked by name pieces (net/gross, floor; EN/DE/FR); area unit prefix read from the model; area label property as fallback | 39-regex chain, refusal text (now no answer), fixed heating/security sentences; wall/ceiling/roof/window areas are never taken as floor area, and a quantity not named as an area is never summed |
| pk_w7b | utility period workbook | any utility period workbook | loss share, max/min period, total, change %, lookup, claims count; units from headers | source column names, currency words, scheme names, a fixed summary fallback, a fixed page locator (now the real page) |

Two guards run on every build, for every pack:

| guard | what it does | test |
|---|---|---|
| `packs/combine.py` `_usable` | A pack answer ships only with at least one evidence line and no unbound-column marker (NUL) in the answer or the evidence. Otherwise the next pack, or the base answer, is used. | `tests/test_gen_nul_guard.py` |
| `check_final.sh` | Runs the official-format validator (`harness/validate_submission.py`) on the final file, then scans every row for the NUL marker. It stops the build on any failure; a validator failure also prints a "Fix:" line. | GEN4 run: `rows=600 nul_rows=0 []`, `CHECK_FINAL OK` |

Per pack (synthetic figures are from the final run in section 4):
- pk_w1a reads research-paper PDFs whose tables print "label n (p%)". It finds rows by their label and computes sums, gaps, bands and counts from n x %. Not synthesised (needs real HTML + PDF pairs).
- pk_w1b reads a GTFS zip and 3D building tiles. It reads keys and the top level of detail from the file and finds the construction-year field by the shape of its values. Synthetic gtfs_bag: 100% correct.
- pk_w2a reads one point layer of trees and binds crown, trunk, year and genus fields by concept in any language. It loops over the layers it finds, not fixed layer names. When a concept the answer needs is unbound in these files, or there is no evidence line, it gives no answer and makes no claim. Synthetic tree: 88.9% correct, 0 wrong (the rest unanswered).
- pk_w2b reads a nodes/edges sqlite graph and binds Building keys by concept (en/de/fi/fr names tested). Synthetic graph: 88.9% correct, 0 wrong (the rest unanswered).
- pk_w3a reads a GTFS static feed with pathways, levels, transfers and fares, and computes paths, service days, durations, counts and fares from the tables. Questions it cannot compute (radius) get no answer. Synthetic gtfs: it matches every case and answers none.
- pk_w3b reads a wide time-series table. It finds the timestamp and entity columns by shape and reads the time step from the time labels. It answers only when a header or the publisher metadata names the power unit kW; otherwise it makes no kW/kWh claim. Synthetic load: 100% correct.
- pk_w4a reads a register layer and an inventory layer that share an id key, and computes counts, differences and thresholds. Synthetic tree_inv: 94.4% correct, 0 wrong.
- pk_w4b reads a day+hour count table and its variable catalogue (EN, DE or renamed headers). Synthetic bike: 100% correct.
- pk_w5a reads a building register. It binds fields by concept, accepts several address spellings and finds geometry by value. Synthetic rnb: 100% correct.
- pk_w5b reads one building record table, plus a dictionary workbook when present. Synthetic bldg_energy: 100% correct.
- pk_w6a reads a land-cover raster and its legend. Classes, years and boundary are read at run time, and tile directions are computed. Synthetic landcover: 100% correct.
- pk_w6b reads a workbook + CSV twin + variable catalogue, or a plain design-variant table, and uses the loaded variable names. Synthetic uci_eff: 66.7% correct (coded headers without a catalogue give no answer).
- pk_w7a parses IFC2x3/IFC4 models as STEP text. It picks the area quantity the question means by its name pieces, scales it by the model's area unit, and sums only quantities named as areas (never wall, ceiling, roof or window areas). Without area quantities it reads the area label property as a number. Synthetic ifc: 100% correct.
- pk_w7b reads a utility period workbook and takes units (incl. SI prefixes) from the headers. Synthetic utility: 100% correct.

How builders used Test questions: builders read Test question wording to learn which general operations are asked (count, share, difference, threshold, ...). They never copied phrases into code and never wrote reference answers.

## 4. Evidence of generality

Synthetic fresh cases: `tests/gen_synth.py --seed 7` writes our own datasets with random records and our own computed answers (2940 cases, 14 families). Each dataset comes in 3 header variants (en / other language / renamed+reordered) and 3 question paraphrases written from the operation, not from Test text. `tests/run_gen.py` scores them. The figures below are the baseline on the packs BEFORE the GEN-1205 rewrite (2026-12-05 09:52Z), in % of cases:

| family | pack | match | answered | correct | header-invariant | refuses when column missing | paraphrase-equal |
|---|---|---|---|---|---|---|---|
| bike | w4b | 33.3 | 33.3 | 3.6 | 0 | 0 | 20 |
| bldg_energy | w5b | 33.3 | 33.3 | 13.3 | 0 | 0 | 26.7 |
| uci_eff | w6b | 33.3 | 33.3 | 16.7 | 0 | 0 | 33.3 |
| utility | w7b | 66.7 | 22.2 | 16.7 | 0 | 44.4 | 16.7 |
| load | w3b | 100 | 100 | 55.6 | 100 | 0 | 33.3 |
| tree | w2a | 33.3 | 33.3 | 6.7 | 0 | 0 | 26.7 |
| rnb | w5a | 33.3 | 0 | 0 | 0 | 33.3 | 0 |
| ifc | w7a | 100 | 100 | 60 | 100 | 0 | 75 |
| gtfs | w3a | 100 | 0 | 0 | 0 | 100 | 0 |
| landcover | w6a | 100 | 100 | 83.3 | 16.7 | 0 | 50 |
| tree_inv | w4a | 33.3 | 33.3 | 8.3 | 0 | 0 | 33.3 |
| gtfs_bag | w1b | 100 | 100 | 11.1 | 100 | 0 | 66.7 |
| graph | w2b | 100 | 100 | 33.3 | 100 | 0 | 33.3 |

AFTER: the same generator and scorer, run on the final GEN4 packs (`frozen/GEN4-cand-e4da360f/holdout-gen5.txt`, 2940 cases), in % of cases. Column meanings from `tests/run_gen.py`: invariant = same answer for en / de / renamed headers; mutation = the answer changes when a mutated copy changes our expected value; refusal = the target pack answered with a refusal text; paraphrase = same answer for the 3 reworded questions; first = the target pack is the first to answer in combine.py order.

| family | pack | cases | match | answered | correct | invariant | mutation | refusal | paraphrase | first = target | first correct | errors |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| bike | w4b | 300 | 100.0 | 100.0 | 100.0 | 80.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| bldg_energy | w5b | 300 | 100.0 | 100.0 | 100.0 | 60.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| uci_eff | w6b | 240 | 66.7 | 66.7 | 66.7 | 0.0 | 0.0 | 0.0 | 66.7 | 66.7 | 66.7 | 0 |
| utility | w7b | 240 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| load | w3b | 180 | 100.0 | 100.0 | 100.0 | 100.0 | 90.5 | 0.0 | 33.3 | 100.0 | 100.0 | 0 |
| tree | w2a | 300 | 100.0 | 88.9 | 88.9 | 80.0 | 88.1 | 0.0 | 80.0 | 88.9 | 88.9 | 0 |
| rnb | w5a | 180 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| ifc | w7a | 240 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| gtfs | w3a | 180 | 100.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0 |
| landcover | w6a | 120 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| pdf_table | none | 60 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0.0 | 0 |
| tree_inv | w4a | 240 | 100.0 | 94.4 | 94.4 | 83.3 | 100.0 | 0.0 | 91.7 | 94.4 | 94.4 | 0 |
| gtfs_bag | w1b | 180 | 100.0 | 100.0 | 100.0 | 100.0 | 100.0 | 0.0 | 100.0 | 100.0 | 100.0 | 0 |
| graph | w2b | 180 | 100.0 | 88.9 | 88.9 | 66.7 | 100.0 | 0.0 | 88.9 | 88.9 | 88.9 | 0 |

Correct % by header variant (en / de / renamed), same run:

| family | en | de | renamed |
|---|---|---|---|
| bike | 100.0 | 100.0 | 100.0 |
| bldg_energy | 100.0 | 100.0 | 100.0 |
| uci_eff | 0.0 | 100.0 | 100.0 |
| utility | 100.0 | 100.0 | 100.0 |
| load | 100.0 | 100.0 | 100.0 |
| tree | 93.3 | 93.3 | 80.0 |
| rnb | 100.0 | 100.0 | 100.0 |
| ifc | 100.0 | 100.0 | 100.0 |
| gtfs | 0.0 | 0.0 | 0.0 |
| landcover | 100.0 | 100.0 | 100.0 |
| pdf_table | 0.0 | 0.0 | 0.0 |
| tree_inv | 83.3 | 100.0 | 100.0 |
| gtfs_bag | 100.0 | 100.0 | 100.0 |
| graph | 100.0 | 100.0 | 66.7 |

In every family, answered = correct: no pack gave a wrong answer on these cases. Where a pack is below 100%, the rest is unanswered.
pdf_table: no pack matched these 60 cases. pk_w1a is not synthesised (it needs HTML pages plus research-paper PDFs).

Organiser Train set (`data/Train.csv`, 9 rows, Train sources only): matched 0, answered 0, crashed 0. The Train rows use source families no pack reads (zone GeoJSON/GeoPackage, bus statistics ODS, building HTML/XLSX). Those rows go to the general pipeline. This shows only that the packs do not claim sources they cannot read.

Literal audit (`out/GEN-1205/audit.sh`), BEFORE the rewrite: 944 hits = 485 grep matches on 367 lines + 429 REWRITE/DROP routes and non-GENERAL columns + 30 source-sentence patterns in pk_w1a. AFTER, on the final packs (`bash out/GEN-1205/audit.sh | tail -1`, 2026-12-06):

AUDIT total hits: 0

History: BET7-CHECK fixes (2026-12-04), then GEN-PLAN-1205: round 1 (b1-b6), round 2 (c1-c4), judge2 fix round (f1-f3, f3b), then the GEN-r3 guard round (combine.py `_usable`, the w2a unbound-concept decline, `check_final.sh`, `tests/test_gen_nul_guard.py`).

## 5. Model

- Generative model: openbmb/MiniCPM5-2B, run locally through `harness/deshmi/generate.py` (both `v6/` and `v7/` load it through `load_model()` there).
  - Hugging Face repo: `openbmb/MiniCPM5-2B`.
  - Exact commit: `42433e90dad95123ab87729fd7011e7110629556` (the local cache's refs/main). `generate.py` now pins it: `snapshot_download(name, revision=REVISIONS.get(name), ...)`.
  - Total parameters: 2,516,756,480 (about 2.52B), counted from the safetensors headers of that commit. All weights are BF16. config.json: LlamaForCausalLM, 42 layers, hidden size 2048, vocab 130560, untied embeddings. `load_model()` also counts the loaded weights and refuses anything over 3B.
  - Release date: repository created 2026-09-06 (Hugging Face API, read 2026-12-06); the pinned commit 42433e90 dated 2026-11-09 is a docs-link update, weights unchanged since September.
  - Licence: Apache-2.0 (Hugging Face model card tag license:apache-2.0, read 2026-12-06). Total parameters 2,516,756,480, under the 3B limit.
  - The entry uses the default (env DESHMI_MODEL unset = minicpm). The env DESHMI_MODEL_ID override is still there for experiments, is not pinned, and is not used by the entry.
- Budget guard: `harness/deshmi/budget.py` caps each question at MAX_CALLS = 15 and MAX_TOKENS = 12_000. It reserves before every call and raises BudgetExceeded on an overrun. `v6/run_v6.py` creates one Budget per question ID, shared across the engine and deshmi.
- The packs make 0 model calls. A grep of `packs/pk_w*.py` and `packs/lib_*.py` for model, LLM, subprocess or network calls finds nothing. Their parsing and calculations are non-generative, so they fall outside the model budget (35998 point 2).

## 6. Disclosures

- Home-made scoring sets: the internal "dev" and "sealed" sets used to choose between answer-filter variants (out/V7-FILTER) are sibling questions on non-Test sources, with gold computed by code. Their operation mix is weighted by counts of Test question shapes (`v7/eval/gen/census.py`, counts only; no Test wording or answers kept). Some of our older internal notes call these sets "Test-derived"; that wording is wrong (list in `out/GEN-1205/CORRECTIONS.md`).
- Diagnostics: we read the shape of our own Test outputs (no gold written) and accepted changes only on sibling scores. The scripts that did this, `out/V7-TESTFIX/bucket.py` and `out/V7-TESTFIX/count_shapes.py`, are diagnostic-only and not part of the answer path.
- Misnamed base file: the base input historically named "F5" is the output of `out/F4-drop/build_f5.py` (F2b answers + 17 F4 rows), not of an F5 run. Details and proof: section 2.1 and 2.3, and `out/GEN-1205/CORRECTIONS.md`.
