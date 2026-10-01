# ADR-0006: Network through one allowlist gateway outside the sandbox

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D12, FR-NET-*, NFR-SEC-002, architecture § 6

## Context
Claude Code must reach the Anthropic API. Every other destination is a path for data to leave. One
source suggested no network at all, which would stop Claude Code from working. The other suggested
packet-level TLS inspection, which is too much for the MVP.

## Options considered
1. **No network (`none`).**
   - Con: Claude Code cannot work.
2. **Full network, filtered by DNS.**
   - Con: direct IP connections and other resolvers bypass the filter.
3. **No route except one forward proxy outside the sandbox, which decides by host name, refuses
   IP literals and private addresses, and logs every decision.**
   - Pro: default deny is structural, because there is no other route.
   - Con: tools that ignore proxy settings simply fail, which is acceptable under default deny.
4. **Packet-level inspection of TLS host names.**
   - Con: more complex. It is Could feature F-24.

## Decision
Use option 3.
- The sandbox has no network route except the gateway endpoint, and no DNS resolver of its own.
- The gateway runs in the ProjectFence process.
- It allows the Anthropic domains and the policy allowlist, and refuses IP literals and names that
  resolve to loopback, private or link-local addresses.
- A block is logged, and the session continues.

The spike chooses how the endpoint is wired: a proxy port or a bridged Unix socket.

## Consequences
- If the gateway cannot start, the session does not start (FR-NET-008).
- The exact Anthropic domains come from the spike and are recorded in the architecture.
- The gateway sees host names and byte counts, never decrypted content.
- Revisit if Claude Code stops honoring the standard proxy settings.
