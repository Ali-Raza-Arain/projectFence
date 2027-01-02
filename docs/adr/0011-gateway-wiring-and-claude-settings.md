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
- **Amended 2026-12-13 (T3.3, owner decision):** the relay runs in its own container, from
  ProjectFence's default image. The agent's container owns `--network=none` (created and
  initialized, not yet started); the relay container joins its network and user namespaces, and
  the agent starts after `relay: ready`. Only the relay container has the socket folder; the
  agent reaches `127.0.0.1:18080` and nothing else. Rejected: a static relay binary in the
  agent's container (a new language and toolchain, per-CPU binaries, and the agent could see the
  socket); a Podman pod, or the agent joining the relay's network, because a container that
  joins another's network namespace sees the host's `/sys/class/net` (interface names, MAC
  addresses); an empty `/sys` for the agent, which could break tools.
- **Amended 2026-12-15 (T4.5, owner decisions 7 and 8):** the 2026-12-13 order did not hold.
  `podman run --network=container:<agent>` starts the agent when it is not running, and
  "initialized" is not running (owner probe), so Claude Code started with the relay: before
  `relay: ready` and before the attach (still under `--network=none`, so nothing leaked). Now the
  relay container runs first and owns `--network=none` (`--userns=keep-id`); the agent is created
  in the relay's network and user namespaces and starts only through `podman start --attach`.
  To keep the host's `/sys/class/net` hidden, the agent gets an empty read-only `/sys`
  (`--tmpfs=/sys:ro,size=0`, T3.3 fix B: cgroup files stay at `/sys/fs/cgroup`, `nproc` works).
  The cost is that tools reading other parts of `/sys` see nothing there.

**Built-in allowlist:** `api.anthropic.com` (the API) and `platform.claude.com` (login and OAuth
token refresh). Without the second, an expired token cannot be refreshed (T0.7). The gateway
still refuses IP literals, and names that resolve to loopback, private or link-local addresses.

**Claude Code settings:** in every session, set:
- `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` and `DISABLE_AUTOUPDATER=1` (no updater download of
  about 108 MB, no telemetry);
- `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1` (added 2027-01-02, D72: without it every start
  asks for `github.com`, which is blocked);
- `CLAUDE_CONFIG_DIR` pointing at the per-project config folder (D57);
- `HOME` on a tmpfs.

Claude Code's own sandbox stays off (D52, D23).

**Default limits (D58):** 4 GiB memory with no swap, 2 CPUs, 1024 processes. The policy can change
them.

## Consequences

- The relay has its own process namespace, so the agent cannot stop it (T3.3). Anything that
  reaches the socket still passes the gateway.
- Every session needs ProjectFence's default image for the relay, even when `sandbox.image` names
  another one.
- `mcp-proxy.anthropic.com`, and occasionally `downloads.claude.ai`, are attempted and blocked.
  This is log noise: the gateway should deduplicate repeated blocks in what it shows the user.
- If Claude Code ever needs another domain, it is added here through a new ADR, not silently.
- **Revisit** if Claude Code stops honoring the proxy variables, or changes its OAuth host.
