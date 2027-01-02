# ADR-0013: Credential proxy for API keys only

- **Status:** Accepted (2027-01-02)
- **Date:** 2027-01-02
- **Deciders:** owner
- **Related:** F-16, T7.5, ADR-0009, ADR-0011, D34, D67, FR-AUTH-002, NFR-SEC-007

## Context
The agent can read the login it runs with (ADR-0009). F-16 was the planned fix: keep the credential on the host, and let
the gateway add it to each request. The T7.5 spike asked whether that works. It ran Claude Code 2.1.357 in the sandbox
with fake keys and a fake API:
- With `ANTHROPIC_BASE_URL` at the relay and a placeholder key, Claude Code works, tool calls included. The existing relay
  and socket carry the requests.
- A search of the sandbox's files, environments and command lines did not find the real key.
- The agent can still use the key through the proxy: any request to `/v1/messages`, with any model. Other paths were refused.
- If the key is wrong, Claude Code retries without a message (no output in 120 seconds).
- Not tested: the real API, the interactive screen, long or broken streams.

A subscription login was not tested. Anthropic's
[terms for Claude Code](https://code.claude.com/docs/en/legal-and-compliance) say that developers may not "collect, store, or
intermediate Claude.ai credentials or session tokens". A proxy that adds the login to requests does that. The same page
allows users to manage their own API keys.

## Options considered
1. **Build it in 0.3.0, for `--api-key-env` only.**
   - Pro: a key cannot be stolen and used elsewhere or later. The proxy could also close the direct tunnel to
     `api.anthropic.com`, and refuse requests that make Anthropic's servers contact other hosts.
   - Con: it does nothing for subscription users. The gateway must parse hostile HTTP and sees every prompt and answer
     in plain text, and ProjectFence itself connects to the API. The agent can still spend money with the key.
2. **Keep the design, and build it when a user with an API key asks for it.**
   - Pro: no new attack surface for a need nobody has reported.
   - Con: until then, an API key stays readable in the sandbox. A key with a spending limit, made for ProjectFence and
     revoked afterwards, limits the damage.
3. **Drop F-16.**

## Decision
Option 2. F-16 covers API keys only, and never a subscription login.

## Consequences
- "The agent can read its own login" is a lasting limit for subscription users. The docs no longer call it a gap that
  F-16 will close.
- When it is built, it needs at least: the real API and the interactive screen tested; a clear error on 401; limits on
  size, time and number of requests; a decision on the WebFetch domain check, which ignores the base URL; updates to
  SECURITY_MODEL, and escape tests.
- Revisit if a user asks, or if Anthropic offers a way to do this for subscriptions.
