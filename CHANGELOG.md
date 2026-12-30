# Changelog

All notable changes to this project.

Format loosely follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

> **This file was reconstructed from git history and tags on 2026-08-15.** It did
> not exist before. Entries below are derived from commit messages and the code they
> touched, not from contemporaneous release notes, so they describe *what changed*
> rather than a curated release narrative.
>
> **Version numbering here is drifted and you should not trust it.** See the
> [Versioning](#versioning) note at the bottom before quoting a number.

## [Unreleased]

### Added
- Streamed replies report `usage` on the finish chunk. They reported nothing, so a
  gateway could not count or price them.
- `usage.prompt_tokens_details` splits cached input into `cached_tokens` (reads)
  and `cache_write_tokens`, which are billed at different rates.

### Fixed
- Model discovery renews an expired Claude login. It only read the access token,
  which lives about 8 hours, so after a quiet stretch it got 401, and after a
  restart only the static seed was served (newer models then answered 404 through
  skgateway, 2026-12-28 to 12-30). It now runs one small CLI turn when the login
  is expired or refused, re-reads the file and retries once: at most one turn per
  15 minutes, and none where it cannot help (no refresh token, or an API key in
  the environment). A failed lookup is retried after 5 minutes instead of an hour.
- `/health` `model_discovery.ok` turns false when the latest lookup failed. It
  stayed true forever after the first success.
- The static seed includes the current 5.1 to 5.6 models.
- Recurring "no free claude slot within 90s" outages (2026-10-11, 2026-10-21):
  claude children whose exit asyncio never noticed stayed `<defunct>` and held
  their concurrency slot until a restart. Root cause: Python 3.12's
  PidfdChildWatcher polls each child's pidfd through the event loop's selector,
  and a stale selector entry on a reused fd number swallows the pidfd
  (`selectors.modify` skips `epoll_ctl` when the mask is unchanged), so
  `proc.wait()` never returns. Both spawn paths now reap through `_reap()`
  (asyncio for 5s, then a blocking `waitpid` in a thread), the non-stream path no
  longer uses `communicate()` and runs in its own session, and a 60s watchdog
  clears stale selector fds (logging the callback that leaked them) and reaps
  zombie children. `/health` reports free slots and reaper counters.
  `test_child_reaper.py` reproduces the hang.

### Docs
- README settings: `CLAUDE_CODE_MAX_OUTPUT_TOKENS`, the only output cap on the path
  (request `max_tokens` is ignored). The CLI clamps it to the model maximum,
  128000 for every Claude 5.x model.

### Docs
- README: the Hermes integration section described a direct `claude-code` provider
  that is no longer how it is wired. It now records the real setup (Hermes ->
  skgateway -> this service), the two Hermes settings native images need, and how
  to diagnose the two failure modes seen on 2026-10-04/05.
- `examples/hermes-config.yaml`: template of those Hermes keys, matching the live
  config as of 2026-10-05.
- Template: `/bloom` and `/work` per-chat model switch, and the context-cache
  entries they depend on.
- Template: the full curated skgateway model list (30 models that answered a live
  probe). The 6-model `providers` block shadowed the picker's skgateway row.

### Changed
- Every request now runs one isolated CLI turn (`_run_claude_cli`): built-in tools
  off, no service-account settings/CLAUDE.md/hooks, caller system prompt. Tool-free
  requests used to run Claude Code's own tool loop under
  `--dangerously-skip-permissions`; `CCAPI_AGENTIC_TEXT=1` restores that.
  `CLAUDE_API_LOAD_MCP` now only applies in that legacy mode.

### Fixed
- Images. The vision path called `api.anthropic.com` directly with the OAuth token
  and was failing with `429 rate_limit_error`; images now go to the CLI as
  stream-json image blocks, on both the plain and the tool path (where they were
  dropped).

### Added
- OpenAI tool calling. Requests carrying `tools` are no longer refused with
  `400 tools_not_supported`: the caller's tools are exposed to claude through a
  stdio MCP bridge (`tool_bridge_mcp.py`), its `tool_use` blocks are read off
  `--output-format stream-json`, the process group is killed at `message_stop`,
  and the calls return as `tool_calls` with `finish_reason: tool_calls`
  (streaming and non-streaming, parallel calls supported). The tool path runs
  with built-in tools disabled, `--setting-sources ""` and a replaced system
  prompt, so callers no longer inherit the service account's CLAUDE.md and hooks
  (~13k tokens per call before). Stateless: tool results arrive in the next
  request's history.

### Fixed
- The systemd unit now unsets `CLAUDE_CODE_OAUTH_TOKEN`, preventing a stale
  login-session snapshot from overriding the rotating credentials file in the
  service process.
- Model discovery is now authoritative on success: newly listed Claude models
  are added and absent/retired models are removed, while failures and empty
  responses preserve the last-good catalog. Claude CLI children also discard
  a stale inherited `CLAUDE_CODE_OAUTH_TOKEN` and read the current credential
  file; the multimodal SDK path now sends OAuth as Bearer authentication.
- **Model discovery now refreshes on a real interval.** It ran once at startup
  and then only lazily, from `handle_models()`, when a caller happened to request
  `/v1/models` past the TTL. `MODEL_REFRESH_INTERVAL` read like a period and was
  actually a cache expiry checked on one endpoint, so if nothing asked, nothing
  refreshed. Measured on the live service: uptime 19.5h on an hourly setting,
  `last_success_age_seconds` 70069. One refresh in nineteen hours. The gateway
  keeps its own catalog and rarely re-asks, so in practice the list was frozen at
  boot and a newly released model would not appear until a restart.
  `_refresh_loop` now sleeps and refreshes forever, and never lets one failed
  cycle end the loop. The lazy check stays as a cheap backstop if the loop dies.

Everything since `v1.4.1` (2026-04-21) is untagged, so the tip is materially ahead of
the last tag.

### Security

- **BREAKING. Every route except `GET /health` now requires a shared secret.**
  Set `CCAPI_TOKEN` and send it as `Authorization: Bearer <token>` or
  `X-CCAPI-Token: <token>`. Compared with `hmac.compare_digest`, never `==`.

  Until now there was no authentication of any kind: no code path anywhere in the
  repository inspected a header, token, or origin, and the `127.0.0.1` bind was the
  entire access control. Because the server spawns
  `claude --print --dangerously-skip-permissions`, that meant **any local process
  could execute arbitrary code as the service account** through an HTTP request body,
  and could reach the OAuth access token and durable refresh token in
  `~/.claude/.credentials.json`. This was confirmed empirically on 2026-08-15, not
  inferred.

  **Every existing client breaks until it is given the secret.** Follow the cutover
  in [`SOP.md` section 5](SOP.md#5-release--deploy); it is ordered so nothing fails
  mid-flight. For Hermes that is one line: `api_key` on the `claude-code` provider.

- **Fail-closed when `CCAPI_TOKEN` is unset.** Every authenticated route returns
  `401`; there is no permissive fallback and no default value. A blank or
  whitespace-only value counts as unset. The process still starts, so `/health` stays
  answerable and the 401 body names the variable to set: exiting at boot would loop
  forever under `Restart=always` with no `StartLimitBurst` and take the one
  diagnosable endpoint down with it. Rationale in [`SECURITY.md`](SECURITY.md).

- **Removed `server.js`, `package.json`, and `package-lock.json.`** The legacy Node
  implementation was never deployed (no process, no unit, and the `/opt` path its old
  unit named does not exist) and did not receive the token gate. Leaving a second,
  unauthenticated copy of this server in a public repository was a hazard on its own.
  `package.json` existed only for it, and its `scripts.test` was still the `npm init`
  placeholder that exits 1.

- **`GET /health` bounds what it echoes.** It is the one unauthenticated route, and
  `model_discovery.last_error` is an arbitrary SDK exception string, so it is now
  truncated to `HEALTH_ERROR_MAX_CHARS` (200). The journal keeps the full text. The
  response also gained `auth`, which reports `"required"` or `"unconfigured"` and
  never contains the secret.

### Added
- `test_auth.py`: 20 tests over the token gate, covering unset, blank, missing,
  wrong, prefix and suffix variants of the token, both accepted headers, the
  streaming path, and every route including the unprefixed aliases. No network, no
  subprocess, no credentials file.
- `.github/workflows/ci.yml`: **the first workflow in this repository that executes
  the code.** Runs the tests on Python 3.11 and 3.12, then negative-controls them by
  detaching the middleware and asserting the suite goes red, then greps for a
  hardcoded `CCAPI_TOKEN`.
- `EnvironmentFile=-%h/.config/claude-code-api.env` in `claude-code-api.service`, so
  the secret lives in a `0600` file outside the checkout rather than in an
  `Environment=` line that `systemctl show` prints in the clear. The leading `-`
  keeps a missing file from becoming a boot loop.
- `SOP.md`, `SECURITY.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `CHANGELOG.md`,
  and `LICENSE`. The repository is public and previously had none of them.
- `LICENSE` (ISC), matching the `license` field `package.json` declared before it was
  removed.
- `.github/workflows/docs-check.yml`.
- `claude-opus-4-8` support, and hourly model auto-discovery from the Anthropic API
  so a newly released model appears without a code change (`29c40af`).

### Changed
- **`docs-check` promoted from tiers `1,2` to `1,2,3`,** so the `docs-evidence` block
  in `SOP.md` is now executed rather than merely present. It had already rotted while
  nothing ran it: PR #3 changed `DEFAULT_MODEL` and the `/health` payload, two checks
  stopped being true, and the gate stayed green through all of it. Both are fixed, the
  block is extended to cover the auth surface, and every check in it has been
  negative-controlled.
- `DEFAULT_MODEL` is now `claude-opus-5` (`ed3ebe4`), previously `claude-opus-4-8`
  (`ee4534f`). `README.md` and `SOP.md` still said `claude-opus-4-8`; corrected.
- `REQUEST_TIMEOUT` lifted to 1800 s, and concurrency made configurable through
  `CCAPI_MAX_CONCURRENT`, default 3 (`b247de8`). The server is no longer serialised
  to one call at a time.
- MCP servers are no longer booted inside each spawned subprocess by default, roughly
  halving per-request latency. Set `CLAUDE_API_LOAD_MCP=1` to restore the old
  behaviour (`818c3a2`).
- `claude-code-api.service` rewritten to describe the real deployment: a systemd
  **user** unit running `server.py` on port 18782. It previously described a
  system-scope Node deployment out of `/opt/claude-code-api` on port 3456, which has
  never been how this is run. Its `User=%i` was also inert, because `%i` only expands
  in template units.
- `README.md` corrected against the code. See the docs pull request for the full list;
  the largest were the `/health` response shape, the "single-threaded queue" claim,
  and a client configuration section for a runtime that is no longer in use.

### Security
- Documented, for the first time, that this is an **unauthenticated endpoint that can
  execute arbitrary commands** as the user running it, and that it reads a live OAuth
  access token (and sits beside a refresh token) at `~/.claude/.credentials.json`.
  The behaviour is unchanged; it was simply never written down. See `SECURITY.md`.
- Full-history secret scanning via the gitleaks binary on every push (`a7e2746`,
  merged in `e3fd9ee`).
- Enabled GitHub private vulnerability reporting on the repository.

## [1.4.1] - 2026-04-21
### Added
- `claude-opus-4-7`, set as the default Opus model (`a7db155`).

### Changed
- Routine `server.py` maintenance (`0e1155a`).

## [1.4.0] - 2026-04-04
### Added
- Vision and image support. Requests containing `image_url` content blocks bypass the
  CLI and call the Anthropic SDK directly, authenticating with the OAuth access token
  from `~/.claude/.credentials.json` (`00a6a47`).

## [1.1.2] - 2026-04-04
### Fixed
- Prompts are piped to the subprocess on stdin instead of passed as an argument,
  fixing `[Errno 7] Argument list too long` on large contexts (`1c90c55`).

## [1.1.1] - 2026-04-04
### Changed
- `--dangerously-skip-permissions` enabled on every `claude` invocation (`455f324`).
  This is the single most security-relevant commit in the repository: it is what
  makes a request body able to run commands. It shipped with no accompanying
  documentation, which this release cycle corrects.

## [1.1.0] - 2026-04-04
### Added
- `server.py`, the Python/aiohttp implementation, alongside the original Node server.
  Fixes the stream-json timeout by always using `--output-format json` and chunking
  the completed response into SSE (`788d0b3`).

## [1.0.0] - 2026-04-03/04
### Added
- Initial Node/Express wrapper exposing an OpenAI-compatible endpoint over
  `claude --print` (`697a7eb`, `9f2d9a7`).
- `.gitignore`, and `node_modules/` removed from tracking (`b26223d`).

---

## Versioning

**There is no source of truth for this project's version.**

- Git tags run `v1.1.0`, `v1.1.1`, `v1.1.2`, `v1.4.0`, `v1.4.1`. Note the gap:
  `1.2.x` and `1.3.x` were never tagged.
- The current tip is well past `v1.4.1` and untagged.
- There are no GitHub releases and no published npm or PyPI package. Nothing derives a
  version from a tag, so a tag records a point in history and nothing more.
- `package.json` was the other claimant. It said `"version": "1.0.0"`, had never been
  bumped since the initial commit, and was **removed on 2026-08-16** along with the
  Node implementation it described. The disagreement is therefore resolved by
  subtraction, not by reconciliation.

Do not quote a version number for this project. If a release process is ever wanted,
that is a deliberate decision to make, not a number to pick.

`integrate-20260709` is an annotated tag at `d06bad5`, not a version.
