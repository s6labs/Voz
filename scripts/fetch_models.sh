#!/bin/bash
# Download the Kokoro-82M voice model files (about 450 MB) into models/.
# Run once. Files already present with the right checksum are skipped.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p models/mlx

ONNX=https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0
MLX=https://huggingface.co/mlx-community/Kokoro-82M-bf16/resolve/main

# path | url | sha256
FILES=(
  "models/voices-v1.0.bin|$ONNX/voices-v1.0.bin|bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"
  "models/kokoro-v1.0.int8.onnx|$ONNX/kokoro-v1.0.int8.onnx|6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"
  "models/mlx/config.json|$MLX/config.json|5abb01e2403b072bf03d04fde160443e209d7a0dad49a423be15196b9b43c17f"
  "models/mlx/kokoro-v1_0.safetensors|$MLX/kokoro-v1_0.safetensors|4e9ecdf03b8b6cf906070390237feda473dc13327cb8d56a43deaa374c02acd8"
)

for entry in "${FILES[@]}"; do
  IFS='|' read -r path url sum <<< "$entry"
  if [ -f "$path" ] && [ "$(shasum -a 256 "$path" | cut -d' ' -f1)" = "$sum" ]; then
    echo "ok       $path"
    continue
  fi
  echo "download $path"
  curl -fL --retry 3 -o "$path.part" "$url"
  got=$(shasum -a 256 "$path.part" | cut -d' ' -f1)
  if [ "$got" != "$sum" ]; then
    rm -f "$path.part"
    echo "checksum mismatch for $path (got $got)" >&2
    exit 1
  fi
  mv "$path.part" "$path"
done
echo "Models ready."
