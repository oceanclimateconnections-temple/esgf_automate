#!/bin/bash
# cleanup_temp_files.sh
# Finds and removes incomplete HTTP download temp files (*.nc*) that were
# left behind by suspended or interrupted intake-esgf download sessions.
# These files have .nc in the name but do not end cleanly in .nc
#
# Usage:
#   bash cleanup_temp_files.sh          # dry run — shows what would be deleted
#   bash cleanup_temp_files.sh --execute # actually delete the files

SEARCH_DIR="${HOME}/cmip_globus/CMIP6"
DRY_RUN=true

if [ "$1" == "--execute" ]; then
    DRY_RUN=false
fi

if $DRY_RUN; then
    echo "DRY RUN — no files will be deleted. Pass --execute to delete for real."
    echo ""
fi

# Find all files that contain .nc in the name but don't end in .nc
mapfile -t TEMP_FILES < <(find "$SEARCH_DIR" -type f -name "*.nc*" ! -name "*.nc")

if [ ${#TEMP_FILES[@]} -eq 0 ]; then
    echo "No temp files found — nothing to clean up."
    exit 0
fi

echo "Found ${#TEMP_FILES[@]} temp file(s):"
echo ""

deleted=0
errors=0

for f in "${TEMP_FILES[@]}"; do
    size=$(du -sh "$f" 2>/dev/null | cut -f1)
    echo "  [DELETE] $f  ($size)"
    if ! $DRY_RUN; then
        if rm "$f"; then
            ((deleted++))
        else
            echo "  [ERROR] Could not delete: $f"
            ((errors++))
        fi
    else
        ((deleted++))
    fi
done

echo ""
echo "================================================"
if $DRY_RUN; then
    echo "  Would delete: ${deleted} temp files"
else
    echo "  Deleted:      ${deleted} temp files"
    echo "  Errors:       ${errors}"
fi
echo "================================================"

if $DRY_RUN && [ $deleted -gt 0 ]; then
    echo ""
    echo "Run with --execute to delete these files."
fi

if ! $DRY_RUN && [ $errors -eq 0 ] && [ $deleted -gt 0 ]; then
    echo ""
    echo "Cleaning up empty directories..."
    find "$SEARCH_DIR" -type d -empty -delete
    echo "Done."
fi
