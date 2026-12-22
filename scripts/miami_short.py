"""Render and publish one original Vice City commentary Short on a cloud runner."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from cloud_archive import archive, file_digest, storage
from delivery import youtube
from main import LEDGER, V, reserve, store
from render import probe, seconds

BASE = "https://upload.wikimedia.org/wikipedia/commons/"
BEACH = "Une_plage_%C3%A0_Miami_Beach_%28Floride%29_en_f%C3%A9vrier_2022.webm"
PHOTO = "Ocean_Drive_-_Miami_Beach.jpg"
KEY = "original:vice-city-real-miami:cc0:v1"
BACKUP_SHA = "a98f94bc3bdb2c00e0da41306b9405507595e4647639b6496d5e3188bfd47b75"
# This exact attempt failed at OAuth refresh before YouTube accepted an upload request.
OAUTH_REJECTED = "pending:51149337265"
METADATA = {
    "title": "Why Vice City Feels Like Miami | GTA Short",
    "description": (
        "The real Miami Beach gives GTA fans a quick way to read Vice City's visual style. "
        "Original narration and edit by Daily Getaway Clips.\n\n"
        "Miami Beach footage: Benoît Prieur (CC0)\n"
        f"https://commons.wikimedia.org/wiki/File:{BEACH}\n"
        "Ocean Drive photo: Elbert Hampton (CC0)\n"
        f"https://commons.wikimedia.org/wiki/File:{PHOTO}\n"
        "https://creativecommons.org/publicdomain/zero/1.0/\n\n"
        "#GTAVI #ViceCity #MiamiBeach #Shorts"
    ),
    "tags": ["GTAVI", "ViceCity", "MiamiBeach", "Shorts"],
}


def cmd(*args):
    subprocess.run([str(arg) for arg in args], check=True)


def render(root):
    beach, photo = root / "beach.webm", root / "ocean.jpg"
    for url, path in ((BASE + "6/6b/" + BEACH, beach), (BASE + "7/7f/" + PHOTO, photo)):
        cmd("curl", "-fsSL", "--retry", "2", "--max-time", "180", "-A",
            "DailyGetawayClips/1.0 (GitHub: kpateldabears1-beep/gta6-clip-empire)", url, "-o", path)
    with beach.open("rb") as stream:
        if hashlib.file_digest(stream, "sha1").hexdigest() != "4398e3a065c0f6f78aa9eb3b85fa730085289595":
            raise RuntimeError("Downloaded Wikimedia footage differs from the licensed original")
    narration = root / "voice.wav"
    cmd("espeak-ng", "-v", "en-us", "-s", "164", "-w", narration,
        "Vice City in three clues. First, the beach runs right up against the city. "
        "Then look across Ocean Drive. Those pastel hotel fronts and rounded corners are Art Deco. "
        "Add neon after dark, and you've got a street a GTA fan can recognize just from the silhouette.")
    duration = max(19, round(seconds(narration) + .4, 2))
    if duration >= 30:
        raise ValueError("Narration exceeds the edit")
    base = ("scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30")
    font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
    def label(copy, y, size):
        return (f"drawtext=fontfile={font}:text={copy}:fontsize={size}:fontcolor=white:"
                f"x=(w-tw)/2:y={y}:box=1:boxcolor=black@0.68:boxborderw=18")
    credit = label("REAL MIAMI BEACH", 150, 37)
    graph = (
        f"[0:v]{base},trim=duration=7,setpts=PTS-STARTPTS,{credit},{label('Vice City in 3 clues', 350, 66)}[a];"
        f"[1:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
        f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x152638,setsar=1,fps=30,trim=duration=8,"
        f"setpts=PTS-STARTPTS,{credit},{label('Ocean Drive', 650, 70)},{label('Pastels + Art Deco', 1260, 53)}[b];"
        f"[2:v]{base},trim=duration={duration - 15},setpts=PTS-STARTPTS,{credit},"
        f"{label('Would you recognize it?', 350, 61)}[c];[a][b][c]concat=n=3:v=1:a=0[out]"
    )
    video = root / "youtube.mp4"
    cmd("ffmpeg", "-nostdin", "-v", "error", "-i", beach, "-loop", "1", "-framerate", "30", "-i", photo,
        "-ss", "7", "-i", beach, "-i", narration, "-filter_complex_threads", "2",
        "-filter_complex", graph, "-map", "[out]", "-map", "3:a:0",
        "-af", "loudnorm=I=-16:TP=-2:LRA=7,apad", "-t", duration, "-c:v", "libx264",
        "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart", video)
    streams = probe(video)["streams"]
    if not (18 <= seconds(video) < 44 and any(
            (s.get("width"), s.get("height")) == (1080, 1920) for s in streams)
            and any(s.get("codec_name") == "aac" and s.get("channels") == 2 for s in streams)):
        raise ValueError("Invalid vertical Short")
    cmd("ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", video, "-f", "null", "-")
    print(f"Verified decodable vertical Short ({seconds(video):.2f}s)", flush=True)
    return video


def main():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        raise RuntimeError("Run this workflow on the cloud runner")
    db = store()
    resume = sys.argv[1:] == ["--resume"]
    prior = db.hget(LEDGER, KEY)
    if prior and not (resume and prior == OAUTH_REJECTED):
        raise RuntimeError("Short already reserved or published. Inspect the prior run before retrying.")
    with TemporaryDirectory(prefix="miami-short-") as folder:
        root = Path(folder)
        if resume:
            client, bucket = storage()
            video = root / "youtube.mp4"
            client.download_file(bucket, f"videos/{BACKUP_SHA}/youtube.mp4", str(video))
            if file_digest(video) != BACKUP_SHA:
                raise RuntimeError("Restored video differs from the original backup")
            print("Verified exact R2 backup", flush=True)
        else:
            video = render(root)
            archive(root)
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        credentials = Credentials(None, refresh_token=os.environ["YOUTUBE_REFRESH_TOKEN"],
                                  token_uri="https://oauth2.googleapis.com/token",
                                  client_id=os.environ["YOUTUBE_CLIENT_ID"],
                                  client_secret=os.environ["YOUTUBE_CLIENT_SECRET"])
        credentials.refresh(Request())
        if prior == OAUTH_REJECTED:
            # Clear only the known pre-upload rejection. Keep all ambiguous reservations.
            db.eval("if redis.call('HGET', KEYS[1], ARGV[1]) == ARGV[2] then "
                    "return redis.call('HDEL', KEYS[1], ARGV[1]) end return 0",
                    1, LEDGER, KEY, OAUTH_REJECTED)
        run_id = os.environ["GITHUB_RUN_ID"]
        if not reserve(db, [KEY], run_id):
            raise RuntimeError("Daily cap reached")
        receipt = youtube(video, {}, V, with_receipt=True, approved_metadata=METADATA)
        db.hset(LEDGER, KEY, json.dumps({"run": run_id, "youtube": receipt["id"], "receipt": receipt}))
        if receipt["snippet"]["channelId"] != os.environ["YOUTUBE_CHANNEL_ID"]:
            raise RuntimeError("Unexpected destination in YouTube receipt; do not retry.")
        print("YouTube Short: https://www.youtube.com/shorts/" + receipt["id"], flush=True)
        if receipt["status"].get("privacyStatus") != "public":
            raise RuntimeError("YouTube did not report public visibility.")


if __name__ == "__main__":
    main()
