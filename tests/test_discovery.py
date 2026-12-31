import unittest
from datetime import datetime, timezone

from scripts.discovery import discover, valid_video


def item(vid, title, date):
    return {"contentDetails": {"videoId": vid, "videoPublishedAt": date}, "snippet": {"title": title}}


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.data = {
            "playlist": [
                item("playlist001", "Episode", "2025-01-01T00:00:00Z"),
                item("oldvideo001", "Old", "2024-12-31T23:59:59Z"),
            ],
            "uploads1": [
                item("channel0001", "#podcastokoc", "2026-12-30T00:00:00Z"),
                item("channel0002", "No tag", "2026-12-29T00:00:00Z"),
                item("channel0003", "Old upload", "2025-02-01T00:00:00Z"),
            ],
            "uploads2": [item("playlist001", "Episode", "2025-01-01T00:00:00Z")],
        }

    def api(self, path, **kwargs):
        if path == "channels":
            uploads = "uploads1" if kwargs["forHandle"] == "@KemalPaleviTV" else "uploads2"
            return {"items": [{"contentDetails": {"relatedPlaylists": {"uploads": uploads}}}]}
        self.calls.append(kwargs["playlistId"])
        return {"items": self.data[kwargs["playlistId"]]}

    def test_playlist_and_recent_channels(self):
        previous = {"discovery_version": 2, "videos": [
            {"id": "retained001", "title": "Previous", "published_at": "2025-04-01T00:00:00Z",
             "sources": ["@KemalPaleviTV"]}]}
        result = discover(self.api, lambda vid: vid == "channel0002", previous, "playlist",
                          datetime(2026, 12, 31, tzinfo=timezone.utc))
        self.assertEqual({v["id"] for v in result},
                         {"playlist001", "channel0001", "channel0002", "retained001"})
        self.assertEqual(result[0]["id"], "playlist001")
        self.assertNotIn("oldvideo001", {v["id"] for v in result})

    def test_empty_playlist_does_not_replace_inventory(self):
        self.data["playlist"] = []
        with self.assertRaises(RuntimeError):
            discover(self.api, lambda _: False, playlist_id="playlist")

    def test_previous_unrestricted_inventory_is_not_imported(self):
        previous = {"videos": [{"id": "random00001", "title": "Other",
                    "published_at": "2025-01-01T00:00:00Z", "sources": ["playlist"]}]}
        result = discover(self.api, lambda _: False, previous, "playlist",
                          datetime(2026, 12, 31, tzinfo=timezone.utc))
        self.assertNotIn("random00001", {v["id"] for v in result})

    def test_missing_date_and_private_are_excluded(self):
        self.assertFalse(valid_video({"id": "playlist001", "title": "Episode"}))
        self.assertFalse(valid_video({"id": "playlist001", "title": "Private video",
                                      "published_at": "2025-01-01"}))
