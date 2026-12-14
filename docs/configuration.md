# Configure local diagnostics

Configuration is optional and read-only in the current slice. Missing files use defaults.
debugealo never reads credential stores. Compose
actions receive only `PATH`, a few Windows system variables and `SSH_AUTH_SOCK`, so
`build.ssh: [default]` can use your SSH agent; debugealo never reads the agent itself.
Remote Docker endpoints are deliberately unsupported.

Default `config.toml` locations are provided by Platformdirs:

| Platform | Location |
| --- | --- |
| Windows | `%LOCALAPPDATA%\debugpilot\config.toml` |
| Linux | `$XDG_CONFIG_HOME/debugpilot/config.toml`, normally `~/.config/debugpilot/config.toml` |
| macOS | `~/Library/Application Support/debugpilot/config.toml` |

```toml
event_queue_size = 256
docker_timeout_seconds = 3
compose_timeout_seconds = 3600
# Optional shell for T on the host: bash, zsh, fish, sh or pwsh. Omit it for Auto.
# host_shell = "zsh"
# Optional. Windows default; Docker Desktop may use dockerDesktopLinuxEngine instead.
docker_endpoint = "npipe:////./pipe/docker_engine"
```

Without `docker_endpoint`, debugealo looks for the local Engine in this order and `doctor`
shows which one it used:

1. `DOCKER_HOST`.
2. The active Docker CLI context (`DOCKER_CONTEXT`, else `currentContext` in
   `$DOCKER_CONFIG/config.json`, default `~/.docker`). Only the context name and its endpoint
   address are read, never credentials or TLS data. Colima makes itself the active context.
3. The standard socket for the platform (`/var/run/docker.sock`, or the
   `docker_engine` pipe on Windows) when it exists, so an existing setup never changes.
4. A well-known tool socket that exists: Colima `~/.colima/default/docker.sock`
   ([Colima FAQ](https://github.com/abiosoft/colima/blob/main/docs/FAQ.md)), Docker Desktop on
   macOS `~/.docker/run/docker.sock`
   ([Docker docs](https://docs.docker.com/desktop/setup/install/mac-permission-requirements/)),
   and rootless Docker `$XDG_RUNTIME_DIR/docker.sock`
   ([Docker docs](https://docs.docker.com/engine/security/rootless/)).
5. The platform default, even if missing, so `doctor` reports a clear error.

Only local Unix sockets and Windows named pipes are accepted from every source; a remote
`DOCKER_HOST` or context (`ssh://`, `tcp://`) is ignored. Docker is still reached through a
private worker, so the variable and context files are read by debugealo itself only to find
the socket path. To pin a socket, set it explicitly; a leading `~` is expanded, for example
`docker_endpoint = "unix://~/.colima/default/docker.sock"`. Docker Desktop may use
`unix:///Users/YOUR_USER/.docker/run/docker.sock`.

The shell that **T** opens on the host is chosen in this order: the one picked in the app
(**Ctrl+P → Shell**, saved in `shell.json` beside `config.toml`), then `host_shell` above, then
**Auto**. Auto is the login shell named by `$SHELL` when it is one of the supported shells and
is installed, otherwise Bash. The list in **Ctrl+P → Shell** shows Auto (with the shell it
resolves to) and every supported shell found on `PATH`; **Enter** chooses, **Esc** closes. A
choice applies to the next **T**; a shell that is already open keeps running. `config.toml` is
never rewritten; delete `shell.json` to go back to `host_shell` or Auto.

The color theme picked in the app (**Ctrl+P → Theme**) is saved in `theme.json` in the
same folder, as `{"version": 1, "theme": "nord"}`; delete it to go back to **debugealo**.

Use `uv run debugealo doctor --config /path/to/config.toml` to select a different file.
Unknown keys, invalid types, remote endpoints, files over 64 KiB, and limits outside their
ranges are errors. Config errors do not print rejected values. Limits: queue 1–10000;
SDK request timeout 1–30 seconds. This timeout is per request; the diagnostic worker also
has an end-to-end deadline of twice that value plus three seconds for startup and cleanup.
`compose_timeout_seconds` (60–3600, default 3600) bounds each Compose action from the
dashboard, including builds; use **Stop CLI** to cancel one earlier.

## Upgrade an existing checkout

After upgrading a checkout that previously installed the `debugpilot` distribution, run
this from the repository root to reinstall the renamed local project while retaining
packages not listed in the lockfile:

```console
uv sync --inexact --frozen --reinstall-package debugealo
```

Only the `debugealo` command is installed; the legacy `debugpilot` command was removed.
Existing configuration stays in the `debugpilot` directories documented above.
Do not rename, copy, or remove existing configuration, launch profiles, or breakpoints.

If Docker is unavailable, start the daemon and verify the endpoint. If permission is
denied, check access under your normal account. No containers are started, stopped,
removed, or executed by `doctor`; only ping and server-version reads are performed.
