"""A player stocked for the playlist write tests: 13 songs and one light show.

Each sequence's header names its media the way xLights writes it (a path on the
Mac); FPP's Music folder holds the audio under the file name in that header.
"HUNTRX - How Its Done" is the one whose audio is not named after its title,
and Music also holds a decoy, "How Its Done.mp3", that a guess from the name
would pick.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

# The Mac's clock in these tests: 2026-12-10 4:50:00 PM, UTC-5.
NOW = datetime(2026, 12, 10, 16, 50, 0, tzinfo=timezone(timedelta(hours=-5)))

SONGS = [  # (sequence name without .fseq, media file named in its header, frames at 25 ms)
    ("Lindsey Stirling - Carol of the Bells", "Carol of the Bells.mp3", 6645),
    ("HUNTRX - How Its Done", "Huntrx How its done.mp3", 7160),
    ("Mariah Carey - All I Want for Christmas Is You", "All I Want for Christmas Is You.mp3", 9681),
    ("Trans-Siberian Orchestra - Wizards in Winter", "Wizards in Winter.mp3", 7280),
    ("Brenda Lee - Rockin Around the Christmas Tree", "Rockin Around the Christmas Tree.mp3", 5040),
    ("Pentatonix - Mary Did You Know", "Mary Did You Know.mp3", 8560),
    ("Wham - Last Christmas", "Last Christmas.mp3", 10520),
    ("Bobby Helms - Jingle Bell Rock", "Jingle Bell Rock.mp3", 4400),
    ("Michael Buble - Its Beginning to Look a Lot Like Christmas", "Its Beginning to Look a Lot Like Christmas.mp3", 8240),
    ("Kelly Clarkson - Underneath the Tree", "Underneath the Tree.mp3", 9200),
    ("The Kill - Sleigh Ride", "Sleigh Ride.mp3", 7440),
    ("Burl Ives - A Holly Jolly Christmas", "A Holly Jolly Christmas.mp3", 4320),
    ("Jose Feliciano - Feliz Navidad", "Feliz Navidad.mp3", 8480),
]
LIGHT_SHOW = ("Arcade", 12000)  # no audio: its header has no mf


def meta(name: str, frames: int, mf: str | None) -> dict:
    """GET /api/sequence/<name>/meta as fsequtils -j prints it."""
    headers = {"sp": "xLights 2026.21"}
    if mf:
        headers["mf"] = mf
    return {"Name": name, "Version": "2.0", "ID": "1", "StepTime": 25, "NumFrames": frames,
            "MaxChannel": 7701, "ChannelCount": 7701, "variableHeaders": headers,
            "Ranges": [], "CompressionType": 1, "CompressionTypeString": "zstd"}


def stock(fake) -> None:
    """Sequences, Music and each sequence's header on the fake player."""
    seqs = [f"{n}.fseq" for n, _, _ in SONGS] + [f"{LIGHT_SHOW[0]}.fseq"]
    music = [m for _, m, _ in SONGS] + ["How Its Done.mp3"]
    fake.set_reply("GET", "/api/files/Sequences", {"status": "ok", "files": [
        {"name": s, "mtime": "12/09/26  07:47 PM", "sizeBytes": 1000} for s in seqs]})
    fake.set_reply("GET", "/api/files/Music", {"status": "ok", "files": [
        {"name": m, "mtime": "12/09/26  07:46 PM", "sizeBytes": 1000, "playtimeSeconds": "03m:00s"} for m in music]})
    fake.set_reply("GET", "/api/files/Scripts", {"status": "ok", "files": [
        {"name": "lights-on.sh", "mtime": "12/09/26  07:46 PM", "sizeBytes": 10}]})
    for name, media, frames in SONGS:
        fake.set_reply("GET", f"/api/sequence/{name}.fseq/meta",
                       meta(f"{name}.fseq", frames, f"/Users/demo/Desktop/Light Show/Audio/{media}"))
    fake.set_reply("GET", f"/api/sequence/{LIGHT_SHOW[0]}.fseq/meta", meta(f"{LIGHT_SHOW[0]}.fseq", LIGHT_SHOW[1], None))


def idle(fake) -> None:
    fake.set_reply("GET", "/api/fppd/status", {"status_name": "idle", "current_playlist": {"playlist": ""}})


def playing(fake, playlist: str, index: int = 1, count: int = 3, seconds_remaining: int = 100) -> None:
    """fppd status while `playlist` plays item `index`, started by hand (no scheduler end)."""
    fake.set_reply("GET", "/api/fppd/status", {
        "status_name": "playing", "current_playlist": {"playlist": playlist, "type": "playlist",
                                                       "index": str(index), "count": str(count)},
        "current_sequence": "Lindsey Stirling - Carol of the Bells.fseq",
        "seconds_played": "20", "seconds_remaining": str(seconds_remaining),
        "scheduler": {"enabled": 1, "status": "idle"}})


def entry(name: str, media: str | None, seconds: float) -> dict:
    """An item as FPP stores it (version 4)."""
    if media:
        return {"type": "both", "enabled": 1, "playOnce": 0, "sequenceName": name, "mediaName": media,
                "videoOut": "--Default--", "streamSlot": 1, "extraMediaName": "", "extraMediaOut": "--Default--",
                "extraMediaSlot": 2, "displayMode": "argsOnly", "timecode": "Default", "duration": seconds}
    return {"type": "sequence", "enabled": 1, "playOnce": 0, "sequenceName": name, "timecode": "Default",
            "duration": seconds}


def three_songs(name: str = "Test Show") -> dict:
    """A stored playlist: Carol, Huntrx, Mariah in main; a pause in lead-in."""
    main = [entry(f"{n}.fseq", m, f * 25 / 1000) for n, m, f in SONGS[:3]]
    return {"name": name, "version": 4, "repeat": 0, "loopCount": 0, "desc": "", "random": 0,
            "globalPauseBetweenSequencesMS": 0, "empty": False,
            "leadIn": [{"type": "pause", "enabled": 1, "playOnce": 0, "duration": 5}],
            "mainPlaylist": main, "leadOut": [], "someFieldFppAdds": "kept"}
