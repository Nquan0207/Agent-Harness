#!/usr/bin/env bash
# Publishes the mock data to a public Hugging Face dataset. Needs `hf auth login` or HF_TOKEN.
set -euo pipefail
cd "$(dirname "$0")/.."
repo="${1:-Quan0207/ops-assistant-mock}"

hf repo create "$repo" --repo-type dataset --exist-ok
hf upload "$repo" src/agent_harness/data . --repo-type dataset --include "*.jsonl"
hf upload "$repo" docs/dataset_card.md README.md --repo-type dataset
echo "https://huggingface.co/datasets/$repo"
