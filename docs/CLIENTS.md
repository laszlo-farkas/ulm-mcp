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

### Confirmed no-operation versus unknown response (private staged candidate)

The local owner limits total admitted embedding operations, including calls waiting for the shared cold model. A delivered explicit loading, queue-full or closing no-operation error means that requested retrieval or write did not complete. A client timeout, disconnected socket, HTTP failure or missing/ambiguous reply does not prove cancellation or non-operation. An already admitted write can still complete when a client disconnects; even recall can update access statistics. Never blindly replay an unknown outcome. Use exact source/version checks; an identical-text ingest can update access counters and importance, so it is not idempotent accounting.

On HTTP process shutdown the server stops new admissions and rejects precommit embedding requests, while an operation already past its synchronous commit guard has an unknown outcome until confirmed. The existing HTTP request deadline is unchanged. Transport grace and model drain are bounded observations, not a way to interrupt native computation: a native worker may keep a process alive after incomplete drain, in which case a supervising process may need to terminate it. An explicit local shutdown error is distinct from a missing response.

For the local stdio CLI on POSIX streaming input, first SIGTERM or SIGINT stops new admissions, requests SDK transport/request unwind and drains the model owner before replaying the signal after store close. Repeated signals do not intentionally bypass this cleanup. Ordinary stdin EOF still follows the SDK's normal cancellation path. Stdio signals/EOF can close the transport before a no-operation error reaches the caller: a missing response remains unknown, even when the server internally abandoned a precommit operation. This is not a guarantee of deadline-bounded OS process exit or cancellation of a native worker. The POSIX streaming input adapter accepts at most 1,048,576 raw bytes per line (including LF/CRLF when present). A larger line or an unterminated stream beyond this cap closes the connection with an input-frame error; it never parses an oversized prefix or resumes a following frame. The limit is a transport byte ceiling, not a token limit. Previously admitted requests can still have unknown outcomes if their replies were not delivered. Pipes and connected Unix stream sockets temporarily use nonblocking input on the reserved descriptor, so a stale selector wakeup can return without a blocking read; the original blocking flag is restored at transport exit. TTY and other socket input kinds retain the previous selector path, without this nonblocking-read guarantee. Regular-file and other-platform stdin retain the SDK fallback and are not covered by the input-frame cap or POSIX stream lifecycle witness.

For the local stdio CLI on a reserved POSIX stdout pipe or connected Unix stream socket, the protocol writer temporarily uses nonblocking output and restores the original blocking flag when the SDK service exits. If stdin and stdout use duplicates of one connected Unix stream socket, output owns the outer flag scope and input does not restore blocking prematurely. Both selected reserved streams require sole protocol read/write and flag ownership, except the deliberately paired input/output on one connected Unix stream. Keep stderr and every diagnostic stream on a separate kernel object; never combine stderr with protocol input or output. A valid stdio startup positively identifying the same POSIX pipe/socket object as stderr exits with status 2 before opening the store or writing a protocol frame. No diagnostic is emitted on that known contaminated stream. This conservative identity check does not discover every possible alias or prove exclusive open-file-description ownership. Unsupported alias configurations are not guaranteed safe. Descriptor setup failure can terminate rather than selecting fallback; a failure to query flags during restoration or to restore them is logged before deferred signal replay and restoration is not guaranteed after OS/ownership failure. The failed socket-probe cleanup only closes a raw descriptor still positively identified as its original kernel object; concurrent same-object reuse and check/close atomicity are not guaranteed. If a parent stops reading, cancellation can abandon a partly written JSON line; the reply is missing/partial and its outcome remains unknown. It is not safe to retry merely because a frame did not arrive. Other stdout descriptor/platform combinations retain the SDK fallback, where blocking output may delay shutdown; no hard process-exit guarantee is claimed.

Scheduled maintenance remains opt-in at the configured interval; archive mutations still require host archival opt-in and retain typed decision provenance. On service retirement the timer stops admitting work; an already-dispatched scheduled worker rechecks retirement under the authoritative store lock before entering consolidation. A worker already admitted inside that lock can finish its authorized transaction before store close. The service observes dispatched-worker retirement before closing the store; if the five-second local maintenance observation expires, it reports incomplete retirement and continues waiting for the worker rather than claiming success or closing beneath it. A stuck native/DB worker may require supervisor termination. This is not a hard full-process shutdown deadline, and interrupted operations without a delivered result remain unknown.

Optional local evidence verification uses a separate bounded single-worker request owner. Candidate/source preparation and final authoritative source/window/conflict/access recheck remain on the caller; only the internally prepared verifier question and bounded candidate text are sent to the configured numeric-loopback local endpoint. A delivered queue-full or closing error before final accounting means no verified result was delivered and no final recall access was recorded; internal candidate reads or an admitted local verifier request may still have occurred. A transport timeout, disconnect or missing reply remains unknown. Cancelled or abandoned verification cannot release its running slot until the worker retires, and a native/socket worker may outlive local cancellation or incomplete drain.

The verifier checks the configured model tag and digest before and after the chat request. An observable mismatch, ambiguous duplicate tag, timeout or unavailable check withholds evidence. These observations do not cryptographically bind a returned computation to that digest; the local deployment must keep the configured model immutable, or use a verifiable digest-bound API. The existing per-request timeout is not enlarged; queue delay and preflight/chat/postflight share a single local observation budget. Socket or native work may still exceed it before returning (for example, a peer that sends a response slowly without triggering an inactivity timeout); do not infer a hard process or inference deadline.

Legacy verification may classify the retrieval annotation rather than the original record. An accepted legacy quote is therefore not proof of the exact original wording or factual support. With `--original-evidence`, the complete bounded original record is the evidence; a quote confined to a search hint cannot authorize delivery. The final recheck binds the selected record, its source, temporal window and applicable conflict status. It does not recompute the full candidate ranking or claim that all nonselected records remain unchanged during verification.
