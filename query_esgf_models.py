#!/usr/bin/env python3
"""
query_esgf_models.py
====================
Interactively queries ESGF for all models available for a given
variable and experiment, and prints a summary.

Usage:
    python query_esgf_models.py
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import intake_esgf
from intake_esgf import ESGFCatalog

# ---- Configure nodes -------------------------------------------------------
intake_esgf.conf.set(indices={
    "esgf.ceda.ac.uk":        True,
    "esgf-data.dkrz.de":      True,
    "esgf-node.ipsl.upmc.fr": True,
    "llnl":                   False,
    "anl-dev":                False,
    "ornl-dev":               False,
})

# ---- Prompts ---------------------------------------------------------------
print()
variable  = input("Variable (e.g. tos, siconc, msftmz): ").strip()
table     = input("Table ID (e.g. Omon, Amon): ").strip()
activity  = input("Activity ID (e.g. CMIP, ScenarioMIP): ").strip()
experiment = input("Experiment ID (e.g. historical, ssp245): ").strip()
grid      = input("Grid label (e.g. gn, gr) [default: gn]: ").strip() or "gn"

print()
print(f"Searching ESGF for {variable}/{experiment}...")
print()

# ---- Search ----------------------------------------------------------------
try:
    cat = ESGFCatalog()
    cat.search(
        variable_id=variable,
        table_id=table,
        activity_id=activity,
        experiment_id=experiment,
        grid_label=grid,
        project="CMIP6",
    )
except Exception as e:
    import traceback
    print(f"Search failed: {e}")
    traceback.print_exc()
    sys.exit(1)

if len(cat.df) == 0:
    print("No results found.")
    sys.exit(0)

# ---- Summarise results -----------------------------------------------------
models = sorted(cat.df['source_id'].unique())
institutions = sorted(cat.df['institution_id'].unique())

print("=" * 60)
print(f"  Variable:    {variable}")
print(f"  Experiment:  {experiment}")
print(f"  Total models found: {len(models)}")
print("=" * 60)
print()
print("Models:")
for m in models:
    print(f"  {m}")

print()
print("Institutions:")
for i in institutions:
    print(f"  {i}")

print()
# Ensemble count per model
print(f"{'Model':<30} {'# Ensembles'}")
print(f"{'-----':<30} {'----------'}")
for model in models:
    n = len(cat.df[cat.df['source_id'] == model])
    print(f"  {model:<28} {n}")

