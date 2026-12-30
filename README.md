# ProjectFence

Run Claude Code on a protected copy of your project. You review every change before it reaches the
real one.

> **Status:** 0.1.0 is the first release, and an early one (alpha). What comes next is in the
> [roadmap](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/ROADMAP.md).

![Without ProjectFence, the agent works on your files directly. With it, the agent works on a copy](https://raw.githubusercontent.com/Ali-Raza-Arain/projectFence/main/docs/visual/img/01-without-and-with.svg)

ProjectFence is a local command-line tool for Linux. It makes two promises:

1. **Your project is never damaged.** The agent works on a copy. Changes come back as one change set,
   and are applied only after you approve them, and only if the files they touch have not changed
   in the meantime.
2. **Your secrets never enter the sandbox.** Files on the policy's exclude list (by default `.env`,
   `.env.*`, `*.pem`, `*.key` and `secrets/`), the git history, your home folder and your environment
   variables stay out.

The agent can reach only Anthropic's API and login servers, and the domains you list. What this does
**not** cover is [below](#what-is-not-protected). Please read it before you rely on ProjectFence.

## Requirements

- Ubuntu 24.04 on x86_64. Other systems are untested.
- Python 3.12 or newer, and git 2.43 or newer.
- Podman 4.9 or newer: `sudo apt install podman`. ProjectFence itself never needs root.
- Claude Code, installed with its native installer. An npm install does not work in the sandbox.
  0.1.0 was tested with Claude Code 2.1.357.

## Install

```bash
sudo apt install pipx && pipx ensurepath   # once; open a new terminal afterwards
pipx install projectfence
projectfence update   # copies your Claude Code and builds the sandbox image (downloads packages)
```

From a clone, for contributors:

```bash
git clone https://github.com/Ali-Raza-Arain/projectFence.git
cd projectFence
make install
ln -s "$PWD/.venv/bin/projectfence" ~/.local/bin/projectfence   # needs ~/.local/bin on your PATH
projectfence update
```

## A first session

In a normal terminal, not the one inside an IDE:

```bash
cd ~/code/shop         # any git repository
projectfence init      # optional: writes .projectfence.yaml with the default rules
projectfence check     # is the machine ready, and which files stay out?
projectfence run       # opens Claude Code on a copy; /exit ends the session
```

The first time, Claude Code asks you to log in inside the sandbox. At the end, `run` prints the next
commands:

```bash
projectfence review    # what changed
projectfence apply     # shows the summary, asks, then writes the changes to your project
projectfence discard   # or delete the session and its changes
```

`apply` never commits. Look at `git diff`, then commit yourself.

The [user guide](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/USER_GUIDE.md) explains the policy file, every command, and what to do when
something goes wrong.

## What is not protected

ProjectFence lowers the risk of running an agent. It does not remove it.

- **Shared kernel.** The sandbox is a container on your kernel. A kernel exploit can escape from it.
- **Code sent to the Anthropic API.** The agent sends project content to the model. That is how it
  works.
- **The agent can read its own login.** If Claude Code is compromised inside the sandbox, the login
  could be sent out through an allowed domain.
- **Approved hostile code.** If you approve a harmful change, it is applied. Review highlights files
  that can run code later, but you are the control.
- **Allowed domains are exfiltration paths.** Any domain you allow can receive your code.
- **Read-only paths are protected at file level.** The agent may be able to add a new file that matches
  a read-only pattern in its copy. `apply` refuses it.
- **The original repository is trusted.** Its own git settings and hooks are yours, and are not checked.
- **Secrets the policy does not name.** A password in `config.py` or a file called `credentials.json`
  is copied like any other file. `projectfence check` lists exactly what is kept out.
- **The sandbox image is trusted.** If you set your own image, everything in it can act as the agent.
- **The relay container is ProjectFence's.** A small second container connects the agent to the network
  filter. It always runs ProjectFence's own image, and the agent shares its network interface.
- **A project's Claude Code config carries over.** Settings, hooks and memory the agent writes are used
  in later sessions of the same project, inside the sandbox. Discarding a session does not undo them.
- **A very small gap at apply time.** An edit you save in the instant between the last check of a file
  and its replacement is lost.

Limits you will notice:

- **Tests that need excluded files cannot run** in the sandbox.
- **There is no git history in the sandbox.** The agent starts from one fresh commit.
- **Untested platforms:** anything but Ubuntu 24.04 on x86_64.

The details are in the [security model](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/security/SECURITY_MODEL.md). You can test the boundaries
on your own machine with [`make escape`](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/USER_GUIDE.md#test-the-boundaries-yourself).

## More

- [User guide](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/USER_GUIDE.md) and [all documentation](https://github.com/Ali-Raza-Arain/projectFence/blob/main/docs/README.md)
- [How to contribute](https://github.com/Ali-Raza-Arain/projectFence/blob/main/CONTRIBUTING.md)
- [How to report a vulnerability](https://github.com/Ali-Raza-Arain/projectFence/blob/main/SECURITY.md)

## License

Apache-2.0. See [LICENSE](https://github.com/Ali-Raza-Arain/projectFence/blob/main/LICENSE).
