# ADR-0011: Gateway wiring over a Unix socket; Claude Code settings in the sandbox

- **Status:** Accepted (2026-11-12)
- **Date:** 2026-11-12
- **Deciders:** owner
- **Related:** ADR-0006, D12, D23, D52, D55, D58, D60, FR-NET-*, FR-SBX-005, FR-SBX-012; spikes
  T0.4, T0.5, T0.7

## Context

ADR-0006 decided that the sandbox has no route except one allowlist gateway outside it. Its
wiring, and the Claude Code settings needed inside the sandbox, were left to the spikes.

## Options considered

1. **pasta with protocols disabled and only the proxy port forwarded.**
   - `--no-tcp` also disables the `-T` forward.
   - Without `--no-tcp`, direct TCP to the internet works.
   - Rejected (T0.5 FINDINGS § 2).
2. **slirp4netns with host-loopback access, plus `HTTPS_PROXY`.**
   - Claude honors the proxy (T0.4).
   - But a direct route still exists, so other tools could bypass the proxy. Rejected.
3. **`--network=none`, plus a Unix-socket bridge.**
   - The sandbox has only `lo`.
   - The host gateway listens on a Unix socket, bind-mounted read-only.
   - A relay shipped by ProjectFence maps `127.0.0.1:<port>` to the socket.
   - T0.5: every escape path is blocked (direct TCP, DNS, the host LAN, link-local, IP literals
     through the gateway), and Claude Code works through it.

## Decision

**Wiring:** option 3.
- The socket is at `$XDG_RUNTIME_DIR/projectfence/<session-id>/gw.sock`, in a 0700 folder.
- Unix socket paths are limited to 108 bytes. If the path does not fit, the session does not
  start.
- The relay is mounted read-only. `HTTPS_PROXY` and `HTTP_PROXY` point at it.

**Built-in allowlist:** `api.anthropic.com` (the API) and `platform.claude.com` (login and OAuth
token refresh). Without the second, an expired token cannot be refreshed (T0.7). The gateway
still refuses IP literals, and names that resolve to loopback, private or link-local addresses.

**Claude Code settings:** in every session, set:
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and `DISABLE_AUTOUPDATER=1` (no updater download of
  about 108 MB, no telemetry);
- `CLAUDE_CONFIG_DIR` pointing at the per-project config folder (D57);
- `HOME` on a tmpfs.

Claude Code's own sandbox stays off (D52, D23).

**Default limits (D58):** 4 GiB memory with no swap, 2 CPUs, 1024 processes. The policy can change
them.

## Consequences

- An agent can kill its own relay, but that only cuts itself off. Anything that reaches the socket
  still passes the gateway.
- `mcp-proxy.anthropic.com`, and occasionally `downloads.claude.ai`, are attempted and blocked.
  This is log noise: the gateway should deduplicate repeated blocks in what it shows the user.
- If Claude Code ever needs another domain, it is added here through a new ADR, not silently.
- **Revisit** if Claude Code stops honoring the proxy variables, or changes its OAuth host.
