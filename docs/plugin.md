# Run it on the player, as an FPP plugin

The plugin runs fpp-mcp on the player itself. Any computer on your network with an AI app that supports MCP over HTTP can then use it, with nothing else installed on that computer.

> **Not yet proven on a Raspberry Pi.** Installing, updating, using and removing it have been tested with FPP 10.4 on a virtual 64-bit Debian 13 computer, from a local copy of this repository. Downloading it from GitHub hasn't been tried, and on a real Pi only an early version has run. Try it when no show depends on it. See [what has been tested](coverage.md#what-has-been-tested).

## Which one to use

| | On your computer ([README](../README.md)) | On the player (this page) |
|---|---|---|
| Works with | AI apps that can start a local MCP server | AI apps that can use an MCP server by its address and reach your network |
| Install on | Each computer that uses it | The player, once |
| Check, play, schedule and edit playlists | Yes | Yes |
| Compare, upload, check outputs against xLights, download a full backup | Yes | No, because it can't see your show folder |
| Backups of playlists and the schedule | On your computer | On the player |
| Needs | FPP 8 or later | FPP 10 or later on a Raspberry Pi or Debian, with internet access during the install |

Some apps connect to an MCP address from their maker's servers instead of from your computer. Those can't reach your player. Don't open your player to the internet to get around that; use the server on your computer instead.

You can use both at once. Give them different names in your app.

## Install

The plugin uses about 45 MB of disk. It uses 55 to 80 MB of memory: the first was measured on a 32-bit Raspberry Pi with the early version, the second on 64-bit Debian.

**From FPP's web page:**

1. In FPP's settings, under UI, set **User Interface Level** to **Developer**. Below that level, FPP doesn't accept a plugin's address. Note what it was, so you can set it back afterwards.
2. Open the **Plugin Manager**.
3. Paste `https://github.com/kylecannon/alcon-player-mcp-plugin` into the search box.
4. Find **FPP MCP**, marked "Manual URL", and install it.
5. FPP shows a red warning: a plugin installed by its address runs its code as root, with full access to the player, and FPP recommends this only for developers. That is true of this plugin too, because it isn't in FPP's reviewed list. Go on with **Install anyway** only if you trust this repository.

The plugin's scripts run as root while it is installed, updated, started, stopped and removed. The server itself runs as the ordinary `fpp` user.

**Or over SSH**, signed in as `fpp`:

```bash
/opt/fpp/scripts/install_plugin fpp-mcp https://github.com/kylecannon/alcon-player-mcp-plugin.git main
```

Over SSH, the name must be exactly `fpp-mcp`. Either way, it downloads its Python packages into its own folder and leaves the player's own Python alone. It ends by saying the server is starting. FPP doesn't need a restart.

If the download fails, check the player's internet connection and install it again, or run this over SSH:

```bash
/opt/fpp/scripts/install_plugin --run-install-script fpp-mcp
```

## Choose who may change things

Open FPP in a browser and go to **Content Setup > FPP MCP**. The page shows the address to use.

| On the player | Reading | Changing |
|---|---|---|
| FPP's UI password is on | Needs the password | Needs the password |
| No UI password, no token | Anyone on your network | Nobody |
| No UI password, a token set | Anyone on your network | Needs the token |

**The token stops accidents, not people.** Without a UI password, FPP lets anyone on your network read or replace its settings, the token included. They could also change the show from FPP's own web page. To keep people out, turn on FPP's UI password.

To make a token, run this on any computer, paste the result into **Token for changes** on that page and save it:

```bash
openssl rand -hex 24
```

## Connect your AI app

Add a server in your app's MCP settings with these details, using your player's address:

| It asks for | Give it |
|---|---|
| Name | `fpp-player` |
| Type or transport | HTTP, also called "Streamable HTTP" or "remote" |
| Address (URL) | `http://192.168.1.50/api/plugin/fpp-mcp/mcp` |
| Headers | See below |

In a settings file, it often looks like this. Some apps name the fields differently:

```json
{
  "mcpServers": {
    "fpp-player": {
      "type": "http",
      "url": "http://192.168.1.50/api/plugin/fpp-mcp/mcp",
      "headers": {
        "X-FPP-MCP-Token": "YOUR_TOKEN"
      }
    }
  }
}
```

Which header to send:

- **Reading only, with no UI password:** none. Leave `headers` out.
- **With a token:** `X-FPP-MCP-Token`, with your token.
- **With FPP's UI password:** `Authorization`, with `Basic ` and the text this command prints. It asks for the password without showing it:

```bash
python3 -c "import base64, getpass; print(base64.b64encode(('admin:' + getpass.getpass()).encode()).decode())"
```

That text is your password in another spelling, not a scrambled one. Both it and the token are usually kept as readable text in your app's settings, and travel your network unencrypted.

Restart the app and ask: **"What is my light show player doing?"**

The protections in [How it keeps the show safe](../README.md#how-it-keeps-the-show-safe) apply here too. Without permission to change things, a dry run is refused as well.

## When something goes wrong

| What you see | What to do |
|---|---|
| 404 | The plugin isn't installed, or its folder isn't named `fpp-mcp`. |
| 401 | FPP's UI password is on and your app didn't send it, or it changed. Correct the `Authorization` header. |
| 502, "The FPP MCP server on this player did not answer" | It is starting or stopped. Wait a few seconds. If it stays, restart fppd when no show is playing. |
| An error right after asking for a restart of FPP | Expected: the server stops with fppd, so its answer is lost. The restart usually worked. Ask for the player's status a minute later. |
| "Nothing was changed: this player has no UI password and the request carried no valid X-FPP-MCP-Token" | Set a token and send it in the header, or correct it. |
| It worked, then stopped after a restart | Look in `logs/plugin-fpp-mcp.log`, in FPP's File Manager under Logs. |

The log never contains the token.

## Update or remove

Update or remove it in FPP's Plugin Manager, or over SSH.

To update:

```bash
/opt/fpp/scripts/upgrade_plugin fpp-mcp
```

To remove:

```bash
/opt/fpp/scripts/uninstall_plugin fpp-mcp
```

Then take `fpp-player` out of your app's MCP settings.

Removing it deletes the server, its packages, its log and the token. It **keeps** your backups in `plugindata/fpp-mcp/` in FPP's media folder, usually `/home/fpp/media`. Delete that folder yourself if you don't want them.

## What it changes on the player

- `plugins/fpp-mcp/`: the program and its packages.
- `config/plugin.fpp-mcp`: the token.
- `plugindata/fpp-mcp/`: copies of playlists and the schedule from before a change.
- `logs/plugin-fpp-mcp.log`: its log.
- One entry in the Content Setup menu.
- One background program, run as the `fpp` user. It starts and stops with fppd, and only the player itself can reach it directly.

It sends nothing to anyone except its replies to the apps that ask.
