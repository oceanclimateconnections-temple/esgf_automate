#!/bin/bash

for exp_dir in /backup/tuq41374/model_output/cmip6/*/; do
    exp=$(basename "$exp_dir")
    files=$(find "$exp_dir" -path "*snc*" -name "*.nc")
    if [ -z "$files" ]; then
        echo "No snc files found for $exp, skipping..."
        continue
    fi
    find "$exp_dir" -path "*snc*" -name "*.nc" -print0 | \
    tar -czvf ~/${exp}_snc_files.tar.gz --null -T - --transform 's|^/||'
    echo "Created ${exp}_snc_files.tar.gz"
done
