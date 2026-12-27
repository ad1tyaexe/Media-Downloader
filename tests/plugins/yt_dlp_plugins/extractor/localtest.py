"""yt-dlp test plugin: a virtual extractor served from the local test fixtures.

Only loaded when ``tests/plugins`` is on PYTHONPATH, so normal use is unaffected.
"""

from __future__ import annotations

from yt_dlp.extractor.common import InfoExtractor


class LocalTestIE(InfoExtractor):
    IE_NAME = "localtest"
    _VALID_URL = r"http://127\.0\.0\.1:8765/virtual/(?P<id>[A-Za-z0-9_-]+)"

    def _real_extract(self, url):
        video_id = self._match_id(url)
        base = "http://127.0.0.1:8765/"
        return {
            "id": video_id,
            "title": f"Virtual Test Clip {video_id}",
            "description": "A virtual clip used by the Media Downloader test suite.\nSecond line of the description.",
            "uploader": "Local Tester",
            "uploader_id": "local",
            "channel": "Local Channel",
            "upload_date": "20261226",
            "duration": 3,
            "webpage_url": url,
            "thumbnail": base + "thumb.jpg",
            "formats": [
                {
                    "format_id": "18",
                    "ext": "mp4",
                    "width": 640,
                    "height": 360,
                    "fps": 25,
                    "vcodec": "avc1.42001e",
                    "acodec": "mp4a.40.2",
                    "url": base + "sample.mp4",
                    "filesize": 120377,
                    "format_note": "360p",
                },
                {
                    "format_id": "22",
                    "ext": "mp4",
                    "width": 1280,
                    "height": 720,
                    "fps": 25,
                    "vcodec": "avc1.64001f",
                    "acodec": "mp4a.40.2",
                    "url": base + "hd.mp4",
                    "filesize": 112132,
                    "format_note": "720p",
                },
                {
                    "format_id": "137",
                    "ext": "mp4",
                    "width": 1280,
                    "height": 720,
                    "fps": 25,
                    "vcodec": "avc1.64001f",
                    "acodec": "none",
                    "url": base + "video_only.mp4",
                    "filesize": 90000,
                    "format_note": "720p video only",
                },
                {
                    "format_id": "43",
                    "ext": "webm",
                    "width": 640,
                    "height": 360,
                    "fps": 25,
                    "vcodec": "vp9",
                    "acodec": "opus",
                    "url": base + "clip.webm",
                    "filesize": 107629,
                    "format_note": "360p webm",
                },
                {
                    "format_id": "248",
                    "ext": "webm",
                    "width": 640,
                    "height": 360,
                    "fps": 25,
                    "vcodec": "vp9",
                    "acodec": "none",
                    "url": base + "video_only.webm",
                    "filesize": 80000,
                    "format_note": "360p webm video only",
                },
                {
                    "format_id": "140",
                    "ext": "m4a",
                    "vcodec": "none",
                    "acodec": "mp4a.40.2",
                    "abr": 128,
                    "asr": 44100,
                    "audio_channels": 1,
                    "url": base + "audio_only.m4a",
                    "filesize": 40000,
                    "format_note": "m4a audio",
                },
                {
                    "format_id": "251",
                    "ext": "webm",
                    "vcodec": "none",
                    "acodec": "opus",
                    "abr": 64,
                    "asr": 48000,
                    "audio_channels": 1,
                    "url": base + "audio_only.opus",
                    "filesize": 20000,
                    "format_note": "opus audio",
                },
            ],
            "subtitles": {
                "en": [{"url": base + "manual.srt", "ext": "srt", "name": "English"}],
                "de": [{"url": base + "manual.srt", "ext": "srt", "name": "German"}],
            },
            "automatic_captions": {
                "en": [{"url": base + "subs.vtt", "ext": "vtt", "name": "English (auto)"}],
                "en-US": [{"url": base + "subs.vtt", "ext": "vtt", "name": "English (US, auto)"}],
            },
        }
