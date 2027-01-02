import contextlib
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import bot

YOUTUBE = "https://youtu.be/dQw4w9WgXcQ"


def link(update_id, url, user=10):
    return {"update_id": update_id, "message": {
        "from": {"id": user}, "chat": {"id": user, "type": "private"}, "text": url}}


def tap(update_id, data, user=10):
    return {"update_id": update_id, "callback_query": {
        "id": "cb", "from": {"id": user}, "data": data,
        "message": {"message_id": 5, "chat": {"id": user, "type": "private"}}}}


class QualityButtonTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        directory = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "q.sqlite3"))
        stack.enter_context(patch.object(bot, "ALLOWED_RAW", "10,20"))
        self.api = stack.enter_context(patch.object(bot, "api_call", return_value={}))
        bot.init_queue_db()

    def buttons(self):
        method, params = self.api.call_args.args
        self.assertEqual(method, "sendMessage")
        return [b["callback_data"] for b in params["reply_markup"]["inline_keyboard"][0]]

    def calls(self, method):
        return [c.args[1] for c in self.api.call_args_list if c.args[0] == method]

    def test_choice_is_queued_once_with_its_quality(self):
        bot.handle(link(1, YOUTUBE))
        data = self.buttons()
        self.assertEqual([d.rsplit(":", 1)[1] for d in data], ["480", "720", "mp3"])
        self.assertTrue(all(len(d.encode()) <= 64 for d in data))
        self.assertIsNone(bot.claim_next_job())

        bot.handle(tap(2, data[0]))
        self.assertIn("480p", self.calls("editMessageText")[0]["text"])
        bot.handle(tap(3, data[1]))
        job = bot.claim_next_job()
        self.assertEqual((job["url"], job["quality"]), (YOUTUBE, "480"))
        self.assertIsNone(bot.claim_next_job())
        self.assertEqual(len(self.calls("answerCallbackQuery")), 2)

    def test_redelivered_link_reuses_the_same_request(self):
        bot.handle(link(1, YOUTUBE))
        first = self.buttons()
        bot.handle(link(1, YOUTUBE))
        self.assertEqual(self.buttons(), first)

    def test_other_users_cannot_use_a_button(self):
        bot.handle(link(1, YOUTUBE))
        data = self.buttons()[0]
        bot.handle(tap(2, data, user=20))
        bot.handle(tap(3, data, user=99))
        self.assertIsNone(bot.claim_next_job())

    def test_malformed_button_data_is_ignored(self):
        for data in ("", "q:1:1080", "q:-1:480", "q:1:480;", None):
            self.assertIsNone(bot.handle(tap(2, data)))
        self.assertIsNone(bot.claim_next_job())

    def test_full_queue_keeps_the_choice_available(self):
        bot.handle(link(1, YOUTUBE))
        data = self.buttons()[2]
        with patch.object(bot, "MAX_QUEUE_PER_USER", 0):
            bot.handle(tap(2, data))
        self.assertEqual(self.calls("editMessageText"), [])
        bot.handle(tap(3, data))
        self.assertEqual(bot.claim_next_job()["quality"], "mp3")

    def test_expired_request_is_refused(self):
        bot.handle(link(1, YOUTUBE))
        data = self.buttons()[0]
        with patch.object(bot, "QUALITY_REQUEST_TTL", -1):
            bot.handle(tap(2, data))
        self.assertIsNone(bot.claim_next_job())

    def test_database_failure_does_not_acknowledge_a_choice(self):
        with patch.object(bot, "quality_request_url", side_effect=sqlite3.OperationalError("busy")):
            self.assertIs(bot.handle(tap(2, "q:1:480")), False)

    def test_soundcloud_is_queued_without_buttons(self):
        bot.handle(link(1, "https://soundcloud.com/a/b"))
        self.assertIsNone(bot.claim_next_job()["quality"])

    def test_queue_from_previous_version_is_upgraded(self):
        bot.enqueue_job(1, 10, 10, YOUTUBE)
        with contextlib.closing(bot.queue_connection()) as connection:
            connection.execute("ALTER TABLE queue_jobs DROP COLUMN quality")
            connection.commit()
        bot.init_queue_db()
        job = bot.claim_next_job()
        self.assertEqual((job["url"], job["quality"]), (YOUTUBE, None))


class SourceQualityTests(unittest.TestCase):
    def test_x_variant_uses_the_shorter_side(self):
        def variant(size):
            return (1920, 1, f"https://video.twimg.com/v/avc1/{size}/a.mp4", "mp4")
        portrait = [variant(s) for s in ("1080x1920", "720x1280", "480x852", "320x568")]
        for limit, expected in ((480, "480x852"), (720, "720x1280")):
            best = max(portrait, key=lambda c: bot._x_quality_rank(c, limit))
            self.assertIn(expected, best[2])
        best = max(portrait[:2], key=lambda c: bot._x_quality_rank(c, 480))
        self.assertIn("720x1280", best[2])

    def test_extractor_receives_quality_and_configured_limit(self):
        for quality, argument in (("480", "480"), ("720", "720"), ("mp3", "audio")):
            reply = subprocess.CompletedProcess([], 1, '{"ok":false,"reason":"x"}')
            with patch.object(bot.subprocess, "run", return_value=reply) as run:
                with self.assertRaises(ValueError):
                    bot.download_youtube(YOUTUBE, Path("/tmp"), quality)
            self.assertEqual(run.call_args.args[0][-1], argument)
            self.assertEqual(run.call_args.kwargs["env"]["MAX_VIDEO_BYTES"], str(bot.MAX_BYTES))

    def test_broadcast_720_does_not_prefer_480(self):
        self.assertIn("best[height<=720]/best",
                      bot.x_broadcast_download_args("https://x.com/i/broadcasts/1", Path("/tmp"), "720"))


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg is required")
class InlineVideoTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def media(self, name, *options, audio=True):
        path = self.folder / name
        command = ["ffmpeg", "-loglevel", "error", "-f", "lavfi",
                   "-i", "testsrc=size=128x72:rate=10:duration=2"]
        if audio:
            command += ["-f", "lavfi", "-i", "sine=duration=2"]
        subprocess.run([*command, *options, str(path)], check=True)
        return path

    H264 = ("-c:v", "libx264", "-pix_fmt", "yuv420p")

    def send(self, path, local=True, **kwargs):
        with patch.object(bot, "LOCAL_API_MODE", local), \
             patch.object(bot, "api_call", return_value={"message_id": 1}) as api:
            bot.send_video(10, path, **kwargs)
        return api

    def test_h264_video_is_sent_inline_and_made_streamable(self):
        path = self.media("nova.mp4", *self.H264)
        self.assertFalse(bot.is_streamable_mp4(path))
        method, params = self.send(path).call_args.args
        self.assertEqual(method, "sendVideo")
        self.assertEqual((params["width"], params["height"], params["duration"]), (128, 72, 2))
        self.assertTrue(params["supports_streaming"])
        self.assertTrue(bot.is_streamable_mp4(self.folder / "nova-stream.mp4"))

    def test_mega_video_is_sent_inline_without_rewriting(self):
        path = self.media("mine.mp4", *self.H264)
        before = path.read_bytes()
        self.assertEqual(self.send(path, rewrite=False).call_args.args[0], "sendVideo")
        self.assertEqual(path.read_bytes(), before)

    def test_unplayable_codec_is_sent_as_document(self):
        path = self.media("nova.mp4", "-c:v", "mpeg4")
        self.assertEqual(self.send(path).call_args.args[0], "sendDocument")

    def test_rejected_video_falls_back_to_document_only_on_http_400(self):
        path = self.media("nova.mp4", *self.H264, "-movflags", "+faststart")
        with patch.object(bot, "LOCAL_API_MODE", True), \
             patch.object(bot, "api_call", side_effect=[bot.TelegramApiError(400), {}]) as api:
            bot.send_video(10, path)
        self.assertEqual([c.args[0] for c in api.call_args_list], ["sendVideo", "sendDocument"])
        with patch.object(bot, "LOCAL_API_MODE", True), \
             patch.object(bot, "api_call", side_effect=TimeoutError) as api:
            with self.assertRaises(TimeoutError):
                bot.send_video(10, path)
        self.assertEqual(api.call_count, 1)

    def test_rotated_video_reports_displayed_size(self):
        path = self.media("a.mp4", *self.H264)
        rotated = self.folder / "b.mp4"
        subprocess.run(["ffmpeg", "-loglevel", "error", "-display_rotation", "90", "-i", str(path),
                        "-c", "copy", str(rotated)], check=True)
        info = bot.probe_video(rotated)
        self.assertEqual((info["width"], info["height"]), (72, 128))

    def test_mp3_conversion_and_missing_audio(self):
        output = bot.convert_to_mp3(self.media("nova.mp4", *self.H264))
        self.assertEqual(output.name, "nova.mp3")
        self.assertGreater(output.stat().st_size, 1000)
        with self.assertRaises(ValueError):
            bot.convert_to_mp3(self.media("silent.mp4", *self.H264, audio=False))

    def test_cloud_upload_includes_video_fields_and_matching_length(self):
        path = self.media("nova.mp4", *self.H264, "-movflags", "+faststart")
        sent, headers = [], {}

        class Connection:
            def putrequest(self, *args): self.request = args
            def putheader(self, key, value): headers[key] = value
            def endheaders(self): pass
            def send(self, data): sent.append(data)
            def close(self): pass

            def getresponse(self):
                class Response:
                    status = 200
                    def read(self, size): return json.dumps({"ok": True, "result": {}}).encode()
                return Response()

        with patch.object(bot, "LOCAL_API_MODE", False), \
             patch.object(bot, "_api_connection", return_value=(Connection(), "")):
            bot.send_video(10, path)
        body = b"".join(sent)
        self.assertEqual(int(headers["Content-Length"]), len(body))
        self.assertIn(b'name="supports_streaming"\r\n\r\ntrue\r\n', body)
        self.assertIn(b'name="video"; filename="nova.mp4"', body)


if __name__ == "__main__":
    unittest.main()
