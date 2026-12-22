# Parakeet v3 model files for Core ML

Use a native Apple silicon process on macOS 14 or later. The helper uses
[Fluid Inference's Core ML conversion](https://huggingface.co/FluidInference/parakeet-tdt-0.6b-v3-coreml/tree/7dd20fe6b1797d35f5e3307e8b1732d9a178edfe)
of [NVIDIA Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3)
([CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)). The
[manifest](../src/freefall/audio/parakeet_coreml.sha256) pins the 20 required
files, about 632 MB. No FluidAudio package is needed.

If you have a matching cache, the default location is
`~/Library/Application Support/FluidAudio/Models/parakeet-tdt-0.6b-v3`.
Keep its files intact. A different conversion or an incomplete download
will fail verification. To get a separate copy, run this optional online
step from the repository root. It creates a new folder each time.

```sh
mkdir -p .scratch
models=$(mktemp -d "$PWD/.scratch/parakeet-coreml.XXXXXX") &&
(
    set -e
    manifest="$PWD/src/freefall/audio/parakeet_coreml.sha256"
    rev=7dd20fe6b1797d35f5e3307e8b1732d9a178edfe
    base="https://huggingface.co/FluidInference/parakeet-tdt-0.6b-v3-coreml/resolve/$rev"
    cd "$models"
    while read -r digest file; do
        mkdir -p "$(dirname "$file")"
        curl -fLsS --retry 3 --proto '=https' --proto-redir '=https' -o "$file" "$base/$file"
    done < "$manifest"
    shasum -a 256 -c "$manifest"
    printf 'Verified model directory  %s\n' "$models"
)
```

Use the directory containing `Encoder_v2.mlmodelc`, `Decoder.mlmodelc`,
`JointDecision.mlmodelc`, `Preprocessor.mlmodelc` and `parakeet_v3_vocab.json`.
The helper reads local files only. No weights are included in this repository.
