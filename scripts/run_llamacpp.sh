#!/usr/bin/env bash
# Start a llama.cpp OpenAI-compatible server (CPU, Apple Silicon or small GPU).
# Install llama.cpp first:  macOS: brew install llama.cpp   |  others: https://github.com/ggml-org/llama.cpp (build or release binaries)
#
# Default: Qwen2.5-7B-Instruct, Q4_K_M quantization (~4.7 GB download, ~6 GB RAM), 16k context.
# Low-RAM machines (8 GB): MODEL=Qwen/Qwen2.5-3B-Instruct-GGUF:Q4_K_M ./scripts/run_llamacpp.sh
set -euo pipefail

MODEL="${MODEL:-Qwen/Qwen2.5-7B-Instruct-GGUF:Q4_K_M}"
CTX="${CTX:-16384}"
PORT="${PORT:-8080}"
NGL="${NGL:-99}"   # layers offloaded to GPU/Metal; set NGL=0 for pure CPU

# -hf downloads the GGUF from Hugging Face on first run and caches it.
# --jinja uses the model's own chat template.
exec llama-server -hf "$MODEL" --ctx-size "$CTX" --port "$PORT" -ngl "$NGL" --jinja --alias local-model
