

import argparse
import csv
import json
import re
import sys
from collections import OrderedDict


# --------------------------------------------------------------------------
# Column names used throughout the script (kept as constants to avoid typos
# and to make the expected input/output shape explicit).
# --------------------------------------------------------------------------

RAW_COLUMNS = [
    "umls", "label", "labels", "section", "text",
    "setID", "header_id", "subheader", "classLabels", "basisOfStrengths",
]

OUTPUT_COLUMNS = [
    "umls", "umls_cui",
    "label",
    "labels", "labels_clean",
    "section", "section_id",
    "setID", "set_id",
    "header_id", "header_code",
    "subheader",
    "classLabels", "class_labels_clean",
    "basisOfStrengths", "basis_of_strength_id",
    "text", "text_clean",
    "is_valid", "quality_issues",
]

MIN_TEXT_LENGTH = 10  # characters; below this, clinical text is "too short to be meaningful"


# --------------------------------------------------------------------------
# Text cleaning helpers
# --------------------------------------------------------------------------

def clean_whitespace(value):
    """
    Trim, collapse repeated whitespace/tabs, and normalize line breaks to a
    single space -- WITHOUT altering casing or wording. Safe for clinical
    text: drug names, dosages, and warning language are preserved verbatim
    aside from whitespace normalization.
    """
    if value is None:
        return ""
    text = str(value)
    # Normalize all whitespace runs (spaces, tabs, newlines) to a single space
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def is_meaningful_text(text_clean):
    """A text field is 'meaningful' if it exists and clears a minimum length,
    and is not a placeholder like 'N/A'."""
    if not text_clean:
        return False
    if text_clean.strip().upper() in {"N/A", "NA", "NONE", "NULL"}:
        return False
    return len(text_clean) >= MIN_TEXT_LENGTH


# --------------------------------------------------------------------------
# URL -> ID extraction
# --------------------------------------------------------------------------

# Each pattern captures the trailing identifier segment of a known DailyMed /
# UMLS URL shape. We match loosely on the path fragment so that trailing
# slashes or minor variations don't break extraction.
URL_ID_PATTERNS = {
    "umls_cui": re.compile(r"/concept/([A-Za-z0-9]+)"),
    "section_id": re.compile(r"/section/([A-Za-z0-9-]+)"),
    "set_id": re.compile(r"/label/([A-Za-z0-9-]+)"),
    "header_code": re.compile(r"/header/([A-Za-z0-9.\-]+)"),
    "basis_of_strength_id": re.compile(r"/basisofstrength/([A-Za-z0-9-]+)"),
}


def extract_id(raw_value, field_key):
    """
    Extract the trailing identifier from a DailyMed/UMLS URL.
    Returns (extracted_id, is_malformed) where extracted_id is "" if nothing
    could be extracted. Never raises -- malformed/missing URLs are simply
    flagged, not fatal.
    """
    value = clean_whitespace(raw_value)
    if not value:
        return "", False  # missing, not malformed -- tracked separately

    pattern = URL_ID_PATTERNS[field_key]
    match = pattern.search(value)
    if match:
        return match.group(1), False

    # Looked like it should be a URL (or just isn't empty) but didn't match
    # the expected shape -- flag as malformed rather than crash.
    return "", True


# --------------------------------------------------------------------------
# Multi-value ("|"-delimited) field cleaning
# --------------------------------------------------------------------------

def clean_multi_value_field(raw_value):
    """
    Split a '|'-delimited field, trim each value, drop empties, and remove
    duplicates while preserving first-seen order. Rejoins with ' | '.
    """
    if not raw_value:
        return ""
    parts = str(raw_value).split("|")
    seen = OrderedDict()
    for part in parts:
        cleaned = clean_whitespace(part)
        if cleaned and cleaned not in seen:
            seen[cleaned] = True
    return " | ".join(seen.keys())


# --------------------------------------------------------------------------
# Row-level helpers
# --------------------------------------------------------------------------

def row_is_fully_empty(row):
    return all((row.get(col) is None or str(row.get(col)).strip() == "") for col in RAW_COLUMNS)


def normalize_row_for_dedup(row):
    """Canonical tuple of raw values used to detect exact duplicate rows
    (after whitespace normalization, so 'trailing space' dupes still count)."""
    return tuple(clean_whitespace(row.get(col, "")) for col in RAW_COLUMNS)


# --------------------------------------------------------------------------
# Main pipeline
# --------------------------------------------------------------------------

def load_rows(input_path):
    """Read the CSV defensively. Returns a list of dict rows using
    RAW_COLUMNS as keys (missing columns default to '')."""
    rows = []
    try:
        with open(input_path, newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for raw_row in reader:
                row = {col: raw_row.get(col, "") or "" for col in RAW_COLUMNS}
                rows.append(row)
    except FileNotFoundError:
        print(f"ERROR: input file not found: {input_path}", file=sys.stderr)
        sys.exit(1)
    except Exception as exc:
        print(f"ERROR: failed to read input CSV: {exc}", file=sys.stderr)
        sys.exit(1)
    return rows


def process_rows(rows, stats):
    """Apply Tasks 2-6 to the raw rows. Returns the list of cleaned output
    rows (as dicts keyed by OUTPUT_COLUMNS) and updates `stats` in place."""

    stats["input_row_count"] = len(rows)

    # --- Task 2: remove fully empty rows -----------------------------------
    non_empty_rows = []
    empty_removed = 0
    for row in rows:
        if row_is_fully_empty(row):
            empty_removed += 1
        else:
            non_empty_rows.append(row)
    stats["empty_rows_removed"] = empty_removed

    # --- Task 2: remove exact duplicate rows --------------------------------
    seen_signatures = set()
    deduped_rows = []
    duplicates_removed = 0
    for row in non_empty_rows:
        signature = normalize_row_for_dedup(row)
        if signature in seen_signatures:
            duplicates_removed += 1
            continue
        seen_signatures.add(signature)
        deduped_rows.append(row)
    stats["duplicate_rows_removed"] = duplicates_removed

    # --- Tasks 3-6: clean each remaining row --------------------------------
    output_rows = []

    missing_umls = 0
    missing_label = 0
    missing_section = 0
    missing_setid = 0
    missing_header = 0
    short_text_count = 0
    malformed_url_rows = 0

    unique_umls_cuis = set()
    unique_section_ids = set()
    unique_labels = set()

    valid_count = 0
    invalid_count = 0

    for row in deduped_rows:
        issues = []

        # Task 3: clean text fields
        label_clean = clean_whitespace(row["label"])
        subheader_clean = clean_whitespace(row["subheader"])
        text_clean = clean_whitespace(row["text"])

        # Task 4: extract IDs from URLs
        umls_cui, umls_malformed = extract_id(row["umls"], "umls_cui")
        section_id, section_malformed = extract_id(row["section"], "section_id")
        set_id, set_malformed = extract_id(row["setID"], "set_id")
        header_code, header_malformed = extract_id(row["header_id"], "header_code")
        basis_id, basis_malformed = extract_id(row["basisOfStrengths"], "basis_of_strength_id")

        any_malformed = any([umls_malformed, section_malformed, set_malformed,
                              header_malformed, basis_malformed])
        if any_malformed:
            malformed_url_rows += 1
            issues.append("malformed_url")

        # Task 5: clean multi-value fields
        labels_clean = clean_multi_value_field(row["labels"])
        class_labels_clean = clean_multi_value_field(row["classLabels"])

        # --- validation bookkeeping (Task 8 counters) -----------------------
        if not umls_cui:
            missing_umls += 1
            issues.append("missing_umls")
        if not label_clean:
            missing_label += 1
            issues.append("missing_label")
        if not section_id:
            missing_section += 1
            issues.append("missing_section")
        if not set_id:
            missing_setid += 1
            issues.append("missing_setid")
        if not header_code:
            missing_header += 1
            issues.append("missing_header")

        text_ok = is_meaningful_text(text_clean)
        if not text_ok:
            short_text_count += 1
            issues.append("short_text")

        # Task 6: is_valid / quality_issues
        is_valid = bool(umls_cui and label_clean and section_id and set_id
                         and header_code and text_ok)

        if is_valid:
            valid_count += 1
            quality_issues_str = "valid"
        else:
            invalid_count += 1
            # de-duplicate while preserving order (malformed_url could combine
            # with missing_* flags)
            ordered_unique_issues = list(OrderedDict.fromkeys(issues))
            quality_issues_str = "; ".join(ordered_unique_issues)

        if umls_cui:
            unique_umls_cuis.add(umls_cui)
        if section_id:
            unique_section_ids.add(section_id)
        if label_clean:
            unique_labels.add(label_clean)

        output_rows.append({
            "umls": row["umls"],
            "umls_cui": umls_cui,
            "label": label_clean,
            "labels": row["labels"],
            "labels_clean": labels_clean,
            "section": row["section"],
            "section_id": section_id,
            "setID": row["setID"],
            "set_id": set_id,
            "header_id": row["header_id"],
            "header_code": header_code,
            "subheader": subheader_clean,
            "classLabels": row["classLabels"],
            "class_labels_clean": class_labels_clean,
            "basisOfStrengths": row["basisOfStrengths"],
            "basis_of_strength_id": basis_id,
            "text": row["text"],
            "text_clean": text_clean,
            "is_valid": "true" if is_valid else "false",
            "quality_issues": quality_issues_str,
        })

    stats["output_row_count"] = len(output_rows)
    stats["rows_missing_umls"] = missing_umls
    stats["rows_missing_label"] = missing_label
    stats["rows_missing_section"] = missing_section
    stats["rows_missing_setid"] = missing_setid
    stats["rows_missing_header_id"] = missing_header
    stats["rows_with_empty_or_short_text"] = short_text_count
    stats["rows_with_malformed_urls"] = malformed_url_rows
    stats["valid_row_count"] = valid_count
    stats["invalid_row_count"] = invalid_count
    stats["unique_umls_cui_count"] = len(unique_umls_cuis)
    stats["unique_section_id_count"] = len(unique_section_ids)
    stats["unique_drug_label_count"] = len(unique_labels)

    return output_rows


def write_output_csv(output_rows, output_path):
    try:
        with open(output_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
            writer.writeheader()
            for row in output_rows:
                writer.writerow(row)
    except Exception as exc:
        print(f"ERROR: failed to write output CSV: {exc}", file=sys.stderr)
        sys.exit(1)


def write_validation_report(stats, report_path):
    try:
        with open(report_path, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2)
    except Exception as exc:
        print(f"ERROR: failed to write validation report: {exc}", file=sys.stderr)
        sys.exit(1)


def main():
    parser = argparse.ArgumentParser(
        description="Clean a messy DailyMed drug-drug interaction CSV for pipeline ingestion."
    )
    parser.add_argument("input_csv", help="Path to the messy input CSV")
    parser.add_argument("output_csv", help="Path to write the cleaned CSV")
    parser.add_argument("validation_report_json", help="Path to write the validation report JSON")
    parser.add_argument(
        "--drop-invalid",
        action="store_true",
        help="Exclude rows flagged is_valid=false from the output CSV instead of keeping them flagged. "
             "The validation report still counts them under invalid_row_count / rows_dropped_as_invalid.",
    )
    args = parser.parse_args()

    stats = OrderedDict()

    rows = load_rows(args.input_csv)
    output_rows = process_rows(rows, stats)

    if args.drop_invalid:
        kept_rows = [r for r in output_rows if r["is_valid"] == "true"]
        stats["rows_dropped_as_invalid"] = len(output_rows) - len(kept_rows)
        stats["output_row_count"] = len(kept_rows)
        output_rows = kept_rows

    write_output_csv(output_rows, args.output_csv)
    write_validation_report(stats, args.validation_report_json)

    print(f"Done. Input rows: {stats['input_row_count']}, "
          f"Output rows: {stats['output_row_count']}, "
          f"Valid: {stats['valid_row_count']}, Invalid: {stats['invalid_row_count']}")
    if args.drop_invalid:
        print(f"(--drop-invalid was set: {stats['rows_dropped_as_invalid']} invalid rows excluded from CSV)")
    print(f"Cleaned CSV: {args.output_csv}")
    print(f"Validation report: {args.validation_report_json}")


if __name__ == "__main__":
    main()
