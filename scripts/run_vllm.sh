#!/usr/bin/env bash
# Start a vLLM OpenAI-compatible server (Linux + NVIDIA GPU, >= 16 GB VRAM for a 7B model in bf16).
# Install:  pip install vllm
# Smaller GPUs (8-12 GB): MODEL=Qwen/Qwen2.5-7B-Instruct-AWQ ./scripts/run_vllm.sh   (4-bit AWQ)
set -euo pipefail

MODEL="${MODEL:-Qwen/Qwen2.5-7B-Instruct}"
CTX="${CTX:-16384}"
PORT="${PORT:-8000}"

exec vllm serve "$MODEL" --max-model-len "$CTX" --port "$PORT" \
     --served-model-name local-model --gpu-memory-utilization 0.90
