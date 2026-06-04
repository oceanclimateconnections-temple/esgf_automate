#!/bin/bash

MODELS=(
    ACCESS-CM2
    ACCESS-ESM1-5
    AWI-CM-1-1-MR
    AWI-ESM-1-1-LR
    BCC-CSM2-MR
    BCC-ESM1
    CAMS-CSM1-0
    CAS-ESM2-0
    CESM2
    CESM2-FV2
    CESM2-WACCM
    CESM2-WACCM-FV2
    CIESM
    CMCC-CM2-HR4
    CMCC-CM2-SR5
    CMCC-ESM2
    CNRM-CM6-1
    CNRM-CM6-1-HR
    CNRM-ESM2-1
    CanESM5
    CanESM5-1
    CanESM5-CanOE
    EC-Earth3
    EC-Earth3-AerChem
    EC-Earth3-CC
    EC-Earth3-Veg
    EC-Earth3-Veg-LR
    FGOALS-f3-L
    FGOALS-g3
    FIO-ESM-2-0
    GFDL-CM4
    GFDL-ESM4
    GISS-E2-1-G
    GISS-E2-1-G-CC
    GISS-E2-1-H
    GISS-E2-2-G
    GISS-E2-2-H
    GISS-E3-G
    HadGEM3-GC31-LL
    HadGEM3-GC31-MM
    ICON-ESM-LR
    IITM-ESM
    IPSL-CM5A2-INCA
    IPSL-CM6A-LR
    IPSL-CM6A-LR-INCA
    MCM-UA-1-0
    MIROC-ES2H
    MIROC-ES2L
    MIROC6
    MPI-ESM-1-2-HAM
    MPI-ESM1-2-HR
    MPI-ESM1-2-LR
    MRI-ESM2-0
    NESM3
    NorCPM1
    NorESM2-LM
    NorESM2-MM
    SAM0-UNICON
    TaiESM1
    UKESM1-0-LL
    UKESM1-1-LL
)

for model in "${MODELS[@]}"; do
    echo "=============================================="
    echo "  Downloading tos for: $model"
    echo "=============================================="
    printf "Y\ntos\nOmon\nCMIP\nhistorical\ngn\n${model}\nY\ny\n" | python ~/cmip_globus/esgf_globus_download.py
    echo "=== Done with $model ==="
    sleep 5
done

echo "All models complete!"
