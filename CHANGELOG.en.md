<!-- source: 19e872b061c3 -->
# Changelog

## 0.2.0b13 — 2026-12-20

- Allow an isolated Linux source trial without a key. Persistent starts and full checks still require a retained key. Dependency installers do not receive the node key.
- Sort archive paths consistently across systems. Acceptance compares the compressed archives and checks installation and two trades on a clean Linux host.
- Increase the local console listen backlog. Retry a missing onboarding script once and offer a page reload if it still fails. Browser checks simulate dropped requests and verify that no trial is replayed.

## 0.2.0b12 — 2026-12-20

- Add CSV and TSV table conversion, a notebook trial and four reproducible comparison cases. Check technical delivery, formatting, replay and free samples separately.
- Back up a consistent read snapshot, rewrap records in bounded batches and publish only verified files. Discovery and trades remain available during backup. Shutdown waits for maintenance.
- Space out background checks of uncertain deliveries while allowing immediate manual queries. Avoid rewriting the evaluation cursor on idle cycles.

## 0.2.0b11 — 2026-12-19

- When a peer reports uncertain delivery, keep the original order for a later status query. Timeouts and interruptions preserve this uncertainty. Ordinary A2A tasks continue polling.
- Three-peer acceptance now uses temporary identities on an internal network. It checks ten public samples, zero settlement, refusal of an unauthorized eleventh call, duplicate requests after uncertain delivery and restart recovery. Use `--init-network` to initialize persistent peers separately.

## 0.2.0b10 — 2026-12-19

- Use `check-provider` with the included example or your own local tool. It validates offline by default. Opt in to start three temporary nodes and check one order. The anonymous report separates delivery from output matching.

- Preview the JSON-RPC address and version of an A2A card locally. Sellers can use 1.0 messages, task polling and cancellation alongside 0.3. Preview makes no upstream call.
- Save the selected account and headers when changing a binding. Retain an unsupported saved interface as a disabled binding so other services can still start.
- Keep duplicate referrals from consuming discovery time, retain alternate paths after failure, use the working route for pagination and exclude expired routes from selection. Re-evaluate locally and let users resume.
- Refresh the node list after saving even when an older background read is still in flight.

## 0.2.0b9 — 2026-12-18

- Run a trade notebook in Jupyter or Colab, or connect an MCP client. The default tool runs an isolated trial. Opt in separately to local public catalogue and sample counts.
- Order initial samples by slot when timestamps tie. Windows acceptance now checks each exit code and stops on failure.
- Audit an installed desktop node independently. Portable backups support databases up to 16 GiB. Export and restore check space on the destination disk.
- Try a first trade in the console or CLI. Three temporary nodes discover a service through a neighbour, compare whole packs including shipping and verify signed delivery, retry, a sample and zero settlement. The run cleans up its data.
- Exercise the official A2A Python SDK's 0.3 compatibility endpoint and MCP Streamable HTTP. Published cards omit upstream interface addresses, signatures and authentication fields.
- Browser checks wait for the UI to reach the expected state and exercise the first trade in both languages.

## 0.2.0b8 — 2026-12-16

- Reuse reputation snapshots on repeated order checks. New evidence, withdrawals and changes in eligibility take effect on refresh. Background updates due solely to time decay persist at most once an hour. Explicit rebuilds retain their history and idempotent results.
- The desktop console and documentation support Chinese and English. This build is for local validation only.

## 0.2.0b7 — 2026-10-11

- Desktop, public service, command-line and legacy scheduled-task launches now all use the Windows process protection built into the product; it also caps a single process and its whole process tree at 4 GiB, keeps the replacement process during an upgrade, and imports normally on Linux while preserving the public-node configuration.
- A desktop launch looks for the installed version by the explicit home first; the compatibility wrapper no longer hard-codes the local install path, no longer guesses from an arbitrary listening port or kills an existing process, and the liveness check is read-only.
- The test-chain and facilitator snapshot path and retention count are configurable; snapshots are fully verified as JSON and gzip content, published atomically, uniquely named and rotated within bounds, and a failure returns a non-zero status without automatically restoring accounts.
- Added regressions for the native Windows single-process and whole-tree limits, the survival of the replacement process, Linux public startup, and damaged snapshots and disk failure.

## 0.2.0b6 — 2026-10-11

- The coordination directory keeps the complete signed cards declared by FIND within bounds, and a card is still served by its original digest after a mailbox lease refresh; the directory snapshot and the card cache have a 300-second lifetime, and the card cache holds at most 512 entries and 8 MiB.
- When a remote pagination cursor expires, the source is re-read a limited number of times within the original session and the original quota; candidates already found and quota already spent are kept, and no business call is triggered.
- Added regressions for card refresh consistency, expiry and cache capacity, and recovery from an invalid cursor over real HTTP.

## 0.2.0b5 — 2026-10-11

- Windows encrypted storage reuses DPAPI's native structures and function declarations, fixing a permanent ctypes type retained on every decryption that exhausted memory in long-running processes; existing encrypted data stays readable.
- Added a resource regression for repeated and concurrent decryption on native Windows; network acceptance resumes the original session when any node is short of quota or lacks the target path, and pauses once the path is found.

## 0.2.0b4 — 2026-10-11

- When the first reply is lost, a bilateral signed direct link and the sealed relay keep the original task id, query only the original task, and never call the agent again.
- The identity used to query an original order comes from a separate resolution port injected by the node, staying compatible with old records that already lost the remote id; an ordinary third-party A2A peer never guesses a remote task id.
- Added acceptance of lost-reply recovery on real nodes, checking the result, the signed receipt, a single execution and a single sample, across old records and both paths.

## 0.2.0b3 — 2026-10-11

- Unified the current project status, the six-layer architecture, data ownership and the supported tool entry points; historical designs and reports keep their original dates.
- Removed test scratch files and dead demo scripts for the old platform that had been committed by mistake; the test-directory ignore list now covers several temporary directory names.
- An automatic call keeps a record only after the quote is verified, and a task that has a quote but no order yet still counts in the bounded queue; recovery of an original order keeps priority.
- Recovering an original task clears a stale query error once a valid state arrives, and a terminal state clears the stale unknown-result marker; automatic orders gained a full summary.
- Acceptance now uses the current image and LAN configuration; workflow acceptance creates a new run by default, and explicitly resuming a historical run is marked separately.
- Added read-only inspection of source, release and the four nodes, and test services joined a rebuildable Compose configuration.

## 0.2.0b2 — 2026-10-11

- Ordinary SDK calls now use the consumer's settlement authorisation, and a stable task id fixes the quote and the original order; the per-trade entry point is kept.
- Automatic orders are persisted, with bounded background recovery, backoff and diagnostics; an order already paid is still reconciled after a restart or after the authorisation is switched off.
- Private eight-dimension preference learning suggestions: authorised human reviews, held-out validation over time, small adjustments, and a version/retraction check before adoption; public credit and payment rules are not changed.
- Fixed the permissions of the local Anvil snapshot directory, persisted the paired test volume and trades afterwards, and rejected an old receipt being matched to a new chain.
- Updated stale package descriptions and acceptance boundaries; the source package includes package descriptions, and the five packages and the Windows installer share one version.

## 0.2.0b1 — 2026-10-09

- Apache-2.0 licence, NOTICE, contribution and security notes, a unified current documentation entry point and pre-release rules.
- One version across the five packages and the product, deterministic source packages, an installer that embeds the version and source digest, and checks that the signature agrees with the actual run.
- An automatic acceptance workflow and a browser acceptance entry point for an isolated node; CI candidates and the release publisher signature are kept apart.
- Provider settlement support list, consumer order and authorised quota, a pure matching interface, automatic calls on a fixed plan and recovery from interruption; per-trade confirmation is kept.
- The first ten samples skip points and every payment entirely; switching the automatic authorisation off blocks new payments, while an unknown original order can still be recovered.
- MCP Streamable HTTP tool preview and integration, reusing the single business chain, encrypted accounts, public samples and task idempotency.

These versions are Beta. Long-term calibration with independent real users, real public-network/NAT paths, a mainnet funding security audit and full cross-protocol interoperability each keep their own acceptance boundary.

## 0.1.0

The earlier single-node market, public discovery, free public samples, two-way reviews, points, and native-coin/x402 payment coordination. Stage records stay in docs and the conclusions of that time are not rewritten after the fact.
