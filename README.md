# fpp-mcp

Lets an AI assistant look after a [Falcon Player](https://github.com/FalconChristmas/fpp) (FPP) light show. You ask in plain words, and the assistant uses these tools to check the player, build and edit playlists, change the schedule, upload sequences and control playback.

It is an [MCP](https://modelcontextprotocol.io) server: a small program that works with any AI app that supports MCP. It runs on your computer, next to that app, and talks to your player over your own network.

Things you can ask once it is set up:

- "Is the player healthy, and what plays tonight?"
- "Check every playlist for missing files and wrong lengths."
- "Which sequences are newer on my computer than on the player?"
- "Add Carol of the Bells to Main Show after the second song. Show me first."

For the full list, see [what it can and can't do](docs/coverage.md).

It can also run on the player itself, as an [FPP plugin](docs/plugin.md). This page covers the usual way, on your computer.

This is an independent project. It is not made or supported by the FPP or xLights teams.

## What you need

- **A player running FPP 8 or later.** Every tool has been run against FPP 10.4, but on a Raspberry Pi only the ones that read; see [what has been tested](docs/coverage.md#what-has-been-tested).
- **A computer on the same network as the player.** It has been tested only on macOS. Nothing in the player tools needs a Mac, but saving the password in the Keychain does.
- **[uv](https://docs.astral.sh/uv/getting-started/installation/)**, which installs Python programs. It also fetches Python 3.11 or later if you don't have it.
- **An AI app on that computer that can start local MCP servers.** Many desktop assistants, code editors and command-line assistants can; look for "MCP" in the app's settings or help. An assistant that runs only in a web browser or on a phone usually can't.
- **Your xLights show folder**, if you want to compare or upload files. It is optional.

## Set it up

### 1. Install

```bash
uv tool install git+https://github.com/kylecannon/falcon-player-mcp-plugin
```

Find out where the program went. You need this path in the next step:

```bash
echo "$(uv tool dir --bin)/fpp-mcp"
```

### 2. Find your player's address

Use the address you type in a browser to open FPP, without `http://`, such as `192.168.1.50` or `fpp.local`.

### 3. Connect it to your AI app

Find where your app keeps its MCP servers; its help will say. Many apps use a settings file with an `mcpServers` section, like this. Add the `fpp` part and keep anything already there:

```json
{
  "mcpServers": {
    "fpp": {
      "command": "/path/to/fpp-mcp",
      "args": [],
      "env": {
        "FPP_HOST": "192.168.1.50",
        "FPP_SHOW_DIR": "/path/to/your/xLights show folder"
      }
    }
  }
}
```

Replace the program path, the address and the show folder with your own. Leave `FPP_SHOW_DIR` out if you have no show folder on this computer.

If your app has a form or a command instead, or names the section differently, give it the same things:

| It asks for | Give it |
|---|---|
| Type or transport | `stdio`, sometimes called "local" |
| Command | The full path from step 1 |
| Arguments | None |
| Environment variables | `FPP_HOST`, and `FPP_SHOW_DIR` if you have a show folder |

Then close the app completely and open it again.

### 4. Try it

Ask: **"What is my light show player doing?"** The assistant should answer with the player's FPP version, whether it is playing, and what comes next.

If it doesn't, see [When something goes wrong](#when-something-goes-wrong).

## If your player has a UI password

FPP's password is off unless you turned it on. With it on, every tool needs it.

**On a Mac**, save it in the Keychain. The command asks for it without showing it:

```bash
fpp-mcp set-password 192.168.1.50
```

Use the same address as `FPP_HOST`. `fpp-mcp clear-password 192.168.1.50` removes it again. If your shell can't find `fpp-mcp`, use its full path.

**On other systems**, add `FPP_PASSWORD` next to `FPP_HOST` in your app's MCP settings. It sits there as readable text, so use a password you don't use anywhere else. It is sent only to the player named in `FPP_HOST`.

Don't type the password into a chat. The tools never show it in a reply.

## How it keeps the show safe

- **Dry run.** Every tool that changes something takes `dry_run`, which shows what would be sent and sends nothing. Ask for it with "show me first".
- **The show comes first.** While a playlist plays, these are refused unless you say to force it: changing that playlist, starting something else, stopping at once, turning test mode on, restarting or rebooting, and overwriting the file that is playing. The refusal names what is playing and until when.
- **Some things are never held back.** The assistant can skip, pause, change the volume, stop after the current song, and edit a playlist that isn't playing while the show runs. It can also run any FPP command, including your scripts, with `fpp_command`. That tool refuses only a fixed list of commands that start, stop or switch playlists, or restart or shut down the player. Others, such as starting an effect or playing a media file, run at once.
- **Schedule changes are not held back while a playlist plays.** The tools tell the assistant to show you a dry run and wait for your yes, but that is an instruction it could ignore, not a lock.
- **A copy first.** The first time in a session that a playlist is changed, or the schedule, its old version is saved. Later changes to it in that session are not copied again. Uploads have no copy at all. See [Backups](#backups).
- **Checked afterwards.** After a change, the server reads the player again and reports what is really there. A reboot is the exception, because the player is going down.
- **No guessing.** If a sequence or song isn't on the player, nothing is saved and you get the closest names.

Many AI apps ask before they use a tool. If yours can allow some tools without asking, allow only the ones marked "Reads" in the [tool list](docs/tools.md).

### Backups

Automatic copies go to `FPP backups/<date>/` in your show folder. With no show folder, or if that folder can't be found, they go to `~/.local/share/fpp-mcp/FPP backups/<date>/`. The reply says where. They are in FPP's own format, so you can put one back without an assistant. For a playlist:

```bash
curl -X POST -H "Content-Type: application/json" \
  --data-binary @"playlist Main Show 180000.json" \
  "http://192.168.1.50/api/playlist/Main%20Show"
```

Write spaces in the name as `%20`. For the schedule, send the file, then tell FPP to load it:

```bash
curl -X POST -H "Content-Type: application/json" \
  --data-binary @"schedule entries 180000.json" \
  "http://192.168.1.50/api/schedule"
```

```bash
curl -X POST "http://192.168.1.50/api/schedule/reload"
```

If the player has a password, add `-u admin` and curl asks for it.

`fpp_backup` is different: it saves the player's **whole configuration, including its passwords and tokens**. It lands in the same `FPP backups` folder, where an assistant that can read your files could open it. If your show folder syncs to a cloud service, that file does too.

### Who can do what

- Your AI app starts and stops the server, which opens no port on your computer.
- FPP uses plain `http`, so a password travels your network unencrypted. Use the server on a network you trust, and don't open your player to the internet.
- With no FPP password, anyone on your network can already control the player from its web page.
- The assistant can point the tools at any address, not only your player, and an upload would then send your files there. Check the address before you approve a request that names one. Your saved password goes only to the player it was saved for.
- What the tools reply, such as playlist names and log lines, becomes part of your conversation, so it goes wherever your AI app sends that.

## Things to know about uploads

`fpp_upload` sends each file exactly as it is on your disk. xLights' own upload can do more: it converts a sequence to just the channels your player needs, so the player's copy is often smaller. Uploading the same sequence with `fpp_upload` replaces that smaller copy with the full one.

An upload replaces the player's file of the same name and **keeps no copy of the old one**. If an upload is cut off, the player can be left with part of a file. Ask for the upload again in the same session and it is sent whole. In a new session, ask to send that file "even if it looks unchanged"; otherwise the part-file is taken for a smaller copy and skipped.

By default it sends only files the player lacks or that are newer on your computer. A file that differs only in size is left alone.

## Settings

Set these as environment variables in your app's MCP settings (the `env` part in step 3).

| Setting | What it does | If you leave it out |
|---|---|---|
| `FPP_HOST` | The player's address, with a port if needed | The FPP controller in the show folder's `xlights_networks.xml`, else `fpp.local` |
| `FPP_SHOW_DIR` | Your xLights show folder | Comparing, uploading, the xLights check and reading a sequence file on this computer say it is missing; everything else works |
| `FPP_PASSWORD` | The player's UI password. Used only when `FPP_HOST` is set too | The Mac's Keychain, else no password |
| `FPP_USER` | The user name for that password | `admin` |
| `FPP_TIMEOUT` | Seconds to wait for the player | `10` |
| `FPP_MCP_DATA_DIR` | Where backups go when there is no show folder | `~/.local/share/fpp-mcp` |
| `FPP_MCP_KEYCHAIN` | `off` stops it from using the Keychain | The Keychain is used on a Mac |

You can also name another player in a request: "check the player at 192.168.1.51". On a Mac, save that player's password with `set-password` too.

## When something goes wrong

| What you see | What to do |
|---|---|
| The assistant has no FPP tools | Check the program path in the settings is the full one, then close the app completely and open it again. Many apps list their MCP servers and whether each one connected. |
| "Could not reach FPP at ..." | Open the same address in a browser. If that works, check `FPP_HOST`. On a Mac, also check System Settings, Privacy & Security, Local Network. |
| "... did not answer ... within 10 s" | The player is off, busy or restarting. Wait a minute, or raise `FPP_TIMEOUT`. |
| "The player at ... has a UI password" | Save it as described [above](#if-your-player-has-a-ui-password). |
| "... refused the FPP password" | Save it again. It may have changed on the player. |
| "No show folder is set" | Add `FPP_SHOW_DIR` to your app's MCP settings and restart the app. |
| "... is outside the show folder" | Only files inside `FPP_SHOW_DIR` are read or sent. Move the file or change the setting. |
| A change is refused because something is playing | Wait until it ends, or say to do it anyway. |
| Many files are listed as different, though you changed none | The player's clock may be off. Ask "is the player's clock right?" |

## Update or remove

To get the newest version:

```bash
uv tool install --reinstall git+https://github.com/kylecannon/falcon-player-mcp-plugin
```

To remove it, take the `fpp` entry out of your app's MCP settings, then run:

```bash
uv tool uninstall fpp-mcp
```

On a Mac, run `fpp-mcp clear-password` with the player's address **before** uninstalling if you saved a password. Your `FPP backups` folder stays; delete it yourself if you don't want it.

## More

- [Running it on the player, as a plugin](docs/plugin.md)
- [What it can and can't do](docs/coverage.md)
- [Every tool, and what it uses on the player](docs/tools.md)
- [Working on the code](docs/development.md)
- [MIT licence](LICENSE): use, change and share it freely, with no warranty
