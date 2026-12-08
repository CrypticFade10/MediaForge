"""Regression checks for the worker's language selection and progress protocol."""

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


worker_path = Path(__file__).resolve().parents[1] / "App" / "Subtitles" / "forced_subtitles.py"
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


if __name__ == "__main__":
    unittest.main()
