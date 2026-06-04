#!/usr/bin/env python3
"""
migrate_esgf_to_backup_new.py
=========================
Moves .nc files from ~/.esgf/CMIP6/... to the backup directory using the
local naming convention:

  ~/.esgf/CMIP6/{activity}/{institution}/{source_id}/{experiment_id}/
          {member_id}/{table_id}/{variable_id}/{grid}/v{version}/{file}.nc

  → /backup/tuq41374/model_output/cmip6/{experiment_id}/{source_id}/
            {member_id}/{table_id}/{variable_id}/{file}.nc

Where source_id is lowercased and hyphens are replaced with underscores.

Before moving any file, the script cross-references the ESGF URL cache
(written by esgf_globus_download.py) to verify the file size on disk matches
the expected size from ESGF. Files that are zero-size or smaller than expected
are flagged as incomplete and skipped — they will not be moved to backup until
a complete transfer is confirmed.

Usage:
    python migrate_esgf_to_backup_new.py           # dry run (no files moved)
    python migrate_esgf_to_backup_new.py --execute  # actually move files
    python migrate_esgf_to_backup_new.py --skip-size-check  # skip size verification
"""

import sys
import json
import shutil
import argparse
from pathlib import Path
from datetime import datetime, timezone, timedelta

# =============================================================================
# CONFIG
# =============================================================================
ESGF_CACHE   = Path.home() / "cmip_globus" / "CMIP6"
BACKUP_ROOT  = Path("/backup/tuq41374/model_output/cmip6")

# Same URL cache path as in esgf_globus_download.py
URL_CACHE_PATH     = Path("/home/pachamama/cmip/.url_cache.json")
URL_CACHE_MAX_DAYS = 7

# How closely the file size must match: 0.99 = within 1%
SIZE_TOLERANCE = 0.99

# =============================================================================
# SCRIPT
# =============================================================================

parser = argparse.ArgumentParser()
parser.add_argument("--execute", action="store_true",
                    help="Actually move files (default is dry run)")
parser.add_argument("--skip-size-check", action="store_true",
                    help="Skip ESGF size verification (not recommended)")
args = parser.parse_args()

dry_run = not args.execute

if dry_run:
    print("DRY RUN — no files will be moved. Pass --execute to move for real.")
    print()

# ---------------------------------------------------------------------------
# Load URL cache and build flat filename → expected_size lookup
# ---------------------------------------------------------------------------
expected_sizes = {}   # filename (str) → expected size in bytes (int)

if not args.skip_size_check:
    if not URL_CACHE_PATH.exists():
        print(f"[WARN] URL cache not found at {URL_CACHE_PATH}")
        print("       Size verification will be skipped for all files.")
        print("       Run esgf_globus_download.py first to populate the cache,")
        print("       or pass --skip-size-check to move without verification.")
        print()
    else:
        try:
            with open(URL_CACHE_PATH) as fh:
                cache_data = json.load(fh)

            cutoff = datetime.now(timezone.utc) - timedelta(days=URL_CACHE_MAX_DAYS)
            n_datasets = 0
            n_files    = 0

            for key, entry in cache_data.items():
                try:
                    cached_at = datetime.fromisoformat(entry["cached_at"])
                    if cached_at < cutoff:
                        continue
                except (KeyError, ValueError):
                    continue

                dataset_filenames = entry.get("dataset_filenames", {})
                for dataset_id, data in dataset_filenames.items():
                    if isinstance(data, dict):
                        sizes = data.get("sizes", {})
                        for fname, size in sizes.items():
                            if size and size > 0:
                                expected_sizes[fname] = size
                                n_files += 1
                        n_datasets += 1

            print(f"[INFO] URL cache loaded: {n_files:,} file sizes across "
                  f"{n_datasets:,} datasets")
            if not expected_sizes:
                print("[WARN] No file sizes found in cache — size check will "
                      "be skipped. Re-run esgf_globus_download.py to refresh.")
            print()

        except (json.JSONDecodeError, OSError) as e:
            print(f"[WARN] Could not read URL cache: {e}")
            print("       Size verification will be skipped.")
            print()
else:
    print("[WARN] --skip-size-check specified — files will be moved without "
          "verifying transfer completeness.")
    print()

def check_file_size(nc_file: Path) -> tuple:
    """
    Returns (ok, reason).
    ok=True means the file is safe to move.
    ok=False means it should be skipped with the given reason.
    """
    actual_size = nc_file.stat().st_size

    if actual_size == 0:
        return False, "zero-byte file (transfer likely failed)"

    if args.skip_size_check or not expected_sizes:
        return True, ""

    fname = nc_file.name
    if fname not in expected_sizes:
        return True, "size unverified (not in URL cache)"

    expected = expected_sizes[fname]
    if actual_size < int(expected * SIZE_TOLERANCE):
        pct = actual_size / expected * 100
        return False, (f"incomplete transfer — "
                       f"{actual_size:,} / {expected:,} bytes ({pct:.1f}%)")

    return True, ""

# ---------------------------------------------------------------------------
# Warn about any in-progress HTTP downloads (temp files like .ncpigz*)
# These are never moved but we flag them clearly upfront
# ---------------------------------------------------------------------------
temp_files = [f for f in ESGF_CACHE.rglob("*")
              if ".nc" in f.name and f.suffix != ".nc"]
if temp_files:
    print(f"[WARN] {len(temp_files)} file(s) are currently downloading "
          f"(temp suffix detected):")
    for tf in temp_files:
        print(f"         {tf.name}")
    print("       These will NOT be moved. Wait for downloads to complete "
          "before re-running.")
    print()

# ---------------------------------------------------------------------------
# Main migration loop
# ---------------------------------------------------------------------------
moved      = 0
skipped    = 0
deleted    = 0
incomplete = 0
unverified = 0
errors     = 0

for nc_file in sorted(ESGF_CACHE.rglob("*")):
    # Only process clean .nc files — skip temp files like .ncpigz6j2q
    if nc_file.suffix != ".nc" or not nc_file.is_file():
        continue

    # Expected structure under CMIP6/:
    # {activity}/{institution}/{source_id}/{experiment_id}/
    # {member_id}/{table_id}/{variable_id}/{grid}/{version}/{filename}
    parts = nc_file.relative_to(ESGF_CACHE).parts

    if len(parts) != 10:
        print(f"  [SKIP] Unexpected path depth ({len(parts)} parts): {nc_file}")
        skipped += 1
        continue

    activity, institution, source_id, experiment_id, \
        member_id, table_id, variable_id, grid, version = parts[:-1]
    filename = parts[-1]

    # Convert source_id to backup convention: lowercase, hyphens → underscores
    source_id_conv = source_id.lower().replace("-", "_")

    dest_dir  = (BACKUP_ROOT / experiment_id / source_id_conv /
                 member_id / table_id / variable_id)
    dest_file = dest_dir / filename

    # If already on backup, just delete the local copy (no size check needed)
    if dest_file.exists():
        print(f"  [DELETE] Already on backup, removing local copy: {nc_file.name}")
        if not dry_run:
            try:
                nc_file.unlink()
                deleted += 1
            except Exception as e:
                print(f"  [ERROR] Could not delete {nc_file}: {e}")
                errors += 1
        else:
            deleted += 1
        continue

    # Size / completeness check before moving
    ok, reason = check_file_size(nc_file)

    if not ok:
        print(f"  [INCOMPLETE] {nc_file.name}")
        print(f"               {reason}")
        incomplete += 1
        continue

    if reason:  # unverified but not blocked
        print(f"  [MOVE*] {nc_file.name}  ({reason})")
        unverified += 1
    else:
        print(f"  [MOVE] {nc_file.name}")

    print(f"      → {dest_file}")

    if not dry_run:
        try:
            dest_dir.mkdir(parents=True, exist_ok=True)
            shutil.move(str(nc_file), str(dest_file))
            moved += 1
        except Exception as e:
            print(f"  [ERROR] {e}")
            errors += 1
    else:
        moved += 1

print()
print("=" * 60)
if dry_run:
    print(f"  Would move:   {moved:>6} files")
    print(f"  Would delete: {deleted:>6} files (already on backup)")
else:
    print(f"  Moved:        {moved:>6} files")
    print(f"  Deleted:      {deleted:>6} files (already on backup)")
print(f"  Incomplete:   {incomplete:>6} files (transfer not complete — NOT moved)")
print(f"  Unverified:   {unverified:>6} files (moved, size not in cache)")
print(f"  Skipped:      {skipped:>6} files (unexpected structure)")
print(f"  Errors:       {errors:>6}")
print("=" * 60)

if incomplete > 0:
    print()
    print(f"[WARN] {incomplete} file(s) were skipped due to incomplete transfers.")
    print("       Check your Globus transfer status and re-run once complete:")
    print("         globus task list")
    print("         https://app.globus.org/activity")

if dry_run and (moved > 0 or deleted > 0):
    print()
    print("Run with --execute to perform the move and deletions.")

if not dry_run and errors == 0 and moved > 0:
    print()
    print("All complete files moved successfully.")
    print()
    print("Cleaning up empty directories...")
    removed_dirs = 0
    for dirpath in sorted(ESGF_CACHE.rglob("*"), reverse=True):
        if dirpath.is_dir():
            try:
                dirpath.rmdir()
                removed_dirs += 1
            except OSError:
                pass
    try:
        ESGF_CACHE.rmdir()
        removed_dirs += 1
    except OSError:
        pass
    print(f"Removed {removed_dirs} empty directories.")
    remaining = list(ESGF_CACHE.rglob("*.nc")) if ESGF_CACHE.exists() else []
    if remaining:
        print(f"Note: {len(remaining)} .nc files remain "
              f"(incomplete, skipped, or errored).")
    elif ESGF_CACHE.exists():
        print(f"Note: {ESGF_CACHE} still exists but contains no .nc files.")
    else:
        print(f"Directory {ESGF_CACHE} fully removed.")
