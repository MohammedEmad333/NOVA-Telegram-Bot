import unittest
import time
from unittest.mock import patch
import bot


class SecurityTests(unittest.TestCase):
    def test_only_known_https_domains(self):
        good = [
            "https://www.youtube.com/watch?v=1",
            "https://youtu.be/abc",
            "https://m.soundcloud.com/user/track",
            "https://x.com/test/status/123",
            "https://mega.nz/file/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
        ]
        bad = [
            "http://youtube.com/watch?v=1",
            "https://youtube.com.evil.test/watch",
            "https://127.0.0.1/video.mp4",
            "https://10.0.0.1/",
            "https://localhost/",
            "https://example.com/",
            "file:///etc/passwd",
            "https://user:pass@youtube.com/a",
            "https://youtube.com:444/a",
            "https://mega.nz/file/KvwhgIzD",
            "https://mega.nz/file/KvwhgIzD#short",
            "https://mega.nz.evil.test/file/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
            "http://mega.nz/file/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
        ]
        for url in good:
            self.assertTrue(bot.permitted_url(url), url)
        for url in bad:
            self.assertFalse(bot.permitted_url(url), url)

    def test_mega_ctr_counter_places_iv_words_in_high_64_bits(self):
        iv = (0x11223344, 0x55667788, 0, 0)
        expected = 0x11223344556677880000000000000000
        self.assertEqual(bot.mega_ctr_initial_value(iv), expected)

    def test_mega_ctr_counter_rejects_short_iv(self):
        with self.assertRaises(ValueError):
            bot.mega_ctr_initial_value((1,))

    def test_mega_download_url_upgrades_http_cdn_to_https(self):
        url = "http://gfs123.userstorage.mega.co.nz/file/path?token=abc"
        self.assertEqual(
            bot.normalize_mega_download_url(url),
            "https://gfs123.userstorage.mega.co.nz/file/path?token=abc",
        )

    def test_mega_download_url_accepts_https_and_rejects_untrusted_hosts(self):
        self.assertEqual(
            bot.normalize_mega_download_url("https://gfs.mega.nz/file/path"),
            "https://gfs.mega.nz/file/path",
        )
        for url in (
            "http://example.com/file",
            "https://mega.co.nz.evil.test/file",
            "https://user@mega.co.nz/file",
            "ftp://gfs.mega.co.nz/file",
            "https://mega.co.nz:444/file",
        ):
            self.assertIsNone(bot.normalize_mega_download_url(url), url)

    def test_mega_file_url_parses_complete_modern_link(self):
        url = "https://mega.nz/file/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U"
        self.assertEqual(
            bot.parse_mega_file_url(url),
            ("KvwhgIzD", "GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U"),
        )

    def test_mega_file_url_rejects_missing_or_malformed_keys(self):
        bad_urls = [
            "https://mega.nz/file/KvwhgIzD",
            "https://mega.nz/file/KvwhgIzD#short",
            "https://mega.nz/folder/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
            "https://mega.nz/file/../../#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
        ]
        for url in bad_urls:
            self.assertIsNone(bot.parse_mega_file_url(url), url)

    def test_mega_legacy_link_is_parsed(self):
        key = "GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U"
        self.assertEqual(
            bot.parse_mega_file_url("https://mega.nz/#!KvwhgIzD!" + key),
            ("KvwhgIzD", key),
        )

    def test_mega_link_is_queued_and_processed_by_mega_engine(self):
        with patch.object(bot, "ALLOWED_RAW", "10"), \
             patch.object(bot, "enqueue_job", return_value={
                 "accepted": True, "position": 1, "job_id": 1
             }) as enqueue, \
             patch.object(bot, "safe_send"):
            result = bot.handle({"update_id": 55, "message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "https://mega.nz/file/KvwhgIzD#GERsFfnLenwbNrct0ALkJ1Kf38DS4aHSGiKGGU_id1U",
            }})
        self.assertIsNone(result)
        self.assertEqual(enqueue.call_args.args[0:3], (55, 10, 10))
        self.assertIn("mega.nz/file/", enqueue.call_args.args[3])

    def test_ytdlp_error_classification_is_safe_and_actionable(self):
        cases = [
            ("Sign in to confirm you're not a bot", "youtube_verification"),
            ("No supported JavaScript runtime", "javascript_runtime_missing"),
            ("HTTP Error 429: Too Many Requests", "source_rate_limited"),
            ("HTTP Error 403: Forbidden", "source_forbidden"),
            ("This video is private", "private_video"),
            ("Requested format is not available", "no_compatible_format"),
            ("ffmpeg not found", "ffmpeg_missing"),
            ("Unsupported URL", "unsupported_url"),
            ("random upstream error", "unknown"),
        ]
        for detail, expected in cases:
            reason, message = bot.classify_ytdlp_error(detail)
            self.assertEqual(reason, expected)
            self.assertTrue(message)
            self.assertNotIn("https://", message)

    def test_extractor_media_urls_are_limited_to_google_video_cdn(self):
        self.assertTrue(bot.permitted_media_url("https://rr1---sn.googlevideo.com/videoplayback"))
        self.assertFalse(bot.permitted_media_url("https://youtube.com/watch?v=1"))
        self.assertFalse(bot.permitted_media_url("http://rr1---sn.googlevideo.com/video"))
        self.assertFalse(bot.permitted_media_url("https://googlevideo.com.evil.test/video"))
        self.assertFalse(bot.permitted_media_url("https://user@googlevideo.com/video"))

    def test_newpipe_antibot_reason_is_not_misreported_as_login(self):
        payload = '{"ok":false,"reason":"youtube_anti_bot","error_type":"SignInConfirmNotBotException"}'
        result = bot.parse_newpipe_result(payload, 1)
        self.assertEqual(result["reason"], "youtube_anti_bot")
        self.assertNotEqual(result["reason"], "login_required")
    def test_newpipe_json_diagnostic_is_parsed_even_when_java_exits_nonzero(self):
        payload = '{"ok":false,"reason":"source_challenge","message":"safe"}'
        result = bot.parse_newpipe_result(payload, 1)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "source_challenge")

    def test_newpipe_success_requires_zero_exit(self):
        payload = '{"ok":true,"video_url":"https://rr1.googlevideo.com/videoplayback"}'
        self.assertTrue(bot.parse_newpipe_result(payload, 0)["ok"])
        with self.assertRaises(ValueError):
            bot.parse_newpipe_result(payload, 1)

    def test_newpipe_invalid_output_is_rejected(self):
        for stdout in ("", "not json", "{}", '{"ok":"yes"}'):
            with self.assertRaises(ValueError):
                bot.parse_newpipe_result(stdout, 1)
    def test_x_tweet_without_video_has_specific_diagnostic(self):
        reason, message = bot.classify_ytdlp_error(
            "[twitter] 123: No video could be found in this tweet"
        )
        self.assertEqual(reason, "no_video_in_post")
        self.assertIn("فيديو مرفق", message)
        self.assertNotIn("https://", message)

    def test_soundcloud_audio_download_creates_bounded_mp3(self):
        import tempfile
        from pathlib import Path

        def fake_run(args, **kwargs):
            output = next(arg for arg in args if "nova-audio.%(ext)s" in arg)
            Path(kwargs["cwd"], "nova-audio.mp3").write_bytes(b"mp3-data")
            class Result:
                returncode = 0
                stderr = ""
            self.assertIn("--extract-audio", args)
            self.assertIn("mp3", args)
            return Result()

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot.subprocess, "run", side_effect=fake_run):
            result = bot.download_audio(
                "https://soundcloud.com/example/track", Path(directory)
            )
            self.assertEqual(result.name, "nova-audio.mp3")
            self.assertEqual(result.read_bytes(), b"mp3-data")

    def test_x_status_id_strips_tracking_parameters_and_rejects_bad_hosts(self):
        self.assertEqual(
            bot.x_status_id("https://x.com/xmov/status/2123052267821826135?a=tracking&s=20"),
            "2123052267821826135",
        )
        self.assertEqual(
            bot.x_status_id("https://twitter.com/user/status/1234567890123456789"),
            "1234567890123456789",
        )
        self.assertIsNone(bot.x_status_id("https://x.com.evil.test/user/status/123456789012"))
        self.assertIsNone(bot.x_status_id("http://x.com/user/status/123456789012"))
        self.assertIsNone(bot.x_status_id("https://x.com/i/broadcasts/123456789012"))

    def test_x_media_url_requires_video_twitter_cdn_and_suffix(self):
        self.assertTrue(bot._safe_x_media_url(
            "https://video.twimg.com/ext_tw_video/123/pu/vid/avc1/720x1280/clip.mp4", ".mp4"
        ))
        self.assertTrue(bot._safe_x_media_url(
            "https://video.twimg.com/ext_tw_video/123/pu/pl/clip.m3u8", ".m3u8"
        ))
        self.assertFalse(bot._safe_x_media_url("https://evil.test/clip.mp4", ".mp4"))
        self.assertFalse(bot._safe_x_media_url("http://video.twimg.com/clip.mp4", ".mp4"))
        self.assertFalse(bot._safe_x_media_url("https://video.twimg.com/clip.mp4.evil", ".mp4"))

    def test_fx_twitter_metadata_parser_extracts_public_mp4_variants(self):
        status_id = "2123052267821826135"
        media_url = "https://video.twimg.com/ext_tw_video/123/pu/vid/avc1/720x1280/clip.mp4"
        root = {
            "code": 200,
            "tweet": {
                "id": status_id,
                "media": {"videos": [{
                    "height": 1280,
                    "formats": [{"url": media_url, "bitrate": 832000}],
                }]},
            },
        }
        candidates = bot._x_video_candidates(root, status_id)
        self.assertEqual(len(candidates), 1)
        self.assertEqual(candidates[0][2], media_url)
        self.assertEqual(candidates[0][3], "mp4")

    def test_vx_twitter_backup_metadata_parser_checks_status_id(self):
        status_id = "2123052267821826135"
        media_url = "https://video.twimg.com/ext_tw_video/123/pu/vid/avc1/720x1280/clip.mp4"
        root = {
            "tweetID": status_id,
            "media_extended": [{
                "type": "video", "url": media_url,
                "size": {"width": 720, "height": 1280},
            }],
        }
        self.assertEqual(bot._x_video_candidates(root, status_id, True)[0][2], media_url)
        root["tweetID"] = "9999999999999999999"
        self.assertEqual(bot._x_video_candidates(root, status_id, True), [])

    def test_x_broadcast_url_is_recognized_only_on_trusted_hosts(self):
        self.assertTrue(bot.is_x_broadcast_url(
            "https://x.com/i/broadcasts/1jMJgkRXbqmJL"
        ))
        self.assertTrue(bot.is_x_broadcast_url(
            "https://twitter.com/i/broadcasts/1jMJgkRXbqmJL"
        ))
        self.assertFalse(bot.is_x_broadcast_url(
            "https://x.com/i/web/status/123"
        ))
        self.assertFalse(bot.is_x_broadcast_url(
            "https://x.com.evil.test/i/broadcasts/123"
        ))
        self.assertFalse(bot.is_x_broadcast_url(
            "http://x.com/i/broadcasts/123"
        ))

    def test_x_broadcast_download_prefers_480p_and_enforces_size_flag(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            args = bot.x_broadcast_download_args(
                "https://x.com/i/broadcasts/123", Path(directory)
            )
        self.assertIn("best[height<=480]/best[height<=720]/best", args)
        self.assertIn("--max-filesize", args)
        self.assertIn(str(bot.MAX_BYTES), args)
        self.assertIn("--merge-output-format", args)
        self.assertIn("mp4", args)

    def test_folder_bytes_counts_partial_and_final_outputs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "video.mp4.part").write_bytes(b"1234")
            (root / "video.mp4").write_bytes(b"567")
            self.assertEqual(bot._folder_bytes(root), 7)

    def test_local_api_connection_uses_private_compose_service(self):
        with patch.object(bot, "API_BASE_URL", "http://telegram-bot-api:8081"):
            connection, base_path = bot._api_connection(timeout=7)
            try:
                self.assertEqual(connection.host, "telegram-bot-api")
                self.assertEqual(connection.port, 8081)
                self.assertEqual(base_path, "")
                self.assertEqual(connection.timeout, 7)
            finally:
                connection.close()

    def test_local_file_upload_passes_shared_file_uri_to_api(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nova.mp4"
            path.write_bytes(b"test-video")
            with patch.object(bot, "api_call", return_value={"message_id": 42}) as api:
                result = bot._send_local_file(12345, path, "sendDocument", "document")
            self.assertEqual(result, {"message_id": 42})
            args, kwargs = api.call_args
            self.assertEqual(args[0], "sendDocument")
            self.assertEqual(args[1]["chat_id"], 12345)
            self.assertTrue(args[1]["document"].startswith("file://"))
            self.assertEqual(kwargs["timeout"], bot.UPLOAD_TIMEOUT)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o750)

    def test_cloud_api_connection_keeps_standard_endpoint_by_default(self):
        with patch.object(bot, "API_BASE_URL", "https://api.telegram.org"):
            connection, base_path = bot._api_connection(timeout=9)
            try:
                self.assertEqual(connection.host, "api.telegram.org")
                self.assertEqual(base_path, "")
            finally:
                connection.close()

    def test_local_api_connection_uses_private_compose_service(self):
        with patch.object(bot, "API_BASE_URL", "http://telegram-bot-api:8081"):
            connection, base_path = bot._api_connection(timeout=7)
            try:
                self.assertEqual(connection.host, "telegram-bot-api")
                self.assertEqual(connection.port, 8081)
                self.assertEqual(base_path, "")
                self.assertEqual(connection.timeout, 7)
            finally:
                connection.close()

    def test_local_file_upload_passes_shared_file_uri_to_api(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nova.mp4"
            path.write_bytes(b"test-video")
            with patch.object(bot, "api_call", return_value={"message_id": 42}) as api:
                result = bot._send_local_file(12345, path, "sendDocument", "document")
            self.assertEqual(result, {"message_id": 42})
            args, kwargs = api.call_args
            self.assertEqual(args[0], "sendDocument")
            self.assertEqual(args[1]["chat_id"], 12345)
            self.assertTrue(args[1]["document"].startswith("file://"))
            self.assertEqual(kwargs["timeout"], bot.UPLOAD_TIMEOUT)
            self.assertEqual(path.stat().st_mode & 0o777, 0o640)
            self.assertEqual(path.parent.stat().st_mode & 0o777, 0o750)

    def test_cloud_api_connection_keeps_standard_endpoint_by_default(self):
        with patch.object(bot, "API_BASE_URL", "https://api.telegram.org"):
            connection, base_path = bot._api_connection(timeout=9)
            try:
                self.assertEqual(connection.host, "api.telegram.org")
                self.assertEqual(base_path, "")
            finally:
                connection.close()

    def test_generic_video_download_uses_bounded_hls_fragment_concurrency(self):
        import tempfile
        from pathlib import Path

        def fake_run(args, **kwargs):
            self.assertIn("--concurrent-fragments", args)
            self.assertEqual(args[args.index("--concurrent-fragments") + 1], "4")
            Path(kwargs["cwd"], "nova.mp4").write_bytes(b"video")
            class Result:
                returncode = 0
                stderr = ""
            return Result()

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot.subprocess, "run", side_effect=fake_run):
            result = bot.download("https://x.com/example/video", Path(directory))
        self.assertEqual(result.name, "nova.mp4")

    def test_x_broadcast_uses_four_concurrent_fragments(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            args = bot.x_broadcast_download_args(
                "https://x.com/i/broadcasts/1234567890", Path(directory)
            )
        self.assertIn("--concurrent-fragments", args)
        self.assertEqual(args[args.index("--concurrent-fragments") + 1], "4")

    def test_soundcloud_audio_uses_four_concurrent_fragments(self):
        import tempfile
        from pathlib import Path

        def fake_run(args, **kwargs):
            self.assertIn("--concurrent-fragments", args)
            self.assertEqual(args[args.index("--concurrent-fragments") + 1], "4")
            Path(kwargs["cwd"], "nova-audio.mp3").write_bytes(b"audio")
            class Result:
                returncode = 0
                stderr = ""
            return Result()

        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot.subprocess, "run", side_effect=fake_run):
            result = bot.download_audio(
                "https://soundcloud.com/example/track", Path(directory)
            )
        self.assertEqual(result.name, "nova-audio.mp3")

    def test_download_throughput_log_reports_bytes_duration_and_mbps(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "media.mp4"
            path.write_bytes(b"x" * 125000)
            with patch.object(bot, "LOG") as logger:
                bot.log_download_complete("x_broadcast", path, bot.time.monotonic() - 2)
            message = logger.info.call_args.args[0]
            self.assertIn("source=%s", message)
            self.assertEqual(logger.info.call_args.args[1], "x_broadcast")
            self.assertEqual(logger.info.call_args.args[2], 125000)
            self.assertGreater(logger.info.call_args.args[3], 0)
            self.assertGreater(logger.info.call_args.args[4], 0)

    def test_queue_persists_fifo_jobs_and_rejects_duplicates(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"), \
             patch.object(bot, "MAX_QUEUE_SIZE", 3), \
             patch.object(bot, "MAX_QUEUE_PER_USER", 2):
            bot.init_queue_db()
            first = bot.enqueue_job(100, 10, 10, "https://x.com/a/status/1234567890")
            second = bot.enqueue_job(101, 20, 20, "https://x.com/b/status/1234567891")
            duplicate = bot.enqueue_job(100, 10, 10, "https://x.com/a/status/1234567890")
            self.assertEqual(first["position"], 1)
            self.assertEqual(second["position"], 2)
            self.assertTrue(duplicate["duplicate"])
            self.assertEqual(bot.claim_next_job()["update_id"], 100)
            snapshot = bot.user_queue_snapshot(20)
            self.assertEqual(snapshot[0]["position"], 2)
            bot.finish_job(first["job_id"], True)
            self.assertEqual(bot.claim_next_job()["update_id"], 101)

    def test_cancel_command_cancels_only_own_pending_job(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"), \
             patch.object(bot, "ALLOWED_RAW", "10,20"), \
             patch.object(bot, "safe_send") as notify:
            bot.init_queue_db()
            first = bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")
            other = bot.enqueue_job(2, 20, 20, "https://x.com/b/status/1234567891")
            bot.handle({"update_id": 3, "message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "/cancel " + str(other["job_id"]),
            }})
            self.assertIn("لم أجد طلبًا", notify.call_args.args[1])
            result = bot.cancel_pending_job(10, first["job_id"])
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["job_id"], first["job_id"])
            connection = bot.queue_connection()
            try:
                status = connection.execute(
                    "SELECT status FROM queue_jobs WHERE id=?", (first["job_id"],)
                ).fetchone()["status"]
                cancelled_by = connection.execute(
                    "SELECT user_id FROM queue_cancellations WHERE job_id=?",
                    (first["job_id"],),
                ).fetchone()["user_id"]
            finally:
                connection.close()
            self.assertEqual(status, "failed")
            self.assertEqual(cancelled_by, 10)
            self.assertEqual(bot.claim_next_job()["id"], other["job_id"])

    def test_cancel_command_defaults_to_oldest_pending_and_rejects_processing(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"):
            bot.init_queue_db()
            first = bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")
            second = bot.enqueue_job(2, 10, 10, "https://x.com/a/status/1234567891")
            active = bot.claim_next_job()
            self.assertEqual(active["id"], first["job_id"])
            result = bot.cancel_pending_job(10)
            self.assertTrue(result["cancelled"])
            self.assertEqual(result["job_id"], second["job_id"])
            result = bot.cancel_pending_job(10, first["job_id"])
            self.assertFalse(result["cancelled"])
            self.assertEqual(result["reason"], "processing")

    def test_cancel_rejects_completed_or_missing_jobs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"):
            bot.init_queue_db()
            job = bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")
            bot.claim_next_job()
            bot.finish_job(job["job_id"], True)
            self.assertEqual(
                bot.cancel_pending_job(10, job["job_id"])["reason"], "not_pending"
            )
            self.assertEqual(
                bot.cancel_pending_job(10, 999)["reason"], "not_found"
            )

    def test_cancel_command_shows_safe_usage_for_bad_arguments(self):
        with patch.object(bot, "ALLOWED_RAW", "10"), \
             patch.object(bot, "safe_send") as notify:
            bot.handle({"message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "/cancel abc",
            }})
        self.assertIn("طريقة الاستخدام", notify.call_args.args[1])

    def test_admin_stats_reports_queue_counts_and_disk_usage(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"), \
             patch.object(bot, "WORKDIR", Path(directory)), \
             patch.object(bot, "ALLOWED_RAW", "10,20"), \
             patch.object(bot, "ADMIN_RAW", "10"), \
             patch.object(bot, "safe_send") as notify:
            bot.init_queue_db()
            done = bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")
            bot.claim_next_job()
            bot.finish_job(done["job_id"], True)
            pending = bot.enqueue_job(2, 20, 20, "https://x.com/b/status/1234567891")
            bot.cancel_pending_job(20, pending["job_id"])
            failed = bot.enqueue_job(3, 20, 20, "https://x.com/b/status/1234567892")
            bot.claim_next_job()
            bot.finish_job(failed["job_id"], False)

            bot.handle({"message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "/stats",
            }})
            output = notify.call_args.args[1]
            self.assertIn("مكتملة: 1", output)
            self.assertIn("فاشلة: 1", output)
            self.assertIn("ملغاة: 1", output)
            self.assertIn("المساحة المتاحة", output)

    def test_admin_defaults_to_first_allowed_user_when_admin_env_is_empty(self):
        with patch.object(bot, "ALLOWED_RAW", "10,20"), patch.object(bot, "ADMIN_RAW", ""):
            self.assertEqual(bot.admin_ids(), {10})

    def test_non_admin_cannot_access_stats(self):
        with patch.object(bot, "ALLOWED_RAW", "10,20"), \
             patch.object(bot, "ADMIN_RAW", "10"), \
             patch.object(bot, "safe_send") as notify, \
             patch.object(bot, "queue_stats") as stats:
            bot.handle({"message": {
                "from": {"id": 20}, "chat": {"id": 20, "type": "private"},
                "text": "/stats",
            }})
        self.assertIn("مخصص لمشرفي", notify.call_args.args[1])
        stats.assert_not_called()

    def test_queue_enforces_global_and_per_user_limits(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"), \
             patch.object(bot, "MAX_QUEUE_SIZE", 2), \
             patch.object(bot, "MAX_QUEUE_PER_USER", 1):
            bot.init_queue_db()
            self.assertTrue(bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")["accepted"])
            self.assertEqual(bot.enqueue_job(2, 10, 10, "https://x.com/a/status/1234567891")["reason"], "user_limit")
            self.assertTrue(bot.enqueue_job(3, 20, 20, "https://x.com/b/status/1234567892")["accepted"])
            self.assertEqual(bot.enqueue_job(4, 30, 30, "https://x.com/c/status/1234567893")["reason"], "queue_full")

    def test_queue_recovers_processing_jobs_after_restart(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"):
            bot.init_queue_db()
            job = bot.enqueue_job(55, 10, 10, "https://x.com/a/status/1234567890")
            bot.claim_next_job()
            bot.init_queue_db()
            connection = bot.queue_connection()
            try:
                row = connection.execute(
                    "SELECT status, started_at FROM queue_jobs WHERE id=?",
                    (job["job_id"],),
                ).fetchone()
            finally:
                connection.close()
            self.assertEqual(row["status"], "pending")
            self.assertIsNone(row["started_at"])

    def test_queue_database_is_created_with_private_permissions(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"):
            bot.init_queue_db()
            self.assertEqual(bot.QUEUE_DB_PATH.stat().st_mode & 0o777, 0o600)

    def test_queue_status_command_only_reads_authorized_user_jobs(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory, \
             patch.object(bot, "QUEUE_DB_PATH", Path(directory) / "queue.sqlite3"), \
             patch.object(bot, "ALLOWED_RAW", "10"), \
             patch.object(bot, "safe_send") as notify:
            bot.init_queue_db()
            bot.enqueue_job(1, 10, 10, "https://x.com/a/status/1234567890")
            bot.enqueue_job(2, 20, 20, "https://x.com/b/status/1234567891")
            bot.handle({"update_id": 3, "message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "/queue",
            }})
            notify.assert_called_once()
            self.assertIn("طلباتك النشطة", notify.call_args.args[1])
            self.assertNotIn("1234567891", notify.call_args.args[1])

    def test_queue_db_failure_does_not_acknowledge_update(self):
        with patch.object(bot, "ALLOWED_RAW", "10"), \
             patch.object(bot, "safe_send"), \
             patch.object(bot, "save_quality_request", side_effect=__import__("sqlite3").OperationalError("busy")):
            result = bot.handle({"update_id": 9, "message": {
                "from": {"id": 10}, "chat": {"id": 10, "type": "private"},
                "text": "https://x.com/a/status/1234567890",
            }})
        self.assertIs(result, False)

    def test_parse_message(self):
        self.assertEqual(bot.extract_url("Hi https://youtu.be/123."), "https://youtu.be/123")
        self.assertIsNone(bot.extract_url("nothing"))

    def test_user_allowlist(self):
        with patch.object(bot, "ALLOWED_RAW", "123, 456, invalid"):
            self.assertEqual(bot.allowed_ids(), {123, 456})

    def test_group_chat_is_ignored_even_for_authorized_user(self):
        with patch.object(bot, "ALLOWED_RAW", "123"), \
             patch.object(bot, "safe_send") as notify, \
             patch.object(bot, "download") as download:
            bot.handle({"message": {"from": {"id": 123},
                                    "chat": {"id": -100987, "type": "supergroup"},
                                    "text": "https://youtu.be/test"}})
            download.assert_not_called()
            notify.assert_not_called()

    def test_retry_after_is_parsed_from_json_or_header(self):
        self.assertEqual(bot.retry_after_seconds(body='{"parameters":{"retry_after":150}}'), 150)
        self.assertEqual(bot.retry_after_seconds(headers={"Retry-After": "80"}), 80)
        self.assertEqual(bot.retry_after_seconds(headers={"Retry-After": "80"},
                         body='{"parameters":{"retry_after":150}}'), 150)
        self.assertIsNone(bot.retry_after_seconds(body='not json'))
        self.assertIsNone(bot.retry_after_seconds(body='{"parameters":{"retry_after":-1}}'))

    def test_rate_limit_backoff_respects_wait(self):
        self.assertEqual(bot.polling_delay(429, 1, 200), 202)
        self.assertEqual(bot.polling_delay(429, 1), 30)
        self.assertEqual(bot.polling_delay(429, 2), 60)
        self.assertEqual(bot.polling_delay(429, 30), 900)
        self.assertEqual(bot.polling_delay(409, 1), 300)
        self.assertEqual(bot.polling_delay(401, 1), 900)

    def test_api_call_sanitizes_http_error(self):
        from io import BytesIO
        from urllib.error import HTTPError
        exc = HTTPError("https://api.telegram.org/botsecret/getUpdates", 429,
                        "Too Many Requests", {"Retry-After": "120"},
                        BytesIO(b'{"ok":false,"parameters":{"retry_after":130}}'))
        with patch.object(bot, "TOKEN", "testsecret"), \
             patch.object(bot, "urlopen", side_effect=exc):
            with self.assertRaises(bot.TelegramApiError) as error:
                bot.api_call("getUpdates")
        self.assertEqual(error.exception.status, 429)
        self.assertEqual(error.exception.retry_after, 130)
        self.assertNotIn("testsecret", str(error.exception))

    def test_unauthorized_user_cannot_download(self):
        with patch.object(bot, "ALLOWED_RAW", "123"), \
             patch.object(bot, "safe_send") as notify, \
             patch.object(bot, "download") as download:
            bot.handle({"message": {"from": {"id": 999},
                                    "chat": {"id": 999, "type": "private"},
                                    "text": "https://youtu.be/test"}})
            download.assert_not_called()
            notify.assert_called_once()


class UploadProgressTests(unittest.TestCase):
    def test_progress_reporter_formats_measured_upload_percentage_speed_and_eta(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(bot, "message", return_value={"message_id": 99}):
                reporter = bot.ProgressReporter(10, Path(directory))
            reporter.set_stage("upload")
            reporter.set_upload_progress(5 * 1024 * 1024, 10 * 1024 * 1024,
                                         time.monotonic() - 2, force=True)
            output = reporter._text()
        self.assertIn("50.0%", output)
        self.assertIn("تم رفع: 5.0 / 10.0 MB", output)
        self.assertIn("سرعة الرفع:", output)
        self.assertIn("الوقت المتبقي التقريبي:", output)

    def test_local_mode_video_uses_shared_file_uri_upload(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.mp4"
            path.write_bytes(b"video-data")
            with patch.object(bot, "LOCAL_API_MODE", True), \
                 patch.object(bot, "_send_local_file", return_value={"message_id": 7}) as local_send, \
                 patch.object(bot, "_send_multipart_upload") as multipart:
                result = bot.send_video(10, path)
        self.assertEqual(result, {"message_id": 7})
        local_send.assert_called_once_with(10, path, "sendDocument", "document")
        multipart.assert_not_called()

    def test_local_mode_audio_uses_shared_file_uri_upload(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.mp3"
            path.write_bytes(b"audio-data")
            with patch.object(bot, "LOCAL_API_MODE", True), \
                 patch.object(bot, "_send_local_file", return_value={"message_id": 8}) as local_send, \
                 patch.object(bot, "_send_multipart_upload") as multipart:
                result = bot.send_audio(10, path)
        self.assertEqual(result, {"message_id": 8})
        local_send.assert_called_once_with(10, path, "sendAudio", "audio")
        multipart.assert_not_called()

    def test_multipart_upload_reports_bytes_as_they_are_sent(self):
        import tempfile
        from pathlib import Path

        class Response:
            status = 200
            def read(self, size):
                return b'{"ok":true,"result":{"message_id":123}}'

        class Connection:
            def __init__(self):
                self.sent = []
                self.headers = {}
            def putrequest(self, *args):
                self.request = args
            def putheader(self, key, value):
                self.headers[key] = value
            def endheaders(self):
                pass
            def send(self, data):
                self.sent.append(data)
            def getresponse(self):
                return Response()
            def close(self):
                pass

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.mp4"
            path.write_bytes(b"x" * (300 * 1024))
            connection = Connection()
            progress = []
            with patch.object(bot, "_api_connection", return_value=(connection, "")), \
                 patch.object(bot, "TOKEN", "123:test"), \
                 patch.object(bot, "set_upload_progress",
                              side_effect=lambda sent, total, started, force=False:
                              progress.append((sent, total, force))):
                result = bot._send_multipart_upload(
                    10, path, "sendDocument", "document",
                    "sample.mp4", "application/octet-stream",
                )
        self.assertEqual(result, {"message_id": 123})
        self.assertTrue(any(sent == 300 * 1024 and total == 300 * 1024 and force
                            for sent, total, force in progress))
        self.assertGreaterEqual(len(progress), 2)


class LocalUploadStatusTests(unittest.TestCase):
    def test_local_upload_status_reports_server_processing_and_timeout(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(bot, "message", return_value={"message_id": 99}), \
                 patch.object(bot, "LOCAL_API_MODE", True), \
                 patch.object(bot, "UPLOAD_TIMEOUT", 1800):
                reporter = bot.ProgressReporter(10, Path(directory))
                reporter.set_stage("upload")
                output = reporter._text()
                self.assertIn("خادم Telegram المحلي يعالج الملف من القرص", output)
                self.assertIn("لا يكشف عدد البايتات المقروءة", output)
                self.assertIn("الوقت منذ بدء الإرسال:", output)
                self.assertIn("المهلة المتبقية:", output)


if __name__ == "__main__":
    unittest.main()
