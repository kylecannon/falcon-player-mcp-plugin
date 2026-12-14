# What it can and can't do

| Mark | Meaning |
|---|---|
| ✅ Yes | There is a tool for it |
| 🟡 Partly | It works, with the limit named |
| 🔧 By command | No tool of its own. The assistant can send FPP's own command for it with `fpp_command`, which checks only the command's name and how many arguments it has |
| ❌ No | Not covered. Use FPP's web page, or xLights |

The commands named here are the ones FPP 10.4 has. Yours may have more or fewer, and plugins can add their own. For arguments and FPP routes, see the [tool list](tools.md).

## Watch the player

| You want to | | With | Good to know |
|---|---|---|---|
| See what is playing, the time left and what comes next | ✅ Yes | `fpp_status` | |
| Check warnings, disk, temperature, memory and the clock | ✅ Yes | `fpp_health` | |
| Read FPP's main log | ✅ Yes | `fpp_logs` | Up to 1,000 lines. A text filter looks through the last 2,000 |
| Read FPP's other logs | ❌ No | | `fpp_files` shows their names and sizes |
| List the player's sequences, songs, videos, images, scripts and effects | ✅ Yes | `fpp_files` | Names, sizes and dates, not what is inside |
| See a sequence's length, channels and song | ✅ Yes | `fpp_fseq_info` | |
| Look after several players | 🟡 Partly | `host`, on every tool | One player per request. It doesn't list or set up MultiSync |
| Be told when something breaks | ❌ No | | It answers when asked. It doesn't watch by itself |

## Playlists

| You want to | | With | Good to know |
|---|---|---|---|
| List and read playlists | ✅ Yes | `fpp_playlists`, `fpp_playlist_get` | |
| Find missing files, wrong lengths and empty items | 🟡 Partly | `fpp_playlist_validate` | Checks up to 25 playlists at a time, and says what it skipped. It can't compare a video's length |
| Create or replace a playlist | ✅ Yes | `fpp_playlist_save` | Replacing one sets FPP's pause between sequences to 0, and clears the description unless you give one |
| Add sequences with their song or video, pauses, scripts and FPP commands | ✅ Yes | `fpp_playlist_add` | The files must already be on the player |
| Add a song or video without a sequence, an image, or another playlist | ❌ No | | Ones already there are kept when you change other items |
| Remove or reorder items | ✅ Yes | `fpp_playlist_remove`, `fpp_playlist_move` | Moving works within the lead-in, main or lead-out part, not between them |
| Turn an item on or off | ✅ Yes | `fpp_playlist_set_item` | It can also set "play once", but FPP 10.4 ignores that |
| Change an item, such as the length of a pause | 🟡 Partly | Remove it, then add it again | |
| Change only a playlist's repeat, random or description | 🟡 Partly | `fpp_playlist_save` | Saves the whole playlist again |
| Copy or delete a playlist | ✅ Yes | `fpp_playlist_copy`, `fpp_playlist_delete` | |
| Rename a playlist | 🟡 Partly | Copy it, then delete the old one | The schedule keeps the old name until you change it |

## Schedule

| You want to | | With | Good to know |
|---|---|---|---|
| Read the schedule, and see what will play on coming days | ✅ Yes | `fpp_schedule_get`, `fpp_schedule_preview` | Up to 31 days ahead |
| Add or remove an entry | ✅ Yes | `fpp_schedule_entry_add`, `fpp_schedule_entry_remove` | Playlists, sequences or commands; weekdays, dates, and times such as sunset with an offset |
| Change an entry, or turn one on or off | 🟡 Partly | `fpp_schedule_set`, or remove it and add it again | `fpp_schedule_set` replaces the whole schedule |
| Give a date by name, such as a holiday | ❌ No | | New entries need dates like 2026-12-24. Entries already there are kept as they are |
| Extend what is playing now | 🔧 By command | `Extend Schedule` | |

## Playback

| You want to | | With | Good to know |
|---|---|---|---|
| Start a playlist or one sequence | ✅ Yes | `fpp_play` | A playlist can start at a given item |
| Stop after this item, after this pass, or at once | ✅ Yes | `fpp_stop` | |
| Skip, go back, pause and resume | ✅ Yes | `fpp_next`, `fpp_prev`, `fpp_pause`, `fpp_resume` | |
| Read or set the volume | ✅ Yes | `fpp_volume` | |
| Play a song or video by itself | 🔧 By command | `Play Media`, `Stop Media` | Not held back while a show plays |
| Start or stop an effect, or draw on an overlay model | 🔧 By command | `Effect Start`, `Effect Stop`, `Overlay Model Effect` | Not held back while a show plays |
| Run a script | 🔧 By command | `Run Script` | Not held back while a show plays |
| Jump to a point inside a song | ❌ No | | |

## Lights and outputs

| You want to | | With | Good to know |
|---|---|---|---|
| Test every light, a channel range or one model | ✅ Yes | `fpp_test_mode` | One colour, a red, green and blue cycle, or a chase. The model must be set up in FPP |
| Use FPP's other test patterns | 🔧 By command | `Test Start` | |
| Turn the outputs on or off | 🔧 By command | `Outputs On`, `Outputs Off` | |
| Check the outputs against xLights | 🟡 Partly | `fpp_outputs` 💻 | Compares the total channel count and lists both sides. Only network outputs (E1.31, Art-Net, DDP, KiNet), not lights wired to the player itself |
| Change outputs, controllers or models | ❌ No | | |

## Files and backups

💻 marks tools that need the server on your computer. The [plugin](plugin.md) doesn't have them.

| You want to | | With | Good to know |
|---|---|---|---|
| See which files are missing or out of date on the player | ✅ Yes | `fpp_compare` 💻 | Compares sizes and dates, not contents |
| Upload sequences and songs | 🟡 Partly | `fpp_upload` 💻 | Sent exactly as they are. It doesn't convert a sequence to the player's channels as xLights can, and keeps no copy of what it replaces |
| Upload videos, images or scripts | ❌ No | | |
| Download, rename or delete files on the player | ❌ No | | |
| Keep the old version of a playlist or the schedule | ✅ Yes | Automatic | Before the first change in each session |
| Put an old version back | 🟡 Partly | [By hand, with one or two commands](../README.md#backups) | No tool does it |
| Save the player's whole configuration | ✅ Yes | `fpp_backup` 💻 | The file holds the player's passwords |
| Restore the whole configuration | ❌ No | | |
| Create, edit or render sequences | ❌ No | | That is xLights' job |

## Run the player

| You want to | | With | Good to know |
|---|---|---|---|
| Restart FPP's player program, or reboot | ✅ Yes | `fpp_restart_fppd`, `fpp_reboot` | |
| Shut the player down | 🔧 By command | `Shutdown` | Someone has to switch it on again by hand |
| Switch between player and remote mode | 🔧 By command | `Switch To Player Mode`, `Switch To Remote Mode` | |
| Use a plugin's own commands | 🔧 By command | `fpp_command` | If the plugin adds commands to FPP |
| Change settings, the network or the UI password | ❌ No | | |
| Update FPP, or install and remove plugins | ❌ No | | |

## What has been tested

Every tool has automatic tests against a stand-in player. It has also been run by hand in two places: a Raspberry Pi that runs a real show, where nothing was changed, and a test player, which is the real FPP on a virtual 64-bit Debian 13 computer with no lights.

| | Raspberry Pi, FPP 10.4 | Test player, FPP 10.4 |
|---|---|---|
| The 12 tools that only read | ✅ All of them | ✅ All of them |
| The 23 tools that can change something | ❌ Only the dry runs of `fpp_playlist_add` and `fpp_upload` | ✅ All of them, each result read back from FPP |
| The server on your computer, with FPP's UI password on | ❌ Not yet | ✅ Yes |
| The plugin: install, update, reinstall and uninstall | 🟡 Only an early version, installed and removed by a script | ✅ Yes |
| The plugin's server after a restart of FPP, or of the player | ❌ Not yet | ✅ Comes back by itself |
| Lights on real controllers | ❌ Not yet | ❌ It has none |

FPP 8, 9 and 11 have not been tried. Versions before 8 are refused.

Until the first column is filled in, ask for a dry run first, and try changes when no show depends on them.
