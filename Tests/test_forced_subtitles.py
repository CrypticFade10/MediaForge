"""Regression checks for the worker's language selection and progress protocol."""

import importlib.util
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


worker_path = Path(__file__).resolve().parents[1] / "App" / "Subtitles" / "forced_subtitles.py"
sys.path.insert(0, str(worker_path.parent))
import subtitle_sources as sources
spec = importlib.util.spec_from_file_location("forced_subtitles", worker_path)
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)


def track(language, *, default=False, commentary=False):
    return {"tags": {"language": language}, "disposition": {"default": default, "comment": commentary}}


class ForcedSubtitlesTests(unittest.TestCase):
    def test_automatic_and_manual_track_selection(self):
        tracks = [track("eng", default=True), track("ger", commentary=True), track("deu-DE"), track("fre")]
        self.assertIs(worker.choose_audio(tracks, 0), tracks[0])
        self.assertIs(worker.choose_audio(tracks, 0, "de"), tracks[2])
        self.assertIs(worker.choose_audio(tracks, 0, "fr"), tracks[3])
        self.assertIs(worker.choose_audio(tracks, 0, "it"), tracks[0])
        self.assertIs(worker.choose_audio(tracks, 2, "en"), tracks[1])
        self.assertIs(worker.choose_audio([tracks[2]], 0, "en"), tracks[2])
        with self.assertRaisesRegex(ValueError, "Select the audio track manually"):
            worker.choose_audio(tracks[1:], 0)

    def generate_cues(self, target, translator):
        model = Mock()
        model.detect_language.side_effect = [
            ("en", 0.97, []), ("fr", 0.98, []), ("it", 0.94, []),
            ("de", 0.96, []), ("es", 0.33, []),
        ]
        model.transcribe.side_effect = lambda clip, **options: (
            [SimpleNamespace(start=0.25, end=0.75, text=f'  line {options["language"]}  ')], None,
        )
        spans = [(i * worker.SAMPLE_RATE, (i + 1) * worker.SAMPLE_RATE) for i in range(5)]
        with patch.object(worker, "load_text_translator", return_value=translator):
            cues = list(worker.find_dialogue(bytearray(5 * worker.SAMPLE_RATE), spans, model, 0.65, target, Mock()))
        return cues, [(call.kwargs["language"], call.kwargs["task"]) for call in model.transcribe.call_args_list]

    def test_multiple_foreign_languages_form_one_english_subtitle(self):
        cues, calls = self.generate_cues("en", None)
        self.assertEqual(calls, [("fr", "translate"), ("it", "translate"), ("de", "translate")])
        self.assertEqual(cues, [
            (1.25, 1.75, "line fr", "fr"),
            (2.25, 2.75, "line it", "it"),
            (3.25, 3.75, "line de", "de"),
        ])

    def test_french_target_skips_french_and_translates_english_speech(self):
        cues, calls = self.generate_cues("fr", lambda text: f"French: {text}")
        self.assertEqual(calls, [("en", "transcribe"), ("it", "translate"), ("de", "translate")])
        self.assertEqual([cue[2] for cue in cues], ["French: line en", "French: line it", "French: line de"])

    def test_progress_updates_estimated_remaining_time(self):
        report = Mock()
        with patch.object(worker, "monotonic", side_effect=[0, 0.1, 2, 4]):
            update = worker.progress_counter(report, "Translating dialogue", 4)
            update(1)
            update(2)
            update(4)
        self.assertEqual([call.args for call in report.call_args_list], [
            ("Translating dialogue", 0, 4),
            ("Translating dialogue", 2, 4, 2),
            ("Translating dialogue", 4, 4, 0),
        ])


class WindowsRuntimeTests(unittest.TestCase):
    def test_preloads_the_python_wheel_dll_before_toolkit_paths(self):
        with TemporaryDirectory() as folder:
            root = Path(folder)
            toolkit = root / "v12.8"
            (toolkit / "bin").mkdir(parents=True)
            name = "cublas64_12.dll"
            wheel = root / name
            wheel.touch()
            (toolkit / "bin" / name).touch()
            with patch.object(worker, "installed_files", return_value=[wheel]), \
                    patch.object(worker.ctypes, "WinDLL", create=True) as load:
                library, path = worker.load_windows_library(name, "nvidia-cublas-cu12", [toolkit])
                load.assert_called_once_with(str(wheel))
                self.assertIs(library, load.return_value)
                self.assertEqual(path, wheel)

    def test_missing_and_unloadable_libraries_have_different_diagnostics(self):
        name = "cublas64_12.dll"
        with patch.object(worker, "installed_files", return_value=[]), patch.dict(worker.os.environ, {"PATH": ""}):
            with self.assertRaisesRegex(RuntimeError, "was not found"):
                worker.load_windows_library(name, "nvidia-cublas-cu12", [])
        with TemporaryDirectory() as folder:
            wheel = Path(folder) / name
            wheel.touch()
            with patch.object(worker, "installed_files", return_value=[wheel]), \
                    patch.dict(worker.os.environ, {"PATH": ""}), \
                    patch.object(worker.ctypes, "WinDLL", side_effect=OSError("missing dependency"), create=True):
                with self.assertRaisesRegex(RuntimeError, "found but Windows could not load it.*missing dependency"):
                    worker.load_windows_library(name, "nvidia-cublas-cu12", [])


    def test_powershell_setup_command_targets_the_actual_python(self):
        with patch.object(worker.sys, "platform", "win32"), \
                patch.object(worker.sys, "executable", r"C:\John's Tools\python.exe"):
            self.assertEqual(worker.pip_install_command("faster-whisper==1.2.1"),
                             r"& 'C:\John''s Tools\python.exe' -m pip install faster-whisper==1.2.1")


class CoverageTests(unittest.TestCase):
    def test_overlapping_recovery_windows_cover_a_language_switch(self):
        rate = worker.SAMPLE_RATE
        windows = list(worker.recovery_windows([(0, 6 * rate)]))
        self.assertEqual(windows, [(0, 3 * rate), (24000, 72000), (3 * rate, 6 * rate)])
        audio = bytearray(6 * rate)
        model = Mock()
        model.detect_language.side_effect = [("en", 0.96, []), ("en", 0.93, []), ("de", 0.58, [])]
        model.transcribe.return_value = ([
            SimpleNamespace(start=0.2, end=0.6, text="Hello", no_speech_prob=0.1, avg_logprob=-0.35),
            SimpleNamespace(start=1.0, end=1.5, text="Hallucination", no_speech_prob=0.8, avg_logprob=-0.95),
        ], None)
        with patch.object(worker, "candidate_audio", side_effect=lambda clip, _: clip):
            cues = list(worker.find_dialogue(audio, windows, model, 0.55, "en", Mock(), recovery=True))
        self.assertEqual(cues, [(3.2, 3.6, "Hello", "de")])

    def test_hints_prioritize_plausible_languages_and_select_translation_models(self):
        detector = Mock()
        detector.detect_language.side_effect = [("de", 0.56, []), ("it", 0.56, []), ("en", 0.91, [])]
        translator = Mock()
        translator.transcribe.return_value = ([SimpleNamespace(start=0, end=0.5, text="Hello")], None)
        models = Mock(return_value=translator)
        models.source_for.side_effect = lambda language: language
        audio = bytearray(3 * worker.SAMPLE_RATE)
        spans = [(i * worker.SAMPLE_RATE, (i + 1) * worker.SAMPLE_RATE) for i in range(3)]
        cues = list(worker.find_dialogue(audio, spans, detector, 0.65, "en", Mock(),
                                        hints={"de"}, models=models))
        self.assertEqual(cues, [(0.0, 0.5, "Hello", "de")])
        models.assert_called_once_with("de")
        detector.transcribe.assert_not_called()

    def test_switching_releases_the_previous_model_and_reuses_an_active_model(self):
        base, german, italian = Mock(), Mock(), Mock()
        load = Mock(side_effect=[base, german, italian])
        models = worker.SpeechModels("base", {"de": "german", "it": "italian"}, load, base_local=False)
        self.assertIs(models(), base)
        self.assertIs(models("de"), german)
        self.assertIs(models("de"), german)
        self.assertIs(models("it"), italian)
        self.assertEqual([call.args for call in load.call_args_list],
                         [("base", False), ("german", True), ("italian", True)])
        base.model.unload_model.assert_called_once()
        german.model.unload_model.assert_called_once()
        italian.model.unload_model.assert_not_called()

    def test_reference_adds_missing_cues_and_prevents_duplicates(self):
        reference = sources.read_srt(
            b"1\r\n00:00:01,500 --> 00:00:02,700\r\nAlready covered\r\n\r\n"
            b"2\r\n00:00:06,000 --> 00:00:08,000\r\nOutside file\r\n", 5, "reference")
        self.assertEqual(sources.merge_cues(reference, [
            (1.6, 2.6, "Same line translated differently", "de"),
            (3.2, 3.6, "New line", "de"),
            (3.25, 3.7, "New line!", "de"),
        ]), [(1.5, 2.7, "Already covered", "reference"), (3.2, 3.6, "New line", "de")])

    def test_movie_and_series_ids(self):
        self.assertEqual(sources.title_parameters("Movie.1999.{tmdb-603}"), {"tmdb_id": 603})
        self.assertEqual(sources.title_parameters("Show [tmdbid=42] S02E03"), {
            "parent_tmdb_id": 42, "season_number": 2, "episode_number": 3})
        self.assertEqual(sources.title_parameters("Show S02E03", "tt0133093"), {"imdb_id": 133093})
        self.assertEqual(sources.title_parameters("Movie [tt0133093]"), {"imdb_id": 133093})
        with self.assertRaisesRegex(ValueError, "numeric TMDB"):
            sources.title_parameters("Film", "movie")

    def test_online_download_requires_a_forced_exact_match(self):
        matched = {"attributes": {"moviehash_match": True, "foreign_parts_only": True, "language": "en",
                                  "files": [{"file_id": 77}]}}
        with patch.object(sources, "movie_hash", return_value="0000000000010000"), \
                patch.object(sources, "api_request", side_effect=[
                    {"data": [matched]}, {"link": "https://dl.opensubtitles.com/subtitle.srt"},
                ]) as api, patch.object(sources, "fetch", return_value=b"1\n00:00:01,000 --> 00:00:02,000\nMatched\n"):
            cues = sources.online_reference(Path("Film [tmdb-603].mkv"), 5, "en", "", "key", Mock())
        self.assertEqual(cues, [(1.0, 2.0, "Matched", "OpenSubtitles")])
        self.assertEqual(api.call_args_list[0].args[2]["moviehash_match"], "only")
        self.assertEqual(api.call_args_list[1].kwargs["body"]["file_id"], 77)

        matched["attributes"]["moviehash_match"] = False
        matched["attributes"]["url"] = "https://www.opensubtitles.com/en/subtitles/test"
        with patch.object(sources, "movie_hash", return_value="0000000000010000"), \
                patch.object(sources, "api_request", side_effect=[{"data": [matched]}, {"data": [matched]}]) as api:
            log = Mock()
            self.assertEqual(sources.online_reference(Path("Film [tmdb-603].mkv"), 5, "en", "", "key", log), [])
        self.assertEqual(api.call_args_list[1].args[2]["tmdb_id"], 603)
        self.assertTrue(any("Title-only subtitle match" in item.args[0] for item in log.call_args_list))
        self.assertFalse(sources.approved_url("https://api.opensubtitles.com.example.com/file", True))

    def test_open_subtitles_hash_uses_file_size_and_both_blocks(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "video.mkv"
            path.write_bytes((1).to_bytes(8, "little") * 8192 + b"\0" * 65536)
            self.assertEqual(sources.movie_hash(path), "0000000000022000")


if __name__ == "__main__":
    unittest.main()
