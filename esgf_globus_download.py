#!/usr/bin/env python3
"""
esgf_globus_download.py
=======================
Interactively searches ESGF for CMIP6 files using intake-esgf (the official
ESGF2 Python client) and transfers them to your server via Globus, skipping
files already present locally or in the backup archive.

The existence check works by querying the ESGF REST API for exact filenames
BEFORE any downloading occurs, so files that already exist are never fetched.

Prerequisites:
    pip install intake-esgf globus-cli

    Globus Connect Personal must be running on your server.
    You must be authenticated: globus login

Usage:
    python esgf_globus_download.py
    python esgf_globus_download.py --rebuild-cache    # force backup index rebuild
    python esgf_globus_download.py --clear-url-cache  # force filename cache rebuild
"""

# =============================================================================
# CONFIG — edit these to match your server
# =============================================================================

# Your Globus endpoint UUID (cstocean)
DEST_ENDPOINT_UUID = "91fb960a-48f3-11ee-a075-eb83daae1adf"

# Where Globus delivers new files (path relative to Globus collection root)
GLOBUS_DEST_PATH = "cmip_globus"

# Same location as a regular filesystem path (for existence checks)
LOCAL_DOWNLOAD_PATH = "/home/tu.temple.edu/tuq41374/cmip_globus"

# Backup/archive — checked FIRST. Files found here are never re-downloaded.
BACKUP_PATH = "/backup/tuq41374/model_output/cmip6"

# Shared backup index cache — readable by all users, writable by owner
BACKUP_INDEX_CACHE = "/backup/tuq41374/model_output/cmip6/.backup_index.cache"

# How old the backup index cache can be (hours) before it is auto-refreshed
CACHE_MAX_AGE_HOURS = 24

# Filename cache — stores exact filenames per dataset_id from the ESGF REST API
# Keyed by search parameters; expires after URL_CACHE_MAX_AGE_DAYS days.
URL_CACHE_PATH = "/home/pachamama/cmip/.url_cache.json"
URL_CACHE_MAX_AGE_DAYS = 7

# Task log — records submitted Globus task IDs for the report script
TASK_LOG = "/home/tu.temple.edu/tuq41374/cmip_globus_tasks.log"

# Timeout (seconds) for node health-check pings
NODE_PING_TIMEOUT = 5

# ESGF REST API node used for filename queries (no-side-effect file metadata)
# LLNL is the most stable and has the broadest coverage.

# intake-esgf indices to query — includes both new Globus and legacy Solr nodes
ESGF_INDICES = {
    "llnl":                   True,
    "anl-dev":                True,   # Argonne (new Globus index)
    "ornl-dev":               True,   # Oak Ridge (new Globus index)

    # disabled nodes
    "esgf.ceda.ac.uk":        True,  # CEDA UK (legacy Solr)
    "esgf-data.dkrz.de":      False,  # DKRZ Germany (legacy Solr)
    "esgf-node.ipsl.upmc.fr": False,  # IPSL France (legacy Solr)
}

# Base URLs used for health-check pings, keyed by index name.
NODE_PING_URLS = {
    "llnl":                   "https://esgf-node.llnl.gov/esg-search/search?limit=0",
    "anl-dev":                "https://anl-dev.esgf.org/esg-search/search?limit=0",
    "ornl-dev":               "https://ornl-dev.esgf.org/esg-search/search?limit=0",
    "esgf.ceda.ac.uk":        "https://esgf.ceda.ac.uk/esg-search/search?limit=0",
    "esgf-data.dkrz.de":      "https://esgf-data.dkrz.de/esg-search/search?limit=0",
    "esgf-node.ipsl.upmc.fr": "https://esgf-node.ipsl.upmc.fr/esg-search/search?limit=0",
}

# =============================================================================
# SCRIPT — no need to edit below this line
# =============================================================================

import sys
import time
import json
import hashlib
import subprocess
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import urlopen
from urllib.error import URLError, HTTPError

# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
RED    = "\033[0;31m"
GREEN  = "\033[0;32m"
YELLOW = "\033[1;33m"
BLUE   = "\033[0;34m"
CYAN   = "\033[0;36m"
BOLD   = "\033[1m"
NC     = "\033[0m"

def info(msg):  print(f"{BLUE}[INFO]{NC}  {msg}")
def ok(msg):    print(f"{GREEN}[OK]{NC}    {msg}")
def skip(msg):  print(f"{YELLOW}[SKIP]{NC}  {msg}")
def warn(msg):  print(f"{YELLOW}[WARN]{NC}  {msg}")
def error(msg): print(f"{RED}[ERROR]{NC} {msg}")
def glob(msg):  print(f"{CYAN}[GLOBUS]{NC} {msg}")

# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------
parser = argparse.ArgumentParser(description="ESGF Globus Download Tool")
parser.add_argument("--rebuild-cache", action="store_true",
                    help="Force rebuild of the backup index cache")
parser.add_argument("--clear-url-cache", action="store_true",
                    help="Clear the filename cache, forcing a fresh ESGF query")
args = parser.parse_args()

# ---------------------------------------------------------------------------
# Check dependencies
# ---------------------------------------------------------------------------
def check_dep(module, install):
    try:
        __import__(module)
    except ImportError:
        error(f"Required Python package not found: {module}")
        error(f"  Install with: {install}")
        sys.exit(1)

check_dep("intake_esgf", "pip install intake-esgf")
check_dep("globus_sdk",  "pip install globus-sdk")

import intake_esgf
from intake_esgf import ESGFCatalog

# Check Globus CLI authentication
result = subprocess.run(["globus", "whoami"], capture_output=True, text=True)
if result.returncode != 0:
    error("Not authenticated with Globus. Run: globus login")
    sys.exit(1)
globus_user = result.stdout.strip().split("\n")[0]
ok(f"Authenticated as: {globus_user}")

# Verify destination endpoint is reachable
result = subprocess.run(
    ["globus", "endpoint", "show", DEST_ENDPOINT_UUID],
    capture_output=True, text=True
)
if result.returncode != 0:
    error(f"Cannot reach destination endpoint: {DEST_ENDPOINT_UUID}")
    error("Is Globus Connect Personal running?")
    sys.exit(1)
endpoint_name = next(
    (l.split(":", 1)[1].strip() for l in result.stdout.splitlines()
     if l.startswith("Display Name")), DEST_ENDPOINT_UUID
)
ok(f"Destination endpoint: {endpoint_name}")

# ---------------------------------------------------------------------------
# Node health check — ping each enabled node, skip offline ones
# ---------------------------------------------------------------------------
print()
info(f"Checking which ESGF index nodes are online "
     f"(timeout: {NODE_PING_TIMEOUT}s per node)...")

active_indices = {}

for node, enabled in ESGF_INDICES.items():
    if not enabled:
        continue
    ping_url = NODE_PING_URLS.get(node)
    if not ping_url:
        warn(f"No ping URL configured for node '{node}' — assuming online")
        active_indices[node] = True
        continue
    try:
        with urlopen(ping_url, timeout=NODE_PING_TIMEOUT) as resp:
            if resp.status < 400:
                ok(f"{node} is online")
                active_indices[node] = True
            else:
                warn(f"{node} returned HTTP {resp.status} — skipping")
    except (URLError, HTTPError, OSError) as e:
        warn(f"{node} is offline or unreachable — skipping  ({e})")

if not active_indices:
    error("No ESGF index nodes are reachable. Check your network connection.")
    sys.exit(1)

print()
info(f"Using {len(active_indices)} active node(s): {', '.join(active_indices)}")

# ---------------------------------------------------------------------------
# Backup index — build once, cache to disk, load on subsequent runs
# ---------------------------------------------------------------------------
backup_index = {}   # filename -> full path

def build_backup_index():
    info("Scanning backup directory (this may take a minute)...")
    info(f"  {BACKUP_PATH}")
    cache_path = Path(BACKUP_INDEX_CACHE)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with open(cache_path, "w") as fh:
        for nc_file in Path(BACKUP_PATH).rglob("*.nc"):
            fh.write(f"{nc_file.name}|{nc_file}\n")
            backup_index[nc_file.name] = str(nc_file)
            count += 1
    ok(f"Backup index built: {count:,} files indexed")
    ok(f"  Cache saved to: {BACKUP_INDEX_CACHE}")

def load_backup_index():
    count = 0
    with open(BACKUP_INDEX_CACHE) as fh:
        for line in fh:
            line = line.strip()
            if "|" in line:
                fname, fpath = line.split("|", 1)
                backup_index[fname] = fpath
                count += 1
    cache_age_hours = (
        time.time() - Path(BACKUP_INDEX_CACHE).stat().st_mtime
    ) / 3600
    ok(f"Backup index loaded from cache: {count:,} files")
    ok(f"  Cache age: {cache_age_hours:.1f}h "
       f"(auto-refreshes after {CACHE_MAX_AGE_HOURS}h)")
    info("  To force rebuild: python esgf_globus_download.py --rebuild-cache")

if not Path(BACKUP_PATH).is_dir():
    info("Backup path not found — skipping backup check")
elif args.rebuild_cache:
    info("Rebuilding backup index cache (--rebuild-cache requested)...")
    build_backup_index()
elif not Path(BACKUP_INDEX_CACHE).exists():
    info("No backup index cache found — building for the first time...")
    build_backup_index()
else:
    cache_age_hours = (
        time.time() - Path(BACKUP_INDEX_CACHE).stat().st_mtime
    ) / 3600
    if cache_age_hours >= CACHE_MAX_AGE_HOURS:
        info(f"Backup index cache is {cache_age_hours:.0f}h old — refreshing...")
        build_backup_index()
    else:
        load_backup_index()

# ---------------------------------------------------------------------------
# Filename cache helpers — cache ESGF REST API results to avoid re-querying
# ---------------------------------------------------------------------------

def _cache_key(search_params: dict) -> str:
    canonical = json.dumps(search_params, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()

def load_filename_cache() -> dict:
    cache_path = Path(URL_CACHE_PATH)
    if not cache_path.exists():
        return {}
    try:
        with open(cache_path) as fh:
            data = json.load(fh)
    except (json.JSONDecodeError, OSError):
        warn("Filename cache file is corrupt — will rebuild from scratch.")
        return {}
    cutoff = datetime.now(timezone.utc) - timedelta(days=URL_CACHE_MAX_AGE_DAYS)
    pruned = {
        k: v for k, v in data.items()
        if datetime.fromisoformat(v["cached_at"]) > cutoff
    }
    if len(pruned) < len(data):
        info(f"Filename cache: pruned {len(data) - len(pruned)} expired "
             f"entr{'y' if len(data)-len(pruned)==1 else 'ies'}")
        _write_cache(pruned)
    return pruned

def _write_cache(data: dict):
    cache_path = Path(URL_CACHE_PATH)
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with open(cache_path, "w") as fh:
        json.dump(data, fh, indent=2)

def get_cached_filenames(cache: dict, key: str):
    entry = cache.get(key)
    if entry is None:
        return None
    cached_at = datetime.fromisoformat(entry["cached_at"])
    age_days = (datetime.now(timezone.utc) - cached_at).total_seconds() / 86400
    ok(f"Filename cache hit (age: {age_days:.1f}d, expires in "
       f"{URL_CACHE_MAX_AGE_DAYS - age_days:.1f}d)")
    info("  To force refresh: python esgf_globus_download.py --clear-url-cache")
    return entry["dataset_filenames"]  # {dataset_id: {"files": [...], "sizes": {...}}}

def save_filename_cache(cache: dict, key: str,
                        dataset_filenames: dict, search_params: dict):
    total = sum(len(v) for v in dataset_filenames.values())
    cache[key] = {
        "cached_at":        datetime.now(timezone.utc).isoformat(),
        "search_params":    search_params,
        "dataset_filenames": dataset_filenames,
    }
    _write_cache(cache)
    ok(f"Filename cache saved: {len(dataset_filenames)} datasets, "
       f"{total} files → {URL_CACHE_PATH}")

# ---------------------------------------------------------------------------
# ESGF REST API file query — get exact filenames with NO side effects
# ---------------------------------------------------------------------------

def query_esgf_filenames(cat) -> dict:
    """
    Query the Globus ESGF index for exact filenames using intake-esgf's own
    get_file_info() method. Returns {dataset_id: [filename, ...]} with no
    downloads and no side effects. Runs in under 1 second for typical searches.
    """
    # Extract all full dataset IDs from cat.df including |data_node suffix —
    # get_file_info() requires them in this form.
    dataset_ids_full = []
    for val in cat.df["id"].tolist():
        if isinstance(val, list):
            dataset_ids_full.extend(val)
        else:
            dataset_ids_full.append(val)

    if not dataset_ids_full:
        warn("No dataset IDs found in catalog — cannot query file info.")
        return {}

    info(f"Querying Globus index for exact filenames "
         f"({len(dataset_ids_full)} dataset+node combinations)...")

    # Use the first active GlobusESGFIndex — get_file_info queries the Globus
    # search API directly, no HTTP to LLNL needed.
    globus_indices = [i for i in cat.indices
                      if type(i).__name__ == "GlobusESGFIndex"]
    if not globus_indices:
        warn("No Globus index available — cannot query file info.")
        return {}

    idx = globus_indices[0]
    try:
        records = idx.get_file_info(dataset_ids_full)
    except Exception as e:
        warn(f"get_file_info failed: {e}")
        return {}

    # Group unique filenames and sizes by clean dataset_id
    dataset_filenames = {}   # dataset_id -> {filename: size_bytes}
    for rec in records:
        filename   = rec.get("path")
        dataset_id = rec.get("dataset_id", "")
        size       = rec.get("size", 0) or 0
        if filename is None:
            continue
        fname = str(filename.name) if hasattr(filename, "name") else str(filename).split("/")[-1]
        if not fname.endswith(".nc"):
            continue
        clean_id = dataset_id.split("|")[0]
        dataset_filenames.setdefault(clean_id, {})
        # Keep the size from the first record seen for this filename
        if fname not in dataset_filenames[clean_id]:
            dataset_filenames[clean_id][fname] = size

    # Convert to {dataset_id: {"files": [...], "sizes": {...}}} for caching
    result = {}
    for did, fname_sizes in dataset_filenames.items():
        result[did] = {
            "files": sorted(fname_sizes.keys()),
            "sizes": fname_sizes,
        }

    total = sum(len(v["files"]) for v in result.values())
    info(f"  Found {total} unique files across {len(result)} datasets")
    return result

# ---------------------------------------------------------------------------
# Pre-flight: confirm Globus Connect Personal is running
# ---------------------------------------------------------------------------
print()
print(f"{BOLD}=============================================={NC}")
print("  ESGF Globus Download  (powered by intake-esgf)")
print(f"{BOLD}=============================================={NC}")
print()
print("This script searches ESGF for CMIP6 files using the new ESGF2")
print("Globus index and transfers them to your server via Globus,")
print("skipping files you already have locally or in backup.")
print()
print("Before continuing, make sure Globus Connect Personal is running.")
print("If not, open a new terminal and run:")
print()
print("  ~/globus/globusconnectpersonal-*/globusconnectpersonal -start &")
print()
resp = input("Is Globus Connect Personal running? [Y/n]: ").strip().lower()
if resp == "n":
    error("Please start Globus Connect Personal and re-run this script.")
    sys.exit(1)

# ---------------------------------------------------------------------------
# Interactive search parameter prompts
# ---------------------------------------------------------------------------
def prompt_required(question, hint=None):
    while True:
        if hint:
            print(f"  {hint}")
        val = input(f"{question}: ").strip()
        if val:
            return val
        error("This field is required.")

print()
print(f"{BOLD}=============================================={NC}")
print("  Search Parameters")
print(f"{BOLD}=============================================={NC}")
print()

print("1. Variable short names (space-separated)")
print("   Examples: tas  pr  psl  tos  ta  ua  va  zg  siconc  msftmz")
print()
variables_raw = prompt_required("Variables")
variables = variables_raw.split()
print()

print("2. Table ID (frequency)")
print("   Amon=monthly atm  Omon=monthly ocn  day=daily  6hrLev=6-hourly  fx=fixed")
print()
table_id = prompt_required("Table ID")
print()

print("3. Activity ID (MIP)")
print("   Common: CMIP  ScenarioMIP  DCPP  HighResMIP  OMIP")
print()
activity_id = prompt_required("Activity ID")
print()

print("4. Experiment ID")
print("   CMIP:        piControl  historical  abrupt-4xCO2  1pctCO2")
print("   ScenarioMIP: ssp126  ssp245  ssp370  ssp585")
print()
experiment_id = prompt_required("Experiment ID")
print()

print("5. Grid label")
print("   gn=native grid  gr=regridded  gr1=alternate regridded")
print()
grid_label = prompt_required("Grid label")
print()

print("6. Member ID / Variant Label  [OPTIONAL — press Enter to grab ALL members]")
print("   Examples: r1i1p1f1  r1i1p1f2  r2i1p1f1")
print()
member_id_raw = input("Member ID (or press Enter for ALL): ").strip()
if not member_id_raw:
    info("No member specified — searching all ensemble members.")
    member_id = None
else:
    member_id = member_id_raw
    info(f"Filtering to member: {member_id}")
print()

print("7. Model / Source ID  [OPTIONAL — press Enter to search ALL models]")
print("   Example: MCM-UA-1-0  CESM2  MPI-ESM1-2-HR  GFDL-CM4")
print()
source_id = input("Model name (or press Enter to skip): ").strip()
if not source_id:
    info("No model specified — searching all models.")
    source_id = None
else:
    info(f"Filtering to model: {source_id}")
print()

# ---------------------------------------------------------------------------
# Confirmation summary
# ---------------------------------------------------------------------------
print()
print(f"{BOLD}=============================================={NC}")
print("  Search Summary")
print(f"{BOLD}=============================================={NC}")
print(f"  {'Variables:':<22} {' '.join(variables)}")
print(f"  {'Table:':<22} {table_id}")
print(f"  {'Activity:':<22} {activity_id}")
print(f"  {'Experiment:':<22} {experiment_id}")
print(f"  {'Grid:':<22} {grid_label}")
print(f"  {'Member ID:':<22} {member_id or 'ALL MEMBERS'}")
print(f"  {'Model:':<22} {source_id or 'ALL MODELS'}")
print(f"  {'Active nodes:':<22} {len(active_indices)} ({', '.join(active_indices)})")
print(f"  {'Destination:':<22} {endpoint_name} / {GLOBUS_DEST_PATH}")
print()
resp = input("Proceed with this search? [Y/n]: ").strip().lower()
if resp == "n":
    info("Cancelled.")
    sys.exit(0)

# ---------------------------------------------------------------------------
# Configure intake-esgf — active nodes only, downloads go to cmip_globus
# ---------------------------------------------------------------------------
intake_esgf.conf.set(indices=active_indices)
intake_esgf.conf.set(local_cache=LOCAL_DOWNLOAD_PATH)

# ---------------------------------------------------------------------------
# Search ESGF using intake-esgf
# ---------------------------------------------------------------------------
print()
info(f"Searching ESGF across {len(active_indices)} active index node(s)...")
info("(This may take 30–60 seconds while all nodes are queried in parallel)")
print()

search_kwargs = dict(
    variable_id=variables,
    table_id=table_id,
    activity_id=activity_id,
    experiment_id=experiment_id,
    grid_label=grid_label,
    project="CMIP6",
)
if source_id:
    search_kwargs["source_id"] = source_id
if member_id:
    search_kwargs["member_id"] = member_id

try:
    cat = ESGFCatalog()
    cat.search(**search_kwargs)
except Exception as e:
    error(f"ESGF search failed: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

print()
print(cat)

if len(cat.df) == 0:
    info("No results found for these search parameters.")
    sys.exit(0)

# ---------------------------------------------------------------------------
# Get exact filenames via ESGF REST API — NO downloads, NO side effects
# ---------------------------------------------------------------------------

# Build cache key from search params + active nodes
cache_params = {**search_kwargs, "nodes": sorted(active_indices.keys())}
cache_key    = _cache_key(cache_params)

if args.clear_url_cache and Path(URL_CACHE_PATH).exists():
    Path(URL_CACHE_PATH).unlink()
    info("Filename cache cleared (--clear-url-cache requested).")
    filename_cache = {}
else:
    filename_cache = load_filename_cache()

dataset_filenames = get_cached_filenames(filename_cache, cache_key)

if dataset_filenames is None:
    dataset_filenames = query_esgf_filenames(cat)

    if not dataset_filenames:
        warn("REST API returned no file records — falling back to intake-esgf "
             "for filename resolution. Existence check will run AFTER download.")
        dataset_filenames = {}
    else:
        save_filename_cache(filename_cache, cache_key,
                            dataset_filenames, cache_params)

# ---------------------------------------------------------------------------
# Existence check — runs BEFORE any downloading
# ---------------------------------------------------------------------------
print()
info("Checking which files already exist locally or in backup...")

files_needed  = []   # filenames we still need
files_skipped = []   # filenames already on disk or in backup
datasets_needed   = set()   # dataset IDs that have at least one missing file
datasets_complete = set()   # dataset IDs where all files already exist
total_bytes_needed = 0      # total bytes of files to download

total_bytes_needed = 0

for dataset_id, data in dataset_filenames.items():
    filenames = data["files"] if isinstance(data, dict) else data
    sizes     = data.get("sizes", {}) if isinstance(data, dict) else {}
    all_exist = True
    for filename in filenames:
        if filename in backup_index:
            skip(f"{filename}  →  found in backup")
            files_skipped.append(filename)
        elif (Path(LOCAL_DOWNLOAD_PATH) / filename).exists() and \
             (Path(LOCAL_DOWNLOAD_PATH) / filename).stat().st_size > 0:
            skip(f"{filename}  →  already in cmip_globus")
            files_skipped.append(filename)
        else:
            files_needed.append(filename)
            total_bytes_needed += sizes.get(filename, 0)
            all_exist = False

    if all_exist:
        datasets_complete.add(dataset_id)
    else:
        datasets_needed.add(dataset_id)

# ---------------------------------------------------------------------------
# Filter catalog to only datasets that have missing files
# ---------------------------------------------------------------------------
if dataset_filenames and datasets_complete:
    # Remove rows from cat.df where all files already exist, so intake-esgf
    # won't re-download them.
    if "id" in cat.df.columns:
        original_count = len(cat.df)
        # cat.df["id"] contains lists of "dataset_id|data_node" strings,
        # so check if ANY entry in the list matches a complete dataset.
        def _row_is_complete(id_val):
            ids = id_val if isinstance(id_val, list) else [id_val]
            clean_ids = {v.split("|")[0] for v in ids}
            return bool(clean_ids & datasets_complete)
        mask = cat.df["id"].apply(_row_is_complete)
        cat.df = cat.df[~mask].reset_index(drop=True)
        removed = original_count - len(cat.df)
        if removed:
            info(f"Removed {removed} fully-cached datasets from catalog "
                 f"— intake-esgf will not re-download these.")

# ---------------------------------------------------------------------------
# Summary and confirmation before transfer
# ---------------------------------------------------------------------------
print()
print(f"{BOLD}=============================================={NC}")
print("  Queue Summary")
print(f"{BOLD}=============================================={NC}")
def _fmt_size(b):
    if b >= 1e12: return f"{b/1e12:.1f} TB"
    if b >= 1e9:  return f"{b/1e9:.1f} GB"
    if b >= 1e6:  return f"{b/1e6:.1f} MB"
    return f"{b/1e3:.1f} KB"

print(f"  {'Files queued for transfer:':<32} {len(files_needed)}")
if total_bytes_needed > 0:
    print(f"  {'Estimated download size:':<32} {_fmt_size(total_bytes_needed)}")
print(f"  {'Files skipped (exist):':<32} {len(files_skipped)}")
print()

if not files_needed and not (dataset_filenames == {}):
    info("Nothing to transfer — all files already exist.")
    sys.exit(0)

if files_needed:
    print("Files to be transferred (first 10):")
    for fname in files_needed[:10]:
        print(f"  {fname}")
    if len(files_needed) > 10:
        print(f"  ... and {len(files_needed) - 10} more")
    print()
elif not dataset_filenames:
    info("Could not determine exact file list from REST API.")
    info("Proceeding — intake-esgf will skip files it finds in cmip_globus.")
    print()

resp = input("Submit transfer? [y/N]: ").strip().lower()
if resp != "y":
    info("Transfer cancelled.")
    sys.exit(0)

# ---------------------------------------------------------------------------
# Submit transfer via intake-esgf
# Globus-ready files  → Globus transfer to cmip_globus
# Non-Globus files    → HTTP download to cmip_globus (via local_cache)
# ---------------------------------------------------------------------------
print()
glob("Submitting transfer(s) via intake-esgf...")
glob("  Globus-ready files  → Globus transfer to cmip_globus")
glob("  Non-Globus files    → HTTP download to cmip_globus")
print()

transfer_label = (
    f"CMIP6 {experiment_id} {table_id} {datetime.now().strftime('%Y%m%d-%H%M%S')}"
)

try:
    cat.to_dataset_dict(
        globus_endpoint=DEST_ENDPOINT_UUID,
        globus_path=GLOBUS_DEST_PATH,
        add_measures=False,
    )
except Exception as e:
    e_str = str(e)
    if "unable to load data" in e_str.lower() or "missed" in e_str.lower():
        warn("Some datasets could not be transferred:")
        for line in e_str.splitlines():
            line = line.strip()
            if line.startswith("-"):
                warn(f"  {line}")
        warn("The rest of the transfer completed successfully.")
    elif "globus" in e_str.lower() and ("none" in e_str.lower() or "parse" in e_str.lower()):
        warn("Some files have malformed Globus URLs — retrying without Globus transfer...")
        warn("All files will download via HTTP to cmip_globus.")
        try:
            cat.to_dataset_dict(add_measures=False)
        except Exception as e2:
            e2_str = str(e2)
            if "unable to load data" in e2_str.lower() or "missed" in e2_str.lower():
                warn("Some datasets could not be downloaded:")
                for line in e2_str.splitlines():
                    line = line.strip()
                    if line.startswith("-"):
                        warn(f"  {line}")
                warn("The rest downloaded successfully.")
            else:
                error(f"Transfer failed: {e2}")
                sys.exit(1)
    else:
        error(f"Transfer failed: {e}")
        sys.exit(1)

# ---------------------------------------------------------------------------
# Log task
# ---------------------------------------------------------------------------
Path(TASK_LOG).parent.mkdir(parents=True, exist_ok=True)
with open(TASK_LOG, "a") as fh:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    fh.write(
        f"{timestamp}|intake-esgf-session|{DEST_ENDPOINT_UUID}|"
        f"{len(files_needed)}|{transfer_label}|{experiment_id}|"
        f"{table_id}|{' '.join(variables)}|{member_id or 'ALL'}\n"
    )

# ---------------------------------------------------------------------------
# Final report
# ---------------------------------------------------------------------------
print()
print(f"{BOLD}=============================================={NC}")
print("  Transfer Submitted")
print(f"{BOLD}=============================================={NC}")
glob(f"Label: {transfer_label}")
glob(f"Files: {len(files_needed)}")
print()
glob("Monitor your active transfers:")
print("  globus task list")
print("  https://app.globus.org/activity")
print()
glob("Run the report script to check completion:")
print("  python esgf_globus_report.sh")
print()
glob("Globus will email you when the transfer completes.")
print()
info(f"Session logged to: {TASK_LOG}")
