#!/usr/bin/env python3
"""Prepare formulation-grouped viscosity observations from the pinned Pugar workbooks."""

import argparse
import csv
import hashlib
import io
import json
import math
import re
from pathlib import Path

from openpyxl import load_workbook


REPOSITORY = "https://github.com/joepugar/viscosity-modeling"
GIT_SHA = "57ede2b22f964a99d6467d627236c37d0a7231d2"
SOURCE_SHA256 = {
    "ViscTempData.xlsx": "bbec41da4ff3cae1231686e5d219ec217ac53d85e0f5fc561e408e78fdaf7085",
    "FeatureSpaces.xlsx": "f6c0a6fa7021cd58d9e91de45e40c3dc782e8406a3cdfc89277235377e2a535e",
}
PAPER = {
    "title": "Machine learning of polyurethane prepolymer viscosity: a comparison of chemical and physicochemical approaches",
    "doi": "10.1039/D5DD00287G",
    "url": "https://doi.org/10.1039/D5DD00287G",
    "license": "CC BY-NC 3.0 (article)",
}
FORMULATION = re.compile(r"([A-Za-z]+)_([A-Za-z0-9]+)_([0-9]+)")
NOMINAL_TEMPERATURES = (40, 50, 60, 70, 80)
TARGET = "viscosity_pa_s"
GROUP = "formulation_id"
FEATURES = ("temperature_c", "nco_wt_pct", "polyol", "diisocyanate")
FIELDS = ("sample_id", GROUP, *FEATURES, TARGET)


def verify_sources(source_dir: Path) -> list[dict]:
    sources = []
    for filename, expected_sha in SOURCE_SHA256.items():
        path = source_dir / filename
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != expected_sha:
            raise ValueError(f"{filename}: expected pinned SHA-256 {expected_sha}, found {digest}")
        sources.append({
            "filename": filename,
            "url": f"{REPOSITORY}/blob/{GIT_SHA}/{filename}",
            "raw_url": f"https://raw.githubusercontent.com/joepugar/viscosity-modeling/{GIT_SHA}/{filename}",
            "sha256": digest,
        })
    return sources


def read_formulation_catalog(path: Path) -> dict:
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = iter(book["ChemicalSpace"].values)
        original_columns = next(rows)
        iso, polyol, nco = (original_columns.index(name) for name in ("Iso", "Polyol", "pNCO"))
        formulations = {}
        for row_number, row in enumerate(rows, 2):
            key = (row[polyol], row[iso], row[nco])
            if not all(isinstance(value, str) and value for value in key[:2]) or type(key[2]) is not int:
                raise ValueError(f"ChemicalSpace row {row_number}: invalid formulation key")
            if key in formulations:
                raise ValueError(f"ChemicalSpace row {row_number}: duplicate formulation key {key}")
            formulations[key] = row_number
        return formulations
    finally:
        book.close()


def read_curve(sheet) -> list[tuple[int, float, float]]:
    values = iter(sheet.values)
    if next(values, None) != ("Viscosity", "Temperature"):
        raise ValueError(f"{sheet.title}: unexpected viscosity/temperature header")
    points = []
    for row_number, (viscosity, temperature) in enumerate(values, 2):
        if (viscosity, temperature) == (None, None):
            continue
        if row_number == 2 and (viscosity, temperature) == ("Pa.s", "°C"):
            continue
        if not (
            type(temperature) in (int, float) and math.isfinite(temperature)
            and type(viscosity) in (int, float) and math.isfinite(viscosity) and viscosity > 0
        ):
            raise ValueError(f"{sheet.title} row {row_number}: invalid temperature or viscosity")
        points.append((row_number, temperature, viscosity))
    if not points:
        raise ValueError(f"{sheet.title}: no valid measurements")
    return points


def build_dataset(source_dir: Path) -> tuple[list[dict], list[dict], int, list[str]]:
    catalog = read_formulation_catalog(source_dir / "FeatureSpaces.xlsx")
    book = load_workbook(source_dir / "ViscTempData.xlsx", read_only=True, data_only=True)
    rows, lineage, unmatched, holdout = [], [], set(catalog), []
    raw_count = 0
    try:
        for sheet in book:
            match = FORMULATION.fullmatch(sheet.title)
            if match is None:
                if any(any(cell is not None for cell in row) for row in sheet.values):
                    raise ValueError(f"Unexpected populated sheet {sheet.title}")
                continue
            polyol, iso, nco_value = match.groups()
            key = (polyol, iso, int(nco_value))
            if key not in unmatched:
                raise ValueError(f"{sheet.title}: no unique ChemicalSpace row matches {key}")
            unmatched.remove(key)
            if iso in {"I", "W"}:
                holdout.append(sheet.title)
            points = read_curve(sheet)
            raw_count += len(points)
            used_rows = set()
            for nominal in NOMINAL_TEMPERATURES:
                source_row, temperature, viscosity = min(
                    points, key=lambda point: (abs(point[1] - nominal), point[1], point[0])
                )
                if source_row in used_rows:
                    raise ValueError(f"{sheet.title}: nearest measured row is reused across targets")
                used_rows.add(source_row)
                sample_id = f"{sheet.title}@{nominal}C"
                rows.append({
                    "sample_id": sample_id,
                    GROUP: sheet.title,
                    "temperature_c": temperature,
                    "nco_wt_pct": key[2],
                    "polyol": polyol,
                    "diisocyanate": iso,
                    TARGET: viscosity,
                })
                lineage.append({
                    "sample_id": sample_id,
                    "curve_sheet": sheet.title,
                    "curve_row": source_row,
                    "chemical_space_row": catalog[key],
                    "nominal_temperature_c": nominal,
                })
    finally:
        book.close()
    if unmatched:
        raise ValueError(f"No viscosity curve for {len(unmatched)} ChemicalSpace formulations")
    return rows, lineage, raw_count, holdout


def prepare(source_dir: Path, output_csv: Path, provenance_path: Path | None = None) -> dict:
    provenance_path = provenance_path or source_dir / "provenance.json"
    paths = [source_dir / name for name in SOURCE_SHA256] + [output_csv, provenance_path]
    if len({path.resolve() for path in paths}) != len(paths):
        raise ValueError("Input workbooks, CSV output and provenance output must use distinct paths")
    source_files = verify_sources(source_dir)
    rows, lineage, raw_count, holdout = build_dataset(source_dir)

    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    csv_bytes = output.getvalue().encode("utf-8")

    dataset = {
        "filename": output_csv.name,
        "target": TARGET,
        "unit": "Pa·s",
        "group_column": GROUP,
        "id_column": "sample_id",
        "feature_columns": list(FEATURES),
        "column_roles": {"sample_id": "id", GROUP: "group", TARGET: "target", **dict.fromkeys(FEATURES, "feature")},
        "feature_units": {"temperature_c": "°C", "nco_wt_pct": "wt%", "polyol": None, "diisocyanate": None},
        "rows": len(rows),
        "groups": len({row[GROUP] for row in rows}),
        "sha256": hashlib.sha256(csv_bytes).hexdigest(),
    }
    provenance = {
        "paper": PAPER,
        "upstream": {
            "git_sha": GIT_SHA,
            "repository": REPOSITORY,
            "notebook_url": f"{REPOSITORY}/blob/{GIT_SHA}/modeling.ipynb",
            "notebook_git_blob_sha": "92e80c1425ac20119fd51f6ef3e1a50b186a37f1",
            "source_license_status": "No explicit license found for the GitHub workbooks and notebook.",
        },
        "source_files": source_files,
        "dataset": dataset,
        "preparation": {
            "source_columns": {
                "ViscTempData.xlsx": {"Viscosity": "Pa·s", "Temperature": "°C"},
                "FeatureSpaces.xlsx/ChemicalSpace": {"Polyol": None, "Iso": None, "pNCO": "wt%"},
            },
            "raw_measurements": raw_count,
            "nominal_temperatures_c": list(NOMINAL_TEMPERATURES),
            "selection": "Nearest actual measured row per nominal temperature, ties resolved by lower measured temperature then source row. Model uses measured temperature.",
            "rows_more_than_1_c_from_nominal": sum(
                abs(row["temperature_c"] - item["nominal_temperature_c"]) > 1
                for row, item in zip(rows, lineage, strict=True)
            ),
            "kept_rows_above_200_pa_s": sum(row[TARGET] > 200 for row in rows),
            "author_physicochemical_holdout_formulations": holdout,
            "evaluation_unit": "One formulation per group. Keep its temperatures together in every split.",
            "method_note": "Independent engineering evaluation. Read unit rows by content, keep all selected valid viscosities, use identities and measured temperature with the published pNCO, and fit transformations on training data only.",
            "comparison_with_author_notebook": {
                "candidate_regressors": ["RandomForestRegressor", "GaussianProcessRegressor"],
                "direct_target": "Viscosity in Pa·s",
                "source_row_handling": "The notebook skips Excel row 2 in every curve sheet. Only eight curve sheets have unit labels there.",
                "target_filter": "The notebook removes measurements above 200 Pa·s from direct chemical regression.",
                "validation": "The notebook scales X and y before a row-wise 80/20 split and searches hyperparameters with shuffled 5-fold KFold. Author metrics are kept as reported literature values.",
                "domain_case": "The paper separately uses the Andrade fit parameter B as one target per formulation and holds out eight IPDI and H12MDI formulations.",
                "count_note": "The article reports 117 direct-regression points. The pinned notebook's nearest-temperature selection and 200 Pa·s filter yield 192 points under its row-skipping rule.",
            },
        },
        "row_lineage": lineage,
    }

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    output_csv.write_bytes(csv_bytes)
    provenance_path.parent.mkdir(parents=True, exist_ok=True)
    provenance_path.write_text(
        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return dataset


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", required=True, type=Path, help="Directory with the two pinned XLSX files")
    parser.add_argument("--output-csv", type=Path, help="Defaults to viscosity_observations.csv beside the source directory")
    parser.add_argument("--provenance", type=Path, help="Defaults to provenance.json inside the source directory")
    args = parser.parse_args()
    output = args.output_csv or args.source_dir.parent / "viscosity_observations.csv"
    dataset = prepare(args.source_dir, output, args.provenance)
    print(json.dumps({"output": str(output), **dataset}, ensure_ascii=True))


if __name__ == "__main__":
    main()
