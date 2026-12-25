# Install ULM-MCP in one command

ULM-MCP is distributed as a Python wheel on [GitHub Releases](https://github.com/laszlo-farkas/ulm-mcp/releases). This beta is for invented, non-sensitive projects. The pinned commands below intentionally install the published v0.1.1b1 wheel, not an unreleased development candidate. Python 3.12 base installed-wheel tests passed on Apple Silicon and Linux; Windows is not supported. The first download needs internet access to obtain the wheel and Python dependencies. No PyPI release named `ulm-mcp` is assumed.

## 1. Quick install (no clone and no model download)

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) first. If you already have Homebrew on macOS, `brew install uv` is one option. Then copy this single command:

```sh
uv tool install --python 3.12 'ulm-mcp @ https://github.com/laszlo-farkas/ulm-mcp/releases/download/v0.1.1b1/ulm_mcp-0.1.1b1-py3-none-any.whl#sha256=365432e0bbb5637988c818a622b667d3b042bfc1a9bf605fbd6968a03f8ca074'
```

The version and SHA-256 fragment bind the package to the reviewed release wheel. Compare it with the release's [SHA256SUMS.txt](https://github.com/laszlo-farkas/ulm-mcp/releases/download/v0.1.1b1/SHA256SUMS.txt). uv creates an isolated Python environment and exposes the command; it does not edit your agent configuration. Python 3.12 must already be available or uv can obtain it. The wheel is pinned; dependencies resolve within its version ranges. For a fully locked dependency reproduction, use the [source installation](#5-reproducible-development-install). The package metadata permits Python 3.11 through 3.13; this is not a tested runtime matrix. The recommended instructions use Python 3.12. Exact private candidate native and semantic runtime checks were performed on macOS ARM64 with pinned Python 3.12 dependencies; other Python/OS/dependency combinations remain separate validation gates.

Check exactly which command to use:

```sh
ULM="$(uv tool dir --bin)/ulm-mcp"
"$ULM" --help
```

This does not start a server or create a memory store. You can now configure a **fictional** lexical demo using the [agent client setup](CLIENTS.md). The lexical fixture intentionally does not approximate a semantic model.

If you only want to inspect the command without adding a persistent tool executable, uv also supports:

```sh
uvx --python 3.12 --from 'ulm-mcp @ https://github.com/laszlo-farkas/ulm-mcp/releases/download/v0.1.1b1/ulm_mcp-0.1.1b1-py3-none-any.whl#sha256=365432e0bbb5637988c818a622b667d3b042bfc1a9bf605fbd6968a03f8ca074' ulm-mcp --help
```

uvx installs into its isolated cache rather than the persistent tool directory. Prefer the installed command and an absolute executable path for a repeated MCP connection. See the [official uv tools guide](https://docs.astral.sh/uv/guides/tools/). The exact public wheel command was tested in a fresh disposable macOS environment: 39 base dependencies installed, help output and an actual two-session MCP ingest/recall/source/consolidation smoke succeeded. The one-shot command was also checked in a disposable warmed cache.

## 2. Add semantic retrieval (optional)

If you want local semantic embeddings instead of the deterministic lexical fixture, choose this installation command **instead of** the base command:

```sh
uv tool install --python 3.12 'ulm-mcp[semantic] @ https://github.com/laszlo-farkas/ulm-mcp/releases/download/v0.1.1b1/ulm_mcp-0.1.1b1-py3-none-any.whl#sha256=365432e0bbb5637988c818a622b667d3b042bfc1a9bf605fbd6968a03f8ca074'
```

If uv reports that the lexical installation already exists, first check `uv tool list`, then repeat with `--force` only if you intend to replace that exact ULM-MCP tool environment. Reinstallation is separate from your memory stores; keep their paths outside the tool environment. The semantic extra includes PyTorch and Sentence Transformers, so its dependencies require more disk space.

Model weights are **not** installed by that command. Download Nomic's published safetensors model and supporting configuration separately, at this exact [upstream revision](https://huggingface.co/nomic-ai/nomic-embed-text-v1.5/tree/e9b6763023c676ca8431644204f50c2b100d9aab). The following explicitly selects the checkpoint and supporting files rather than unrelated repository variants:

```sh
MODEL="$HOME/.local/share/ulm-mcp/models/nomic-embed-text-v1.5-e9b6763"
HF="$(uv tool dir)/ulm-mcp/bin/hf"
"$HF" download nomic-ai/nomic-embed-text-v1.5 \
  model.safetensors config.json config_sentence_transformers.json \
  modules.json sentence_bert_config.json special_tokens_map.json \
  tokenizer.json tokenizer_config.json vocab.txt 1_Pooling/config.json \
  --revision e9b6763023c676ca8431644204f50c2b100d9aab \
  --local-dir "$MODEL"
```

The safetensors checkpoint alone is about 547 MB (522 MiB). Obtain these files from the actual publisher and review the upstream revision. The revision is a provenance label, not a local cryptographic integrity check. Model downloading is an explicit step; the server does not download the model or trust remote model code. See the [Hugging Face download documentation](https://huggingface.co/docs/huggingface_hub/guides/cli#download-files). The semantic installation was tested in a separate disposable macOS environment, with 76 resolved packages. The installed wheel passed three fixed English/Hungarian local semantic checks against the previously obtained checkpoint, including restart, under a network-denied runner. The fresh upstream model download itself was deliberately not repeated.

## 3. Configure an MCP client

Use a private directory for each unrelated project and encoder. For a fictional lexical demo after the one-command install:

```sh
ULM="$(uv tool dir --bin)/ulm-mcp"
STORE="$(mktemp -d "$HOME/ulm-lexical-demo.XXXXXX")"
```

Keep these exact two paths when switching sessions. Follow the [Claude Code / Codex CLI setup](CLIENTS.md) to register them in a disposable profile. For other local stdio clients, a common configuration shape is shown below (substitute the actual absolute paths and check your host's documentation):

```json
{
  "mcpServers": {
    "ulm-demo": {
      "command": "/absolute/path/to/ulm-mcp",
      "args": ["--store", "/absolute/path/to/private-lexical-demo", "--fixture-encoder"]
    }
  }
}
```

For semantic retrieval, use a different newly created directory:

```sh
ULM="$(uv tool dir --bin)/ulm-mcp"
STORE="$(mktemp -d "$HOME/ulm-semantic-demo.XXXXXX")"
MODEL="$HOME/.local/share/ulm-mcp/models/nomic-embed-text-v1.5-e9b6763"
printf 'Executable: %s\nStore: %s\nModel: %s\n' "$ULM" "$STORE" "$MODEL"
```

In a local stdio MCP configuration, replace the three absolute-path placeholders with those values:

```json
{
  "mcpServers": {
    "ulm-memory": {
      "command": "/absolute/path/to/ulm-mcp",
      "args": [
        "--store", "/absolute/path/to/private-semantic-demo",
        "--model-path", "/absolute/path/to/local-nomic-checkpoint",
        "--model-id", "e9b6763023c676ca8431644204f50c2b100d9aab"
      ]
    }
  }
}
```

Do not mix lexical and semantic stores. The first semantic operation may return an explicit loading/no-operation status; retry only after that explicit message. Never assume a write failed after a generic transport timeout.

## 4. Remove or replace the tool

After removing the test registration from your chosen client, you can uninstall only the tool (not its separate memory and model directories):

```sh
uv tool uninstall ulm-mcp
```

Inspect your paths before deleting any stores; do not delete data just to upgrade software. See the [README safety limits](../README.md#safety-and-beta-limits).

## 5. Reproducible development install

To reproduce the published v0.1.1b1 source and dependency lock, use a separate clone and the exact release commit:

```sh
git clone https://github.com/laszlo-farkas/ulm-mcp.git
cd ulm-mcp
git checkout --detach 07c0d4d3266aeceb8ec56d68ac850ad27d582e9d
uv sync --locked --python 3.12
uv run --no-sync python scripts/verify_wheel.py .venv/bin/ulm-mcp
```

The last command checks actual MCP stdio ingestion, recall, and original-source retrieval across two separate sessions with fictional data, then cleans up only its own temporary test store. It needs no generation model or account. If working with an already extracted source archive or another deliberately selected checkout, run the lock and test commands from that exact tree instead. An unpublished candidate is not obtained by cloning the public beta. Inspect its installed package version with `uv run --no-sync python -c "from importlib.metadata import version; print(version('ulm-mcp'))"`.

## 6. Back up or prepare a recovery copy

The backup and recovery scripts are in the source clone from section 5 (and in a source distribution); they are not commands installed by the wheel. Use the Python environment from that clone. Before upgrading or switching stores, stop the memory server processes that use that store, including any standalone HTTP server and scheduled maintenance, and close their clients. Confirm they have stopped so that no later writes are missed. Choose the exact existing store path rather than its parent directory.

For example, with `STORE` set to the fictional demo directory from section 3:

```sh
BACKUP_DIR="$(mktemp -d "$HOME/ulm-backup.XXXXXX")"
.venv/bin/python scripts/backup_snapshot.py --store "$STORE" --output "$BACKUP_DIR/memory.sqlite3"
```

This uses SQLite's backup API to include the committed view, including committed WAL changes, then verifies a standalone non-WAL snapshot. Do not simply copy `memory.sqlite3` while WAL may contain committed data. Later writes are not included. The command does not replace an existing backup or modify the source records.

Check the returned revision and byte count and preserve a separate checksum:

```sh
(cd "$BACKUP_DIR" && shasum -a 256 memory.sqlite3 > SHA256SUMS)
(cd "$BACKUP_DIR" && shasum -c SHA256SUMS)
```

Retain the snapshot, checksum and exact encoder/embedding-space identity as private data; the contents are not application-encrypted.

To prepare a recovery copy, create a new empty private directory and choose the embedding space of the original store. For the fictional lexical fixture:

```sh
RECOVERY="$(mktemp -d "$HOME/ulm-recovery.XXXXXX")"
(cd "$BACKUP_DIR" && shasum -c SHA256SUMS) &&
.venv/bin/python scripts/restore_snapshot.py --backup "$BACKUP_DIR/memory.sqlite3" --store "$RECOVERY" --expected-space 'hash-lexical-fixture-v1:256'
```

For the exact semantic checkpoint in section 2, the expected space instead is `nomic-v1.5:matryoshka-256:e9b6763023c676ca8431644204f50c2b100d9aab`. The recovery script refuses a different embedding space, a nonempty destination or a backup with SQLite sidecars. It does not replace your existing store.

Before changing an MCP registration to the recovery path, check the backup checksum again, use the same encoder (and exact checkpoint revision for semantic stores), and verify a known fictional decision and its exact original source with the same validity date. Keep the original store and snapshot until you have confirmed the recovery; do not delete or overwrite them as part of this procedure. This is a private, exclusive-store recovery procedure, not automatic backup, encryption or protection against arbitrary concurrent writers.
