#!/bin/bash

# Script to download msftmz and msftyz from CMIP6 (ALL ensemble members)
# These variables appear under either Omon or Emon depending on the model,
# so we search both table IDs and take the union.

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

# Variables to download — both overturning streamfunction variants
VARIABLES=(
    msftmz
    msftyz
)

# Table IDs these variables may appear under
TABLE_IDS=(
    Omon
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
# Query models that have a given variable across all live nodes and table IDs
# Returns union across all nodes AND table IDs
# ---------------------------------------------------------------------------
query_models_for_var() {
    local variable=$1
    local activity=$2
    local experiment=$3   # optional — pass "" to skip
    local results=""

    for table in "${TABLE_IDS[@]}"; do
        local params="variable_id=${variable}&table_id=${table}&activity_id=${activity}"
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
# For a given model+variable, find which table_id it actually uses
# Returns the first table that has data (Omon preferred over Emon)
# ---------------------------------------------------------------------------
find_table_for_model() {
    local model=$1
    local variable=$2
    local activity=$3
    local experiment=$4

    for table in "${TABLE_IDS[@]}"; do
        local params="variable_id=${variable}&table_id=${table}&source_id=${model}&activity_id=${activity}&experiment_id=${experiment}"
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
# Main: loop over each variable
# ---------------------------------------------------------------------------
for VAR in "${VARIABLES[@]}"; do
    echo "############################################################"
    echo "  Processing variable: $VAR  (ALL ensemble members)"
    echo "############################################################"
    echo ""

    echo "Querying all live nodes for models with ${VAR} in historical..."
    HIST_MODELS=$(query_models_for_var "$VAR" "CMIP" "historical")

    if [ -z "$HIST_MODELS" ]; then
        echo "WARNING: No historical models found for ${VAR} — skipping variable."
        continue
    fi
    echo "Found $(echo "$HIST_MODELS" | wc -l) models with historical ${VAR}"

    echo "Querying all live nodes for models with ${VAR} in ScenarioMIP..."
    SCEN_MODELS=$(query_models_for_var "$VAR" "ScenarioMIP" "")

    if [ -z "$SCEN_MODELS" ]; then
        echo "WARNING: No ScenarioMIP models found for ${VAR} — skipping variable."
        continue
    fi
    echo "Found $(echo "$SCEN_MODELS" | wc -l) models with ScenarioMIP ${VAR}"

    # Intersection: models with BOTH historical and ScenarioMIP
    MODELS=$(comm -12 \
        <(echo "$HIST_MODELS" | sort) \
        <(echo "$SCEN_MODELS" | sort))

    echo ""
    echo "Models with BOTH historical and ScenarioMIP ${VAR}:"
    echo "$MODELS"
    echo "Total: $(echo "$MODELS" | wc -l) models"
    echo ""

    # -----------------------------------------------------------------------
    # Download historical for each qualifying model (ALL members)
    # -----------------------------------------------------------------------
    for model in $MODELS; do
        echo "=============================================="
        echo "  ${VAR} | $model | historical | ALL members"
        echo "=============================================="

        TABLE=$(find_table_for_model "$model" "$VAR" "CMIP" "historical")
        if [ -z "$TABLE" ]; then
            echo "WARNING: Could not determine table_id for $model ${VAR} historical — skipping"
            continue
        fi
        echo "  Table ID: $TABLE"

        # Empty member ID string → esgf_globus_download.py grabs ALL members
        printf "Y\n${VAR}\n${TABLE}\nCMIP\nhistorical\ngn\n\n${model}\nY\ny\n" | python ~/cmip_globus/esgf_globus_download.py
        echo "=== Done with $model ${VAR} historical (all members, $TABLE) ==="
        sleep 5
    done

    # -----------------------------------------------------------------------
    # Download ScenarioMIP for each qualifying model x scenario (ALL members)
    # -----------------------------------------------------------------------
    for model in $MODELS; do
        for scenario in "${SCENARIOS[@]}"; do
            echo "=============================================="
            echo "  ${VAR} | $model | $scenario | ALL members"
            echo "=============================================="

            TABLE=$(find_table_for_model "$model" "$VAR" "ScenarioMIP" "$scenario")
            if [ -z "$TABLE" ]; then
                echo "WARNING: Could not determine table_id for $model ${VAR} ${scenario} — skipping"
                continue
            fi
            echo "  Table ID: $TABLE"

            # Empty member ID string → esgf_globus_download.py grabs ALL members
            printf "Y\n${VAR}\n${TABLE}\nScenarioMIP\n${scenario}\ngn\n\n${model}\nY\ny\n" | python ~/cmip_globus/esgf_globus_download.py
            echo "=== Done with $model ${VAR} ${scenario} (all members, $TABLE) ==="
            sleep 5
        done
    done

    echo ""
    echo "Finished all downloads for ${VAR}."
    echo ""
done

echo "All variables, models, and scenarios complete!"
