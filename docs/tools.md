# Tools

Written by `docs/make_tools.py` from the code; edit that file, not this one.

- **Reads** tools change nothing. **Changes** tools can, and each takes `dry_run` to show what it would do first.
- Tools in the last table work with files on your computer, so they need the server running there. The others need only the player, except that `fpp_fseq_info` can also read a sequence in your show folder when given `path`.
- Every tool also takes `host`, to ask a player other than the one in `FPP_HOST`. Where `verbose` is listed, it returns FPP's own full reply.
- The last column names the FPP routes a tool is built on. A tool may read a few more to check names or confirm the result.

## See how the player is

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_status` | Reads | What is playing, time left, what comes next, volume, test mode and warnings | `verbose` | GET /api/fppd/status, /api/system/info |
| `fpp_health` | Reads | Whether anything needs attention: warnings, disk, temperature, memory, clock | `verbose` | GET /api/system/status, /api/fppd/warnings, /api/time |
| `fpp_logs` | Reads | The newest lines of FPP's log, with an optional text filter | `lines`, `grep`, `verbose` | GET /api/file/Logs/fppd.log, /api/fppd/log |
| `fpp_files` | Reads | The files in one of the player's folders, with sizes and dates | `dir`, `pattern`, `verbose` | GET /api/files/{folder} |
| `fpp_fseq_info` | Reads | What a sequence file says about itself: length, channels and its song | `name`, `path`, `verbose` | GET /api/sequence/{name}/meta |

## Playlists

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_playlists` | Reads | Every playlist with its number of items and running time | `verbose` | GET /api/playlists/validate |
| `fpp_playlist_get` | Reads | One playlist, item by item | `name`, `verbose` | GET /api/playlist/{name} |
| `fpp_playlist_validate` | Reads | Missing files, wrong lengths, and items that are turned off or empty | `name`, `verbose` | GET /api/playlists/validate, /api/playlist/{name}, /api/sequence/{name}/meta, /api/files/Music |
| `fpp_playlist_save` | Changes | Create or replace a playlist from sequence names; songs and lengths are looked up | `name`, `main`, `lead_in`, `lead_out`, `repeat`, `random`, `desc`, `dry_run`, `force` | POST /api/playlist/{name} |
| `fpp_playlist_add` | Changes | Add items at the end or at a position | `name`, `items`, `section`, `position`, `dry_run`, `force` | POST /api/playlist/{name} |
| `fpp_playlist_remove` | Changes | Remove one item | `name`, `section`, `index`, `sequence`, `dry_run`, `force` | POST /api/playlist/{name} |
| `fpp_playlist_move` | Changes | Move one item | `name`, `section`, `index`, `to`, `dry_run`, `force` | POST /api/playlist/{name} |
| `fpp_playlist_set_item` | Changes | Turn one item on or off | `name`, `section`, `index`, `enabled`, `play_once`, `dry_run`, `force` | POST /api/playlist/{name} |
| `fpp_playlist_copy` | Changes | Copy a playlist to a new name | `name`, `new_name`, `dry_run` | POST /api/playlist/{name} |
| `fpp_playlist_delete` | Changes | Delete a playlist | `name`, `dry_run`, `force` | DELETE /api/playlist/{name} |

## Schedule

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_schedule_get` | Reads | The schedule's entries, highest priority first | `verbose` | GET /api/schedule |
| `fpp_schedule_preview` | Reads | What will play on each of the next 1 to 31 days | `days`, `verbose` | GET /api/fppd/schedule/range |
| `fpp_schedule_entry_add` | Changes | Add one entry | `entry`, `position`, `dry_run` | POST /api/schedule, /api/schedule/reload |
| `fpp_schedule_entry_remove` | Changes | Remove one entry | `position`, `playlist`, `dry_run` | POST /api/schedule, /api/schedule/reload |
| `fpp_schedule_set` | Changes | Replace the whole schedule | `entries`, `dry_run` | POST /api/schedule, /api/schedule/reload |

## Playback

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_play` | Changes | Start a playlist or one sequence, optionally at a given item | `playlist`, `sequence`, `repeat`, `start_item`, `dry_run`, `force` | POST /api/playlist/{name}/start/{repeat}, /api/command/Start Playlist At Item |
| `fpp_stop` | Changes | Stop after this item, at the end of the playlist, or at once | `mode`, `dry_run`, `force` | POST /api/playlists/stopgracefully, /api/playlists/stopgracefullyafterloop, /api/playlists/stop |
| `fpp_next` | Changes | Skip to the next item | `dry_run` | POST /api/command/Next Playlist Item |
| `fpp_prev` | Changes | Go back one item | `dry_run` | POST /api/command/Prev Playlist Item |
| `fpp_pause` | Changes | Pause | `dry_run` | POST /api/playlists/pause |
| `fpp_resume` | Changes | Resume after a pause | `dry_run` | POST /api/playlists/resume |
| `fpp_volume` | Changes | Read or set the volume | `level`, `dry_run` | GET and POST /api/system/volume |

## Test the lights and run the player

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_test_mode` | Changes | Light everything, a channel range or one model with a test pattern | `on`, `pattern`, `channels`, `colour`, `cycle_ms`, `dry_run`, `force` | GET and POST /api/testmode, GET /api/models |
| `fpp_command` | Changes | Run any FPP command by name, including your scripts | `name`, `args`, `dry_run`, `force` | GET /api/commands, POST /api/command/{name} |
| `fpp_restart_fppd` | Changes | Restart FPP's player program | `dry_run`, `force` | POST /api/system/fppd/restart |
| `fpp_reboot` | Changes | Reboot the player | `dry_run`, `force` | POST /api/system/reboot |

## Between your computer and the player

| Tool | | What it does | Arguments | FPP routes |
|---|---|---|---|---|
| `fpp_compare` | Reads | Which files are missing or older on the player than in your show folder | `local_dir`, `dir`, `pattern`, `verbose` | GET /api/files/{folder} |
| `fpp_upload` | Changes | Send sequences and songs from your show folder | `paths`, `only_changed`, `dry_run`, `force` | POST /api/file/{folder}/{name} |
| `fpp_outputs` | Reads | Whether the player's outputs match your xLights controllers | `verbose` | GET /api/channel/output/universeOutputs |
| `fpp_backup` | Changes | Save the player's whole configuration, passwords included, to your computer | `dry_run` | POST /api/backups/configuration, GET /api/backups/configuration/JsonBackups/{file} |
