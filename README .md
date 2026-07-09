# DailyMed CSV Cleaning Pipeline

A small, dependency-free Python script that cleans a messy DailyMed
drug-drug interaction CSV export and prepares it for downstream pipeline
ingestion.

## 1. How do we run it?

```bash
python prepare_dailymed_csv.py <input_csv> <output_csv> <validation_report_json>
```

Example:

```bash
python prepare_dailymed_csv.py dailymed_sample_messy.csv dailymed_cleaned.csv validation_report.json
```

No file paths are hardcoded; all three paths are passed as command-line
arguments. Only the Python standard library is used (`csv`, `json`, `re`,
`sys`, `collections`) — no extra installs required.

## 2. What cleaning steps did we apply?

- **Row structure**: dropped rows where every field was empty, and dropped
  exact duplicate rows (compared after whitespace normalization, so a
  duplicate with a stray trailing space is still caught).
- **Text fields** (`label`, `subheader`, `text`): trimmed leading/trailing
  spaces, collapsed repeated spaces/tabs/line breaks into a single space.
  Casing, punctuation, drug names, dosages, and warning language were left
  untouched — the full clinical text is **never** lowercased or reworded, to
  avoid corrupting clinical meaning. Cleaned text is written into a new
  `text_clean` column.
- **URL → ID extraction**: pulled the trailing identifier out of each URL
  column (`umls` → `umls_cui`, `section` → `section_id`, `setID` → `set_id`,
  `header_id` → `header_code`, `basisOfStrengths` → `basis_of_strength_id`)
  using targeted regex patterns matched against the expected path segment
  (`/concept/`, `/section/`, `/label/`, `/header/`, `/basisofstrength/`).
  Missing or malformed URLs never raise an exception — they simply produce
  an empty ID and get flagged as a `malformed_url` quality issue when the
  original value was non-empty but didn't match the expected shape.
- **Multi-value fields** (`labels`, `classLabels`): split on `|`, trimmed
  each value, dropped empty values, removed duplicates while preserving the
  first-seen order, and rejoined with `|` into `labels_clean` /
  `class_labels_clean`.
- **Validation columns**: added `is_valid` (true only if `umls_cui`, `label`,
  `section_id`, `set_id`, `header_code`, and a meaningful `text_clean` are
  all present) and `quality_issues` (semicolon-separated list of problems,
  or the literal string `valid`).

## 3. What data quality issues did we find?

Running the script against the provided sample surfaced:

- 1 fully empty row
- 1 exact duplicate row (Abiraterone acetate appeared twice)
- 2 rows with a missing UMLS URL/CUI
- 1 row with a missing drug label
- 2 rows with a missing section URL
- 2 rows with a missing setID/set_id
- 1 row with a missing header_id
- 2 rows with empty or too-short clinical text (including an `N/A`
  placeholder, which is treated as meaningless rather than genuine text)
- 1 row with multiple malformed (non-URL) fields (`umls`, `section`,
  `setID`, `basisOfStrengths` all contained plain strings instead of URLs)
- Extra spaces, tabs, and embedded line breaks inside otherwise valid text
  and label fields
- Repeated/duplicated values inside `|`-delimited fields

Out of 17 rows remaining after de-duplication, **9 passed all validation
checks** and **8 were flagged** with at least one quality issue (see
`validation_report.json` for the full breakdown).

## 4. What assumptions did we make?

- A row counts as an **exact duplicate** only if every column matches after
  whitespace normalization — partial overlaps (e.g. same drug, different
  section) are treated as distinct rows.
- "Too short to be meaningful" clinical text is anything under 10 characters,
  or a placeholder value like `N/A` / `NA` / `None` / `Null`. Short/placeholder
  rows are **flagged**, not silently dropped, so a human reviewer can decide
  whether to recover or discard them.
- `basis_of_strength_id` is extracted and reported but is **not** part of the
  required-fields check for `is_valid`, since `basisOfStrengths` is not listed
  as a mandatory field in the assignment's validity criteria — only
  `umls_cui`, `label`, `section_id`, `set_id`, `header_code`, and `text_clean`
  are required.
- ID extraction is done with pattern matching on the known DailyMed/UMLS URL
  shapes rather than full URL parsing, since the ID is always the final path
  segment in the sample data.
- The original (raw) URL/text columns are preserved alongside the new
  cleaned/derived columns in the output CSV, so nothing is lost and
  downstream consumers can always fall back to the raw value.

## 5. What would we improve for a production pipeline?

- Validate extracted IDs against expected formats (e.g. UMLS CUIs should
  match `C\d{6,7}`, section/set IDs should be valid UUIDs) rather than just
  checking that *something* was extracted.
- Log-level reporting per row (e.g. a `row_number` column) to make it easy to
  trace a flagged row back to its original source line.
- Configurable thresholds (minimum text length, dedup strategy) instead of
  hardcoded constants.
- Schema validation on load (fail fast with a clear error if expected columns
  are missing) rather than silently defaulting to empty strings.
- Unit tests covering each cleaning function (whitespace normalization, URL
  extraction, multi-value cleaning) with edge cases like `None`, non-string
  input, and unusual delimiters.
- Streaming/chunked processing for large files instead of loading the whole
  CSV into memory.
- Publish `text_clean` fields through a controlled vocabulary / entity-linking
  step (e.g. resolving drug names to RxNorm) before feeding into a knowledge
  graph, since `labels_clean` currently only removes literal duplicates and
  doesn't normalize casing/synonyms (e.g. "abiraterone" vs "Abiraterone
  acetate").
