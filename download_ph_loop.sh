#!/bin/bash

# Script to download phos (ocean surface pH) from CMIP6 — ALL ensemble members.
#
# phos : sea water pH at ocean surface — Omon or Obgcmon

SCENARIOS=(
    ssp119
    ssp126
    ssp245
    ssp370
    ssp434
    ssp460
    ssp534-over
    ssp585
)

# Table IDs phos may appear under (checked in order — first match wins)
TABLE_IDS=(
    Omon
    Obgcmon
    Emon
)

# All known ESGF Solr nodes
ALL_NODES=(
    "https://esgf-node.llnl.gov/esg-search/search"
    "https://esgf.ceda.ac.uk/esg-search/search"
    "https://esgf-data.dkrz.de/esg-search/search"
    "https://esgf-node.ipsl.upmc.fr/esg-search/search"
    "https://esgf-node.ornl.gov/esg-search/search"
)

PING_TIMEOUT=5

# ---------------------------------------------------------------------------
# Detect which nodes are online
# ---------------------------------------------------------------------------
echo "Checking which ESGF nodes are online..."
LIVE_NODES=()
for node in "${ALL_NODES[@]}"; do
    host=$(echo "$node" | grep -oP 'https://[^/]+')
    if curl -s --max-time $PING_TIMEOUT "${host}/esg-search/search?limit=0" -o /dev/null; then
        echo "  [OK]   $node"
        LIVE_NODES+=("$node")
    else
        echo "  [DOWN] $node"
    fi
done

if [ ${#LIVE_NODES[@]} -eq 0 ]; then
    echo "ERROR: No ESGF nodes are reachable. Check your network connection."
    exit 1
fi
echo "Using ${#LIVE_NODES[@]} live node(s)."
echo ""

# ---------------------------------------------------------------------------
# Query a facet across all live nodes and return the union of values
# ---------------------------------------------------------------------------
query_facet() {
    local facet=$1
    local params=$2
    local results=""

    for node in "${LIVE_NODES[@]}"; do
        local response
        response=$(curl -s --max-time 30 \
            "${node}?type=Dataset&project=CMIP6&format=application%2Fsolr%2Bjson&limit=0&facets=${facet}&${params}")
        if [ -z "$response" ]; then
            continue
        fi
        local vals
        vals=$(echo "$response" | python3 -c "
import sys, json
try:
    data = json.load(sys.stdin)
    counts = data.get('facet_counts', {}).get('facet_fields', {}).get('${facet}', [])
    vals = [counts[i] for i in range(0, len(counts), 2)]
    print('\n'.join(vals))
except Exception:
    pass
" 2>/dev/null)
        if [ -n "$vals" ]; then
            results=$(printf "%s\n%s" "$results" "$vals")
        fi
    done

    echo "$results" | sort -u | grep -v '^$'
}

# ---------------------------------------------------------------------------
# Query models that have phos across all live nodes and table IDs
# ---------------------------------------------------------------------------
query_models_for_phos() {
    local activity=$1
    local experiment=$2   # optional — pass "" to skip
    local results=""

    for table in "${TABLE_IDS[@]}"; do
        local params="variable_id=phos&table_id=${table}&activity_id=${activity}"
        if [ -n "$experiment" ]; then
            params="${params}&experiment_id=${experiment}"
        fi
        local vals
        vals=$(query_facet "source_id" "$params")
        if [ -n "$vals" ]; then
            results=$(printf "%s\n%s" "$results" "$vals")
        fi
    done

    echo "$results" | sort -u | grep -v '^$'
}

# ---------------------------------------------------------------------------
# For a given model, find which table_id it actually uses for phos
# Returns the first table that has data (Omon preferred over Obgcmon over Emon)
# ---------------------------------------------------------------------------
find_table_for_model() {
    local model=$1
    local activity=$2
    local experiment=$3

    for table in "${TABLE_IDS[@]}"; do
        local params="variable_id=phos&table_id=${table}&source_id=${model}&activity_id=${activity}&experiment_id=${experiment}"
        local count
        count=$(query_facet "source_id" "$params" | grep -c ".")
        if [ "$count" -gt 0 ]; then
            echo "$table"
            return
        fi
    done
    echo ""
}

# ---------------------------------------------------------------------------
# Find models with phos in both historical and ScenarioMIP
# ---------------------------------------------------------------------------
echo "Querying all live nodes for models with phos in historical..."
HIST_MODELS=$(query_models_for_phos "CMIP" "historical")

if [ -z "$HIST_MODELS" ]; then
    echo "ERROR: No historical models found for phos — check node availability."
    exit 1
fi
echo "Found $(echo "$HIST_MODELS" | wc -l) models with historical phos"

echo "Querying all live nodes for models with phos in ScenarioMIP..."
SCEN_MODELS=$(query_models_for_phos "ScenarioMIP" "")

if [ -z "$SCEN_MODELS" ]; then
    echo "ERROR: No ScenarioMIP models found for phos — check node availability."
    exit 1
fi
echo "Found $(echo "$SCEN_MODELS" | wc -l) models with ScenarioMIP phos"

# Intersection: models with BOTH historical and ScenarioMIP
MODELS=$(comm -12 \
    <(echo "$HIST_MODELS" | sort) \
    <(echo "$SCEN_MODELS" | sort))

echo ""
echo "Models with BOTH historical and ScenarioMIP phos:"
echo "$MODELS"
echo "Total: $(echo "$MODELS" | wc -l) models"
echo ""

# ---------------------------------------------------------------------------
# Download historical phos for each qualifying model (ALL members)
# ---------------------------------------------------------------------------
for model in $MODELS; do
    echo "=============================================="
    echo "  phos | $model | historical | ALL members"
    echo "=============================================="

    TABLE=$(find_table_for_model "$model" "CMIP" "historical")
    if [ -z "$TABLE" ]; then
        echo "WARNING: Could not determine table_id for $model phos historical — skipping"
        continue
    fi
    echo "  Table ID: $TABLE"

    # Empty member ID string → esgf_globus_download.py grabs ALL members
    printf "Y\nphos\n${TABLE}\nCMIP\nhistorical\ngn\n\n${model}\nY\ny\n" | python ~/cmip_globus/esgf_globus_download.py
    echo "=== Done with $model phos historical (all members, $TABLE) ==="
    sleep 5
done

# ---------------------------------------------------------------------------
# Download ScenarioMIP phos for each qualifying model x scenario (ALL members)
# ---------------------------------------------------------------------------
for model in $MODELS; do
    for scenario in "${SCENARIOS[@]}"; do
        echo "=============================================="
        echo "  phos | $model | $scenario | ALL members"
        echo "=============================================="

        TABLE=$(find_table_for_model "$model" "ScenarioMIP" "$scenario")
        if [ -z "$TABLE" ]; then
            echo "WARNING: Could not determine table_id for $model phos ${scenario} — skipping"
            continue
        fi
        echo "  Table ID: $TABLE"

        # Empty member ID string → esgf_globus_download.py grabs ALL members
        printf "Y\nphos\n${TABLE}\nScenarioMIP\n${scenario}\ngn\n\n${model}\nY\ny\n" | python ~/cmip_globus/esgf_globus_download.py
        echo "=== Done with $model phos ${scenario} (all members, $TABLE) ==="
        sleep 5
    done
done

echo "All models and scenarios complete!"
