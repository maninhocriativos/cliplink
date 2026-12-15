import unittest
import os
import time
import json
import base64
import urllib.request
from unittest.mock import patch

from desktop_app import (
    ClipLinkApp,
    _base_options,
    _chrome_cookie_databases,
    _chrome_session_problem,
    _chrome_uses_app_bound_encryption,
    _cookie_encryption_tags,
    _resolve_chrome_session,
    _file_is_readable,
    _check_content_scope,
    _append_lab_evidence,
    _best_thumbnail_url,
    _custom_media_info,
    _download_tuning,
    _download_update_installer,
    _extract_public_info,
    _generic_media_info,
    _embedded_player_urls,
    _json_ld_media_urls,
    _public_image_candidates,
    _player_config_media_urls,
    _public_html_info,
    _PublicRedirectHandler,
    _duration_label,
    _confine_output_path,
    _format_selector,
    _select_direct_media_url,
    _load_history,
    _safe_metadata,
    _looks_like_image,
    _saved_preset,
    _VALID_FORMATS,
    QUALITY_PRESETS,
    _split_links,
    _parse_item_selection,
    _preview_urls,
    _save_history,
    _write_lab_report,
    _read_update_manifest,
    _github_release_to_manifest,
    _is_github_release_api,
    _version_tuple,
)
from pathlib import Path
from tempfile import TemporaryDirectory


class DesktopLogicTests(unittest.TestCase):
    def test_paste_clipboard_updates_url_only_when_url_entry_has_focus(self):
        class FakeVar:
            def __init__(self):
                self.value = ""

            def set(self, value):
                self.value = value

        class FakeEntry:
            def focus_set(self):
                pass

            def icursor(self, _position):
                pass

        class FakeRoot:
            def __init__(self, focused):
                self.focused = focused

            def focus_get(self):
                return self.focused

            def clipboard_get(self):
                return "  https://example.com/video  "

        app = object.__new__(ClipLinkApp)
        app.url_entry = FakeEntry()
        app.url = FakeVar()
        app.root = FakeRoot(app.url_entry)
        self.assertEqual(app._paste_clipboard(), "break")
        self.assertEqual(app.url.value, "https://example.com/video")

        app.root.focused = object()
        self.assertIsNone(app._paste_clipboard())
        self.assertEqual(app.url.value, "https://example.com/video")

    def test_paste_button_pastes_and_analyses_a_valid_link(self):
        class FakeVar:
            def __init__(self): self.value = ""
            def set(self, value): self.value = value
            def get(self): return self.value

        class FakeEntry:
            def focus_set(self): pass
            def icursor(self, _p): pass

        class FakeRoot:
            def clipboard_get(self): return "  https://example.com/video  "

        app = object.__new__(ClipLinkApp)
        app.url_entry = FakeEntry()
        app.url = FakeVar()
        app.root = FakeRoot()
        app.working = False
        app._inspected = False
        app._inspect = lambda: setattr(app, "_inspected", True)
        app._paste_and_inspect()
        self.assertEqual(app.url.value, "https://example.com/video")
        self.assertTrue(app._inspected)

    def test_paste_button_pastes_but_does_not_analyse_non_url_text(self):
        class FakeVar:
            def __init__(self): self.value = ""
            def set(self, value): self.value = value
            def get(self): return self.value

        class FakeEntry:
            def focus_set(self): pass
            def icursor(self, _p): pass

        class FakeRoot:
            def clipboard_get(self): return "apenas um texto qualquer"

        app = object.__new__(ClipLinkApp)
        app.url_entry = FakeEntry()
        app.url = FakeVar()
        app.root = FakeRoot()
        app.working = False
        app._inspected = False
        app._inspect = lambda: setattr(app, "_inspected", True)
        app._paste_and_inspect()
        self.assertEqual(app.url.value, "apenas um texto qualquer")
        self.assertFalse(app._inspected)

    def test_saved_preset_ignores_stale_or_missing_values(self):
        with patch("desktop_app._load_settings", return_value={"format": "MP3", "quality": "720p"}):
            self.assertEqual(_saved_preset("format", _VALID_FORMATS, "MP4"), "MP3")
            self.assertEqual(_saved_preset("quality", QUALITY_PRESETS, "Melhor disponível"), "720p")
        with patch("desktop_app._load_settings", return_value={"format": "AVI"}):
            self.assertEqual(_saved_preset("format", _VALID_FORMATS, "MP4"), "MP4")
        with patch("desktop_app._load_settings", return_value={}):
            self.assertEqual(_saved_preset("quality", QUALITY_PRESETS, "Melhor disponível"), "Melhor disponível")

    def test_split_links_extracts_and_dedupes_links(self):
        self.assertEqual(
            _split_links("https://a.com/1  https://b.com/2"),
            ["https://a.com/1", "https://b.com/2"],
        )
        self.assertEqual(
            _split_links("https://a.com/1\nhttps://b.com/2\nhttps://a.com/1"),
            ["https://a.com/1", "https://b.com/2"],
        )
        self.assertEqual(_split_links("texto com https://x.com/v, no meio"), ["https://x.com/v"])
        self.assertEqual(_split_links("nenhum link aqui"), [])
        self.assertEqual(_split_links("ftp://a.com/x javascript:alert(1)"), [])

    def test_batch_worker_downloads_each_link_and_collects_failures(self):
        from pathlib import Path as _P

        app = object.__new__(ClipLinkApp)
        app.cancel_requested = False
        app._last_source_url = ""
        calls = []
        finished = {}

        def fake_single(url, folder, quality, fmt, options, started_at):
            calls.append(url)
            if "ruim" in url:
                raise ValueError("falhou de propósito")
            return [_P(f"/saida/{len(calls)}.mp4")]

        app._download_single = fake_single
        app._build_download_options = lambda *a, **k: {}
        app._cleanup_partial_files = lambda folder, started: None
        app._friendly_error = lambda exc: str(exc)
        app.root = type("R", (), {"after": staticmethod(lambda delay, fn: fn())})()
        app.status = type("S", (), {"set": staticmethod(lambda v: None)})()
        app.download_detail = type("S", (), {"set": staticmethod(lambda v: None)})()
        app.progress = type("P", (), {"configure": staticmethod(lambda **k: None)})()
        app.progress_percent = type("P", (), {"configure": staticmethod(lambda **k: None)})()
        app._remember_download = lambda path: None

        def fake_finished(outputs, failures):
            finished["outputs"] = outputs
            finished["failures"] = failures

        app._batch_finished = fake_finished
        with patch("desktop_app.validate_url", side_effect=lambda u: u):
            app._download_batch_worker(
                ["https://ok.com/1", "https://ruim.com/2", "https://ok.com/3"],
                _P("/pasta"), "Melhor disponível", "MP4", False, "",
            )
        self.assertEqual(len(calls), 3)
        self.assertEqual(len(finished["outputs"]), 2)
        self.assertEqual(len(finished["failures"]), 1)
        self.assertIn("ruim.com/2", finished["failures"][0])

    def test_batch_worker_stops_when_cancelled(self):
        from pathlib import Path as _P

        app = object.__new__(ClipLinkApp)
        app.cancel_requested = False
        app._last_source_url = ""
        calls = []
        finished = {}

        def fake_single(url, folder, quality, fmt, options, started_at):
            calls.append(url)
            app.cancel_requested = True  # user cancels after the first item
            return [_P("/saida/1.mp4")]

        app._download_single = fake_single
        app._build_download_options = lambda *a, **k: {}
        app._cleanup_partial_files = lambda folder, started: None
        app._friendly_error = lambda exc: str(exc)
        app.root = type("R", (), {"after": staticmethod(lambda delay, fn: fn())})()
        app.status = type("S", (), {"set": staticmethod(lambda v: None)})()
        app.download_detail = type("S", (), {"set": staticmethod(lambda v: None)})()
        app.progress = type("P", (), {"configure": staticmethod(lambda **k: None)})()
        app.progress_percent = type("P", (), {"configure": staticmethod(lambda **k: None)})()
        app._remember_download = lambda path: None
        app._batch_finished = lambda outputs, failures: finished.update(outputs=outputs, failures=failures)
        with patch("desktop_app.validate_url", side_effect=lambda u: u):
            app._download_batch_worker(
                ["https://a.com/1", "https://a.com/2", "https://a.com/3"],
                _P("/pasta"), "Melhor disponível", "MP4", False, "",
            )
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(finished["outputs"]), 1)

    def test_parse_item_selection_handles_lists_ranges_and_bounds(self):
        self.assertIsNone(_parse_item_selection("todos", 5))
        self.assertIsNone(_parse_item_selection("", 5))
        self.assertIsNone(_parse_item_selection("abc", 5))
        self.assertEqual(_parse_item_selection("1,3,5", 5), {1, 3, 5})
        self.assertEqual(_parse_item_selection("1-3", 5), {1, 2, 3})
        self.assertEqual(_parse_item_selection("2, 4-5, 9", 5), {2, 4, 5})
        self.assertEqual(_parse_item_selection("3-1", 5), {1, 2, 3})

    def test_carousel_download_keeps_only_the_selected_images(self):
        import desktop_app as da

        entries = [
            {"id": f"e{i}", "title": f"Foto {i}", "thumbnail": f"https://cdn/{i}.jpg"}
            for i in range(1, 6)
        ]
        info = {"_type": "playlist", "entries": entries, "title": "Carrossel"}
        metadata = {"media_kind": "video", "is_collection": True, "title": "Carrossel"}
        taken = []

        def fake_image(image_url, source_url, folder, name):
            taken.append(name)
            return Path(folder) / f"{name}.jpg"

        app = object.__new__(ClipLinkApp)
        with patch.object(da, "_extract_public_info", return_value=info), \
                patch.object(da, "_check_content_scope", lambda *a, **k: None), \
                patch.object(da, "_safe_metadata", return_value=metadata), \
                patch.object(da, "_media_entries", return_value=entries), \
                patch.object(da, "_looks_like_image", lambda *a, **k: True), \
                patch.object(da, "_best_thumbnail_url", lambda e: e["thumbnail"]), \
                patch.object(da, "_download_image_url", side_effect=fake_image):
            outputs = app._download_single(
                "https://www.instagram.com/p/x/", Path("/pasta"),
                "Melhor disponível", "Imagem", {}, 0.0, {2, 4},
            )
        self.assertEqual(len(outputs), 2)
        self.assertTrue(all(name.startswith(("02", "04")) for name in taken), taken)

    def test_carousel_download_without_selection_keeps_every_image(self):
        import desktop_app as da

        entries = [
            {"id": f"e{i}", "title": f"Foto {i}", "thumbnail": f"https://cdn/{i}.jpg"}
            for i in range(1, 4)
        ]
        info = {"_type": "playlist", "entries": entries, "title": "Carrossel"}
        metadata = {"media_kind": "video", "is_collection": True, "title": "Carrossel"}

        app = object.__new__(ClipLinkApp)
        with patch.object(da, "_extract_public_info", return_value=info), \
                patch.object(da, "_check_content_scope", lambda *a, **k: None), \
                patch.object(da, "_safe_metadata", return_value=metadata), \
                patch.object(da, "_media_entries", return_value=entries), \
                patch.object(da, "_looks_like_image", lambda *a, **k: True), \
                patch.object(da, "_best_thumbnail_url", lambda e: e["thumbnail"]), \
                patch.object(da, "_download_image_url", side_effect=lambda u, s, f, n: Path(f) / f"{n}.jpg"):
            outputs = app._download_single(
                "https://www.instagram.com/p/x/", Path("/pasta"),
                "Melhor disponível", "Imagem", {}, 0.0, None,
            )
        self.assertEqual(len(outputs), 3)

    def test_format_selector_respects_selected_height(self):
        self.assertEqual(_format_selector("720p"), "bv*[height<=720]+ba/b[height<=720]/bv*+ba/b")
        self.assertEqual(_format_selector("Melhor disponível"), "bv*+ba/b")

    def test_metadata_is_reduced_to_display_fields(self):
        result = _safe_metadata({
            "title": "Vídeo de teste",
            "extractor_key": "TestSiteIE",
            "duration": 83.7,
            "formats": [{"height": 720}, {"height": "1080"}, {"height": None}],
            "description": "Este campo não deve ser exibido",
        })
        self.assertEqual(result["title"], "Vídeo de teste")
        self.assertEqual(result["platform"], "Testsite")
        self.assertEqual(result["duration"], 83)
        self.assertEqual(result["max_height"], 1080)
        self.assertEqual(result["available_heights"], [1080, 720])
        self.assertNotIn("description", result)

    def test_negative_duration_is_treated_as_unavailable(self):
        result = _safe_metadata({"duration": -1})
        self.assertIsNone(result["duration"])

    def test_instagram_single_resolution_falls_back_to_available_format(self):
        selector = _format_selector("1080p")
        self.assertTrue(selector.endswith("/bv*+ba/b"))

    def test_image_selector_uses_original_media(self):
        self.assertEqual(_format_selector("Melhor disponÃ­vel", "Imagem"), "best")

    def test_image_metadata_is_identified_without_duration(self):
        result = _safe_metadata({
            "title": "Imagem de teste",
            "extractor_key": "Generic",
            "ext": "jpg",
            "mime_type": "image/jpeg",
        })
        self.assertEqual(result["media_kind"], "image")
        self.assertEqual(result["extension"], "jpg")
        self.assertIsNone(result["duration"])

    def test_generic_public_player_fallback_extracts_sources_and_title(self):
        page = """
            <html><head>
              <title>Player público</title>
              <meta property="og:title" content="Vídeo autorizado">
              <meta property="og:image" content="https://example.com/poster.jpg">
            </head><body>
              <video poster="https://example.com/poster.jpg">
                <source src="https://example.com/video-720p.mp4" type="video/mp4">
                <source src="https://example.com/video-1080p.mp4" type="video/mp4">
              </video>
            </body></html>
        """
        with patch("desktop_app._http_text", return_value=page):
            info = _generic_media_info("https://example.com/watch/123")
        self.assertTrue(info["_cliplink_generic_adapter"])
        self.assertEqual(info["title"], "Vídeo autorizado")
        self.assertEqual(info["_cliplink_direct_url"], "https://example.com/video-1080p.mp4")
        self.assertEqual([item["height"] for item in info["formats"]], [720, 1080])
        self.assertEqual(_select_direct_media_url(info, "720p"), "https://example.com/video-720p.mp4")

    def test_generic_public_image_fallback_extracts_open_graph_image(self):
        page = """
            <meta property="og:type" content="article">
            <meta property="og:title" content="Foto pública">
            <meta property="og:image" content="https://example.com/photo.jpg">
        """
        with patch("desktop_app._http_text", return_value=page):
            info = _generic_media_info("https://example.com/photo/123")
        self.assertEqual(info["ext"], "jpg")
        self.assertEqual(info["thumbnail"], "https://example.com/photo.jpg")
        self.assertEqual(_safe_metadata(info, "https://example.com/photo/123")["media_kind"], "image")

    def test_generic_fallback_does_not_turn_empty_pages_into_downloads(self):
        from yt_dlp.utils import DownloadError
        with patch("desktop_app._http_text", return_value="<html><title>Sem mídia</title></html>"), self.assertRaises(DownloadError):
            _generic_media_info("https://example.com/empty")

    def test_generic_fallback_is_used_after_extractor_miss(self):
        class UnsupportedYDL:
            def extract_info(self, *_args, **_kwargs):
                raise Exception("Unsupported URL: https://example.com/watch/123")

        page = '<meta property="og:video" content="https://example.com/video.mp4">'
        with patch("desktop_app._http_text", return_value=page):
            info = _extract_public_info(UnsupportedYDL(), "https://example.com/watch/123")
        self.assertTrue(info["_cliplink_generic_adapter"])
        self.assertEqual(info["_cliplink_direct_url"], "https://example.com/video.mp4")

    def test_instagram_post_allows_carousel_but_generic_urls_remain_single_item(self):
        self.assertFalse(_base_options("https://www.instagram.com/p/ABC123/")["noplaylist"])
        self.assertTrue(_base_options("https://www.instagram.com/explore/")["noplaylist"])
        self.assertTrue(_base_options()["ignore_no_formats_error"])

    def test_instagram_image_carousel_metadata_counts_all_items(self):
        result = _safe_metadata({
            "_type": "playlist",
            "extractor_key": "Instagram",
            "title": "Post by example",
            "entries": [
                {"id": "one", "thumbnails": [{"url": "https://scontent.example.fbcdn.net/one.jpg", "width": 640, "height": 640}]},
                {"id": "two", "thumbnails": [{"url": "https://scontent.example.fbcdn.net/two.jpg", "width": 1080, "height": 1080}]},
            ],
        }, "https://www.instagram.com/p/ABC123/")
        self.assertEqual(result["media_kind"], "image")
        self.assertTrue(result["is_collection"])
        self.assertEqual(result["item_count"], 2)
        self.assertEqual(result["image_count"], 2)

    def test_best_thumbnail_prefers_largest_public_image(self):
        self.assertEqual(
            _best_thumbnail_url({
                "thumbnails": [
                    {"url": "https://example.test/small.jpg", "width": 150, "height": 150},
                    {"url": "https://example.test/full.jpg", "width": 1080, "height": 1080},
                ],
            }),
            "https://example.test/full.jpg",
        )

    def test_best_thumbnail_prefers_direct_original_over_resized_variants(self):
        self.assertEqual(
            _best_thumbnail_url({
                "thumbnail": "https://cdn.example.test/original.jpg",
                "thumbnails": [
                    {"url": "https://cdn.example.test/image_s150x150.jpg", "width": 150, "height": 150},
                    {"url": "https://cdn.example.test/image_s667x667.jpg", "width": 667, "height": 667},
                ],
            }),
            "https://cdn.example.test/original.jpg",
        )

    def test_preview_urls_are_available_before_download(self):
        urls = _preview_urls({
            "_type": "playlist",
            "entries": [
                {"thumbnails": [{"url": "https://example.test/one.jpg", "width": 640, "height": 640}]},
                {"thumbnails": [{"url": "https://example.test/two.jpg", "width": 640, "height": 640}]},
            ],
        })
        self.assertEqual(urls, ["https://example.test/one.jpg", "https://example.test/two.jpg"])

    def test_story_url_is_identified_from_public_url(self):
        result = _safe_metadata({
            "title": "Story de teste",
            "extractor_key": "Instagram",
            "ext": "mp4",
        }, "https://www.instagram.com/stories/example/123/")
        self.assertEqual(result["media_kind"], "story")

    def test_public_live_content_is_not_blocked_by_cliplink(self):
        _check_content_scope({"is_live": True, "availability": "public"}, "https://example.com/live")

    def test_private_availability_is_left_to_the_site_and_user_authorization(self):
        _check_content_scope({"availability": "private"}, "https://example.com/private")

    def test_download_has_no_artificial_size_cap_and_retries_transient_errors(self):
        options = _base_options()
        self.assertNotIn("max_filesize", options)
        self.assertEqual(options["retries"], 3)
        self.assertEqual(options["fragment_retries"], 3)

    def test_download_tuning_uses_more_parallelism_on_large_memory_machines(self):
        _download_tuning.cache_clear()
        with patch("desktop_app._system_memory_bytes", return_value=16 * 1024 ** 3):
            tuning = _download_tuning()
        _download_tuning.cache_clear()
        self.assertEqual(tuning["concurrent_fragment_downloads"], 6)
        self.assertEqual(tuning["buffersize"], 4 * 1024 * 1024)

    def test_chrome_session_is_opt_in_and_limited_to_instagram(self):
        instagram_options = _base_options("https://www.instagram.com/p/example/", True)
        self.assertEqual(instagram_options["cookiesfrombrowser"], ("chrome",))
        public_options = _base_options("https://example.com/video", True)
        self.assertNotIn("cookiesfrombrowser", public_options)

    def test_chrome_cookie_file_is_opt_in_and_replaces_direct_session(self):
        with TemporaryDirectory() as temp:
            cookie_file = Path(temp) / "cookies.txt"
            cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            options = _base_options(
                "https://www.instagram.com/p/example/",
                True,
                str(cookie_file),
            )
            self.assertEqual(options["cookiefile"], str(cookie_file.resolve()))
            self.assertNotIn("cookiesfrombrowser", options)

    def test_tiktok_uses_yt_dlp_mobile_fallback_without_credentials(self):
        options = _base_options()
        app_info = options["extractor_args"]["tiktok"]["app_info"]
        self.assertEqual(len(app_info), 1)
        self.assertRegex(app_info[0], r"^7\d{18}$")

    def test_update_manifest_resolves_installer_and_versions(self):
        class Response:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self, _size):
                return json.dumps({
                    "version": "0.4.7",
                    "installer_url": "ClipLink-Setup.exe",
                    "sha256": "a" * 64,
                }).encode()

        with patch.dict(os.environ, {"CLIPLINK_UPDATE_URL": "https://updates.example/releases/update.json"}), \
                patch("desktop_app._safe_urlopen", return_value=Response()):
            manifest = _read_update_manifest()
        self.assertEqual(manifest["installer_url"], "https://updates.example/releases/ClipLink-Setup.exe")
        self.assertGreater(_version_tuple(manifest["version"]), _version_tuple("0.4.6"))

    def test_github_release_is_shaped_like_a_manifest(self):
        payload = {
            "tag_name": "v0.4.18",
            "body": "Correções e melhorias.",
            "assets": [
                {"name": "ClipLink-Setup.msi", "browser_download_url": "https://github.com/x/y/releases/download/v0.4.18/ClipLink-Setup.msi", "digest": "sha256:" + "b" * 64},
                {"name": "ClipLink-Setup.exe", "browser_download_url": "https://github.com/x/y/releases/download/v0.4.18/ClipLink-Setup.exe", "digest": "sha256:" + "a" * 64},
            ],
        }
        manifest = _github_release_to_manifest(payload)
        self.assertEqual(manifest["version"], "0.4.18")
        self.assertTrue(manifest["installer_url"].endswith("ClipLink-Setup.exe"))
        self.assertEqual(manifest["sha256"], "a" * 64)

    def test_github_release_requires_an_exe_asset_with_digest(self):
        with self.assertRaises(RuntimeError):
            _github_release_to_manifest({"tag_name": "v0.4.18", "assets": [
                {"name": "notas.txt", "browser_download_url": "https://github.com/x/y/notas.txt"},
            ]})
        with self.assertRaises(RuntimeError):
            _github_release_to_manifest({"tag_name": "v0.4.18", "assets": [
                {"name": "ClipLink-Setup.exe", "browser_download_url": "https://github.com/x/y/ClipLink-Setup.exe"},
            ]})
        with self.assertRaises(RuntimeError):
            _github_release_to_manifest({"tag_name": "nao-versao", "assets": []})

    def test_github_release_api_url_is_recognised_and_read(self):
        self.assertTrue(_is_github_release_api("https://api.github.com/repos/o/r/releases/latest"))
        self.assertFalse(_is_github_release_api("https://raw.githubusercontent.com/o/r/main/update-manifest.json"))

        class Response:
            def __enter__(self): return self
            def __exit__(self, *_a): return False
            def read(self, _size):
                return json.dumps({
                    "tag_name": "v0.5.0",
                    "assets": [{"name": "ClipLink-Setup.exe",
                                "browser_download_url": "https://github.com/o/r/releases/download/v0.5.0/ClipLink-Setup.exe",
                                "digest": "sha256:" + "c" * 64}],
                }).encode()

        with patch.dict(os.environ, {"CLIPLINK_UPDATE_URL": "https://api.github.com/repos/o/r/releases/latest"}), \
                patch("desktop_app._safe_urlopen", return_value=Response()):
            manifest = _read_update_manifest()
        self.assertEqual(manifest["version"], "0.5.0")
        self.assertEqual(manifest["sha256"], "c" * 64)

    def test_update_manifest_requires_https_and_sha256(self):
        with patch.dict(os.environ, {"CLIPLINK_UPDATE_URL": "http://updates.example/update.json"}):
            with self.assertRaises(RuntimeError):
                _read_update_manifest()

        manifest = {
            "version": "0.4.17",
            "installer_url": "https://updates.example/ClipLink-Setup.exe",
        }
        with self.assertRaises(RuntimeError):
            _download_update_installer(manifest)

    def test_public_redirect_handler_rejects_local_targets(self):
        request = urllib.request.Request("https://example.com/video")
        with self.assertRaises(ValueError):
            _PublicRedirectHandler().redirect_request(
                request, None, 302, "Found", {}, "http://127.0.0.1/private"
            )

    def test_lab_report_is_local_and_does_not_record_credentials(self):
        with TemporaryDirectory() as temp:
            with patch.dict(os.environ, {"LOCALAPPDATA": temp}):
                report_path = _write_lab_report(
                    "https://example.com/video/123",
                    {"formats": [{"format_id": "18", "ext": "mp4", "height": 720, "vcodec": "h264", "acodec": "aac"}]},
                    {
                        "title": "Teste",
                        "platform": "Example",
                        "media_kind": "video",
                        "content_type": "video",
                        "availability": "public",
                        "is_live": False,
                        "has_drm": False,
                        "format_count": 1,
                        "estimated_size": 1024,
                        "has_audio": True,
                        "has_video": True,
                        "available_heights": [720],
                    },
                )
                self.assertIsNotNone(report_path)
                payload = report_path.read_text(encoding="utf-8")
                self.assertIn('"credentials_used": false', payload)
                self.assertIn('"browser_session": null', payload)
                self.assertIn('"format_id": "18"', payload)

    def test_lab_report_records_evidence_hash(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            report = root / "report.json"
            report.write_text('{"evidence": []}', encoding="utf-8")
            media = root / "evidence.jpg"
            media.write_bytes(b"authorized-evidence")
            self.assertTrue(_append_lab_evidence(report, media))
            payload = report.read_text(encoding="utf-8")
            self.assertIn("evidence.jpg", payload)
            self.assertIn("sha256", payload)

    def test_history_round_trips_local_files_and_ignores_missing_entries(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            video = root / "video.mp4"
            video.write_bytes(b"video")
            history_file = root / "state" / "history.json"
            entries = [{"title": "Vídeo", "platform": "Instagram", "path": str(video), "saved_at": "13/10/2026 14:00"}]
            self.assertTrue(_save_history(history_file, entries))
            self.assertEqual(_load_history(history_file), entries)
            self.assertTrue(_save_history(history_file, [*entries, {"title": "Removido", "path": str(root / "gone.mp4")}]))
            self.assertEqual(_load_history(history_file), entries)

    def test_duration_label_handles_missing_and_hour_values(self):
        self.assertEqual(_duration_label(None), "Duração indisponível")
        self.assertEqual(_duration_label(3723), "1:02:03")
        self.assertEqual(_duration_label(61), "1:01 min")

    def test_tiktok_extractor_error_is_explained_without_raw_trace(self):
        message = ClipLinkApp._friendly_error(
            Exception("[TikTok] Unexpected response from webpage request")
        )
        self.assertIn("Plataformas podem mudar", message)
        self.assertNotIn("Traceback", message)

    def test_chrome_cookie_error_is_explained_without_raw_trace(self):
        message = ClipLinkApp._friendly_error(
            Exception("ERROR: Could not copy Chrome cookie database")
        )
        self.assertIn("Feche todas as janelas do Chrome", message)
        self.assertIn("cookies.txt", message)
        self.assertNotIn("Traceback", message)

    def test_app_bound_cookie_decrypt_error_points_to_the_cookie_file(self):
        message = ClipLinkApp._friendly_error(
            Exception("ERROR: failed to decrypt cookie (v20) with DPAPI")
        )
        self.assertIn("cookies.txt", message)
        self.assertNotIn("Traceback", message)

    def test_missing_chrome_profile_is_reported_before_yt_dlp_runs(self):
        with TemporaryDirectory() as temp:
            empty = Path(temp) / "sem-chrome"
            with patch.dict(os.environ, {"CLIPLINK_CHROME_USER_DATA": str(empty)}):
                problem = _chrome_session_problem()
        self.assertIsNotNone(problem)
        self.assertIn("cookies.txt", problem)

    def test_locked_cookie_database_asks_the_user_to_close_chrome(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "User Data"
            (root / "Default" / "Network").mkdir(parents=True)
            database = root / "Default" / "Network" / "Cookies"
            database.write_bytes(b"SQLite format 3\x00")
            with patch.dict(os.environ, {"CLIPLINK_CHROME_USER_DATA": str(root)}), \
                    patch("desktop_app._file_is_readable", return_value=False):
                problem = _chrome_session_problem()
        self.assertIsNotNone(problem)
        self.assertIn("Feche todas as janelas do Chrome", problem)

    def test_app_bound_encryption_blocks_the_direct_chrome_session(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "User Data"
            (root / "Default" / "Network").mkdir(parents=True)
            (root / "Default" / "Network" / "Cookies").write_bytes(b"SQLite format 3\x00")
            (root / "Local State").write_text(
                json.dumps({"os_crypt": {"app_bound_encrypted_key": "QVBQQg=="}}),
                encoding="utf-8",
            )
            self.assertTrue(_chrome_uses_app_bound_encryption(root))
            with patch.dict(os.environ, {"CLIPLINK_CHROME_USER_DATA": str(root)}), \
                    patch("desktop_app._cookie_encryption_tags", return_value={b"v20"}):
                problem = _chrome_session_problem()
                use_session, cookie_file, warning = _resolve_chrome_session(
                    "https://www.instagram.com/p/example/", True, ""
                )
        self.assertIn("App-Bound Encryption", problem)
        # The session only improves resolution, so the run continues without it.
        self.assertFalse(use_session)
        self.assertEqual(cookie_file, "")
        self.assertIn("seguiu sem a sessão", warning)

    def test_readable_legacy_cookies_keep_the_direct_chrome_session(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "User Data"
            (root / "Default" / "Network").mkdir(parents=True)
            (root / "Default" / "Network" / "Cookies").write_bytes(b"SQLite format 3\x00")
            (root / "Local State").write_text(
                json.dumps({"os_crypt": {"encrypted_key": "RFBBUEk="}}),
                encoding="utf-8",
            )
            self.assertEqual(len(_chrome_cookie_databases(root)), 1)
            self.assertFalse(_chrome_uses_app_bound_encryption(root))
            with patch.dict(os.environ, {"CLIPLINK_CHROME_USER_DATA": str(root)}):
                self.assertIsNone(_chrome_session_problem())
                self.assertEqual(
                    _resolve_chrome_session("https://www.instagram.com/p/example/", True, ""),
                    (True, "", ""),
                )

    def test_chrome_session_check_is_skipped_outside_instagram_and_when_opted_out(self):
        with patch("desktop_app._chrome_session_problem") as checker:
            self.assertEqual(
                _resolve_chrome_session("https://example.com/video", True, ""), (False, "", "")
            )
            self.assertEqual(
                _resolve_chrome_session("https://www.instagram.com/p/example/", False, ""),
                (False, "", ""),
            )
        checker.assert_not_called()

    def test_selected_cookie_file_wins_over_the_live_chrome_session(self):
        with TemporaryDirectory() as temp:
            cookie_file = Path(temp) / "cookies.txt"
            cookie_file.write_text("# Netscape HTTP Cookie File\n", encoding="utf-8")
            with patch("desktop_app._chrome_session_problem") as checker:
                use_session, chosen, warning = _resolve_chrome_session(
                    "https://www.instagram.com/p/example/", True, str(cookie_file)
                )
            checker.assert_not_called()
        self.assertTrue(use_session)
        self.assertEqual(chosen, str(cookie_file))
        self.assertEqual(warning, "")

    def test_a_vanished_cookie_file_warns_without_stopping_the_download(self):
        use_session, chosen, warning = _resolve_chrome_session(
            "https://www.instagram.com/p/example/", True, "C:/nao-existe/cookies.txt"
        )
        self.assertFalse(use_session)
        self.assertEqual(chosen, "")
        self.assertIn("Exporte os cookies", warning)

    def test_cookie_encryption_tags_read_a_locked_database_from_a_copy(self):
        import sqlite3

        with TemporaryDirectory() as temp:
            database = Path(temp) / "Cookies"
            connection = sqlite3.connect(str(database))
            connection.execute("CREATE TABLE cookies (host_key TEXT, encrypted_value BLOB)")
            connection.executemany(
                "INSERT INTO cookies VALUES (?, ?)",
                [
                    (".instagram.com", b"v20abcdef"),
                    (".example.com", b"v10abcdef"),
                ],
            )
            connection.commit()
            connection.close()
            self.assertTrue(_file_is_readable(database))
            self.assertEqual(_cookie_encryption_tags(database, "instagram.com"), {b"v20"})

    def test_json_ld_video_object_is_read_from_the_page(self):
        page = (
            '<html><head><script type="application/ld+json">'
            '{"@context":"https://schema.org","@type":"VideoObject","name":"Episodio 1",'
            '"contentUrl":"https://cdn.exemplo.com/stream/ep1/master.m3u8"}</script>'
            '<meta property="og:title" content="Episodio 1"></head><body></body></html>'
        )
        self.assertEqual(
            _json_ld_media_urls(page),
            ["https://cdn.exemplo.com/stream/ep1/master.m3u8"],
        )
        with patch("desktop_app._http_text", return_value=page):
            info = _generic_media_info("https://site.exemplo.com/ep1")
        self.assertEqual(info["title"], "Episodio 1")
        self.assertEqual(
            info["_cliplink_direct_url"], "https://cdn.exemplo.com/stream/ep1/master.m3u8"
        )

    def test_player_key_finds_a_stream_endpoint_without_a_media_extension(self):
        page = (
            '<html><head><title>Player</title></head><body><script>'
            'var cfg = {"file":"https://cdn.exemplo.com/api/stream?id=88","label":"1080p"};'
            '</script></body></html>'
        )
        self.assertEqual(
            _player_config_media_urls(page),
            ["https://cdn.exemplo.com/api/stream?id=88"],
        )
        with patch("desktop_app._http_text", return_value=page):
            info = _generic_media_info("https://site.exemplo.com/v/88")
        self.assertEqual(info["_cliplink_direct_url"], "https://cdn.exemplo.com/api/stream?id=88")

    def test_unrelated_links_are_not_mistaken_for_the_media(self):
        page = (
            '<html><body><a href="https://exemplo.com/sobre">sobre</a>'
            '<script>var t = {"tracker":"https://analytics.exemplo.com/t.js"};</script>'
            '</body></html>'
        )
        self.assertEqual(_player_config_media_urls(page), [])

    def test_ad_iframes_are_skipped_and_the_real_player_is_kept(self):
        page = (
            '<html><body>'
            '<iframe src="https://ads.doubleclick.net/banner"></iframe>'
            '<iframe src="https://googlesyndication.com/x"></iframe>'
            '<iframe src="https://player.exemplo.com/embed/55"></iframe>'
            '</body></html>'
        )
        self.assertEqual(
            _embedded_player_urls(page, "https://site.exemplo.com/x"),
            ["https://player.exemplo.com/embed/55"],
        )

    def test_embedded_player_is_handed_to_the_regular_extractors(self):
        page = (
            '<html><body><iframe src="https://player.exemplo.com/embed/55">'
            '</iframe></body></html>'
        )
        expected = {"id": "55", "title": "Do embed", "extractor_key": "Player"}

        class FakeYdl:
            def __init__(self):
                self.seen = []

            def extract_info(self, url, download=False):
                self.seen.append(url)
                return expected

        ydl = FakeYdl()
        with patch("desktop_app._http_text", return_value=page):
            info = _public_html_info(ydl, "https://site.exemplo.com/assistir/55")
        # The page itself exposes no media, so the embed is what gets extracted.
        self.assertEqual(ydl.seen, ["https://player.exemplo.com/embed/55"])
        self.assertEqual(info, expected)

    def test_page_media_wins_over_following_an_embed(self):
        page = (
            '<html><head><meta property="og:video" '
            'content="https://cdn.exemplo.com/v/direto.mp4"></head>'
            '<body><iframe src="https://player.exemplo.com/embed/55"></iframe></body></html>'
        )

        class FakeYdl:
            def extract_info(self, url, download=False):
                raise AssertionError("o embed não devia ser consultado")

        with patch("desktop_app._http_text", return_value=page):
            info = _public_html_info(FakeYdl(), "https://site.exemplo.com/x")
        self.assertEqual(info["_cliplink_direct_url"], "https://cdn.exemplo.com/v/direto.mp4")

    def test_a_page_with_no_media_and_no_embed_still_reports_the_page_error(self):
        page = "<html><body><p>nada aqui</p></body></html>"

        class FakeYdl:
            def extract_info(self, url, download=False):
                raise AssertionError("não há embed para consultar")

        with patch("desktop_app._http_text", return_value=page):
            with self.assertRaises(Exception) as context:
                _public_html_info(FakeYdl(), "https://site.exemplo.com/x")
        self.assertIn("mídia pública", str(context.exception))

    def test_image_is_found_through_several_public_sources(self):
        twitter = (
            '<html><head><meta name="twitter:image" '
            'content="https://cdn.exemplo.com/foto.jpg"><title>Foto</title></head></html>'
        )
        with patch("desktop_app._http_text", return_value=twitter):
            info = _generic_media_info("https://site.exemplo.com/p/1")
        self.assertEqual(info["_cliplink_direct_url"], "https://cdn.exemplo.com/foto.jpg")
        self.assertTrue(_looks_like_image(info, "https://site.exemplo.com/p/1"))

        ld = (
            '<html><head><script type="application/ld+json">'
            '{"@type":"ImageObject","contentUrl":"https://cdn.exemplo.com/a/b.jpg"}'
            '</script></head></html>'
        )
        with patch("desktop_app._http_text", return_value=ld):
            info = _generic_media_info("https://site.exemplo.com/y")
        self.assertEqual(info["_cliplink_direct_url"], "https://cdn.exemplo.com/a/b.jpg")

    def test_srcset_picks_the_widest_image(self):
        page = (
            '<html><body><img srcset="a-320.jpg 320w, a-1280.jpg 1280w, '
            'a-640.jpg 640w"></body></html>'
        )
        self.assertEqual(
            _public_image_candidates(page, "https://site.exemplo.com/z"),
            ["https://site.exemplo.com/a-1280.jpg"],
        )

    def test_video_keeps_priority_and_the_image_becomes_the_poster(self):
        page = (
            '<html><head><meta property="og:video" '
            'content="https://cdn.exemplo.com/v.mp4">'
            '<meta property="og:image" content="https://cdn.exemplo.com/thumb.jpg">'
            '</head></html>'
        )
        with patch("desktop_app._http_text", return_value=page):
            info = _generic_media_info("https://site.exemplo.com/v/1")
        self.assertEqual(info["_cliplink_direct_url"], "https://cdn.exemplo.com/v.mp4")
        self.assertEqual(info["thumbnail"], "https://cdn.exemplo.com/thumb.jpg")

    def test_an_image_tag_pointing_at_a_video_is_not_treated_as_an_image(self):
        page = (
            '<html><head><meta property="og:image" '
            'content="https://cdn.exemplo.com/clip.mp4"></head></html>'
        )
        self.assertEqual(_public_image_candidates(page, "https://site.exemplo.com/w"), [])

    def test_private_search_requires_an_individual_video_url(self):
        hidden_domain = base64.b64decode("eGhhY2Nlc3MuY29t").decode("ascii")
        with self.assertRaises(Exception) as context:
            _custom_media_info(f"https://{hidden_domain}/search/video")
        self.assertIn("link individual", str(context.exception))

    def test_kwai_share_link_picks_requested_photo_even_when_not_first(self):
        page = (
            '<html><head>'
            '<link rel="canonical" href="https://www.kwai.com/@realuser/video/5218133230729249646">'
            '<meta property="og:url" content="https://www.kwai.com/@realuser/video/5218133230729249646">'
            '</head><body><script>window.__NUXT__=(function(){'
            # Primeiro bloco é um vídeo RECOMENDADO (deve ser ignorado).
            'q[0]={photo_id_str:"1111",'
            'main_mv_urls:[{cdn:a,url:"https:\\u002F\\u002Faws-br-cdn.kwai.net\\u002Fupic\\u002F2026\\u002F10\\u002F23\\u002F11\\u002Frec.mp4?tag=rec"}],'
            'cover_thumbnail_urls:[{cdn:a,url:"https:\\u002F\\u002Faws-br-pic.kwai.net\\u002Fupic\\u002F2026\\u002F10\\u002F23\\u002F11\\u002Frec.webp"}]};'
            # Segundo bloco é o vídeo PEDIDO pela URL.
            'q[1]={photo_id_str:"5218133230729249646",'
            'main_mv_urls:[{cdn:a,url:"https:\\u002F\\u002Faws-br-cdn.kwai.net\\u002Fupic\\u002F2025\\u002F08\\u002F02\\u002F23\\u002Fwanted.mp4?tag=1"},'
            '{cdn:b,url:"https:\\u002F\\u002Fak-br-cdn.kwai.net\\u002Fupic\\u002F2025\\u002F08\\u002F02\\u002F23\\u002Fwanted.mp4?tag=2"}],'
            'cover_thumbnail_urls:[{cdn:a,url:"https:\\u002F\\u002Faws-br-pic.kwai.net\\u002Fupic\\u002F2025\\u002F08\\u002F02\\u002F23\\u002Fwanted.webp"}]};'
            '}());</script></body></html>'
        )
        with patch("desktop_app._http_text", return_value=page), \
             patch("desktop_app.validate_url", side_effect=lambda value: value):
            info = _custom_media_info("https://www.kwai.com/@realuser/video/5218133230729249646")
        self.assertEqual(info["extractor_key"], "Kwai")
        self.assertEqual(info["id"], "5218133230729249646")
        self.assertEqual(info["uploader"], "realuser")
        self.assertIn("realuser", info["title"])
        self.assertEqual(len(info["formats"]), 2)
        self.assertIn("wanted.mp4", info["_cliplink_direct_url"])
        self.assertNotIn("rec.mp4", info["_cliplink_direct_url"])
        self.assertIn("2025/08/02", info["thumbnail"])
        self.assertTrue(info["_cliplink_generic_adapter"])

    def test_kwai_short_link_resolves_photo_id_from_canonical_meta(self):
        page = (
            '<html><head>'
            '<meta property="og:url" content="https://www.kwai.com/@user/video/7777">'
            '</head><body><script>'
            'q[0]={photo_id_str:"7777",'
            'main_mv_urls:[{cdn:a,url:"https:\\u002F\\u002Faws-br-cdn.kwai.net\\u002Fupic\\u002Fv.mp4?tag=1"}]};'
            '</script></body></html>'
        )
        with patch("desktop_app._http_text", return_value=page), \
             patch("desktop_app.validate_url", side_effect=lambda value: value):
            info = _custom_media_info("https://k.kwai.com/p/ABCDE")
        self.assertEqual(info["id"], "7777")
        self.assertIn("v.mp4", info["_cliplink_direct_url"])

    def test_kwai_page_without_media_block_raises_a_clear_error(self):
        from yt_dlp.utils import DownloadError
        with patch("desktop_app._http_text", return_value="<html><title>Kwai</title></html>"), \
             self.assertRaises(DownloadError) as context:
            _custom_media_info("https://www.kwai.com/@user/video/0")
        self.assertIn("Kwai", str(context.exception))

    def test_unsupported_url_error_does_not_reveal_site_list(self):
        message = ClipLinkApp._friendly_error(Exception("Unsupported URL"))
        self.assertIn("link público", message)
        self.assertNotIn("Site público:", message)

    def test_unavailable_instagram_resolution_has_actionable_message(self):
        message = ClipLinkApp._friendly_error(
            Exception("ERROR: [Instagram] Requested format is not available. Use --list-formats")
        )
        self.assertIn("Melhor disponível", message)
        self.assertNotIn("--list-formats", message)

    def test_instagram_image_error_has_actionable_message(self):
        message = ClipLinkApp._friendly_error(Exception("There is no video in this post"))
        self.assertIn("Selecione Imagem", message)

    def test_partial_files_created_after_start_are_cleaned(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            old_part = root / "old.part"
            old_part.write_bytes(b"keep")
            started_at = time.time()
            os.utime(old_part, (started_at - 10, started_at - 10))
            new_part = root / "new.part"
            new_part.write_bytes(b"remove")
            new_part.touch()
            ytdl = root / "new.ytdl"
            ytdl.write_bytes(b"remove")
            ytdl.touch()

            ClipLinkApp._cleanup_partial_files(root, started_at - 1)

            self.assertTrue(old_part.exists())
            self.assertFalse(new_part.exists())
            self.assertFalse(ytdl.exists())

    def test_output_path_cannot_escape_selected_folder(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "downloads"
            root.mkdir()
            safe = root / "video.mp4"
            self.assertEqual(_confine_output_path(safe, root), safe.resolve())
            with self.assertRaises(ValueError):
                _confine_output_path(root.parent / "outside.mp4", root)


if __name__ == "__main__":
    unittest.main()
