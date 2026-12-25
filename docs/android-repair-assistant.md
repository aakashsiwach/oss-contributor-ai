# Android Repair Assistant — initial implementation

The local Windows tool under `tools/android-repair/` is a separate, optional diagnostic utility. It does not add a new hosted service or change the OSS contribution lifecycle.

## Scope

- Read-only ADB/Fastboot device discovery.
- Basic GUI and report generation.
- Optional local stdio MCP tools for MCP-capable clients on the same PC.
- Future AI log summarization must be advisory only; model output cannot execute commands.

## ChatGPT + USB boundary

A cloud-hosted ChatGPT MCP connection cannot directly access a phone attached to a user's Windows USB port or call a localhost process. The local MCP server is intended for a desktop/IDE MCP host that can launch stdio processes on the user's PC. To use ChatGPT, the user can paste the generated report into a chat, or connect through a supported local desktop bridge if their client explicitly supports local MCP servers.

## PIN / ownership recovery

The project will not implement screen-lock cracking, PIN brute force, exploit-based lock removal, FRP/account bypass, or unauthorized data extraction. Android credential verification protects encrypted user data; a software tool cannot promise non-destructive PIN removal. The supported path is diagnostics and official owner recovery/service guidance. Factory reset may erase local data and may require the previously synced Google account.

## Acceptance checks

- GUI starts without optional MCP package installed.
- Missing ADB/Fastboot binaries produce clear diagnostic messages.
- Device-list commands use argument arrays with `shell=False`.
- MCP exposes only read-only device listing/report functions.
- No model output is executed as a command.
