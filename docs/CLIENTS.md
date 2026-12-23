# Try ULM-MCP with local agent clients

This walkthrough is for an invented project in a disposable local workspace. It does not configure any existing real project. The installed-wheel test and [public benchmark](../benchmarks/) work without either a Claude or Codex account. The examples below follow the clients' documented stdio registration syntax; a live model's behavior, provider usage and connection permissions depend on the host.

Install the base beta using the [one-command installation guide](INSTALL.md#1-quick-install-no-clone-and-no-model-download). For a fictional demo, copy the actual installed executable path and create a new empty store:

```sh
ULM="$(uv tool dir --bin)/ulm-mcp"
STORE="$(mktemp -d "$HOME/ulm-lexical-demo.XXXXXX")"
printf 'Executable: %s\nStore: %s\n' "$ULM" "$STORE"
```

Keep these paths for both clients and future sessions, rather than creating a separate store every time. If you installed from a source clone instead, use the absolute path to its `.venv/bin/ulm-mcp`. The fixture encoder is lexical and requires no model download. For semantic retrieval use the separately documented [semantic installation](INSTALL.md#2-add-semantic-retrieval-optional) and a different store.

## Claude Code

In the disposable fictional project directory, register the local command using project-local scope:

```sh
claude mcp add --transport stdio --scope local ulm-demo -- "$ULM" --store "$STORE" --fixture-encoder
claude mcp list
```

Check the exact server and tool list in the client before using it. See [Claude Code MCP documentation](https://code.claude.com/docs/en/mcp) for installation scopes and configuration behavior. Do not approve a broader workspace, permission mode or unrelated plugin merely to run a memory demo.

## Codex CLI

On the same computer, using a disposable configuration/profile (the regular CLI command changes the selected Codex configuration):

```sh
codex mcp add ulm-demo -- "$ULM" --store "$STORE" --fixture-encoder
codex mcp list
```

The official [Codex MCP documentation](https://developers.openai.com/codex/mcp/) describes registration and available commands. For isolation, use your client's documented separate configuration or manually review its MCP settings. Do not put an MCP store path or private configuration in a committed project file. Disable or remove this registration after the fictional trial if you no longer want access.

## A concrete handoff exercise

In Claude Code (or your first compatible MCP client), ask the agent to call `memory_record_decision` with the exact fictional values from the [architecture walkthrough](ARCHITECTURE.md#integrating-agents). Ask it to show the returned ID. Verify that it reports the correct source reference rather than inventing one. If it does not call the MCP tool, no persistence has been demonstrated.

In an independent session using the same store, ask Codex (or a second compatible MCP client):

> In the fictional Orchard parcel project, retrieve the dispatch policy as of January 15, 2026 using the dispatch_policy facet. Read the original source for the returned ID. Quote the exact decision, show the source ref and report if evidence is missing or conflicting. Do not infer or change a policy.

A successful tool-assisted handoff should reproduce the original 12-minute decision. Look for actual tool calls, not merely a plausible answer. You may then add the 28-minute replacement in the writer, specifying the first ID in `replaces` and February 1 as the effective date. Check that the later-date question returns the replacement while the January question still retrieves the original. The public benchmark checks this kind of behavior without a model.

Do not reuse the fictional store in real work. Remove only the test registration when finished. Do not delete important existing stores. The memory database is not application-encrypted, and every client accessing a given store must be trusted with all its contents. A cloud-backed client can forward retrieved notes to its provider. Never put secrets, private personal data or company material into this beta.

ULM-MCP is not registered as a general ChatGPT web connector or public remote service. Do not expose the loopback server publicly or start a tunnel to bypass a platform's local-tool restrictions.
