"""Local speech detection and translation worker for the MediaForge launcher."""

import argparse
import ctypes
from functools import cache
from importlib import metadata
import json
import mmap
import os
import platform
from pathlib import Path
import re
import subprocess
import sys
from tempfile import NamedTemporaryFile
from time import monotonic

SAMPLE_RATE = 16000
VIDEO_EXTENSIONS = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".webm", ".mpg", ".mpeg"}
LANGUAGE_TAGS = {
    "ar": {"ara"}, "zh": {"chi", "zho", "cmn"}, "cs": {"ces", "cze"}, "da": {"dan"},
    "nl": {"dut", "nld"}, "en": {"eng"}, "fi": {"fin"}, "fr": {"fra", "fre"},
    "de": {"deu", "ger"}, "el": {"ell", "gre"}, "he": {"heb"}, "hi": {"hin"},
    "hu": {"hun"}, "id": {"ind"}, "it": {"ita"}, "ja": {"jpn"}, "ko": {"kor"},
    "pl": {"pol"}, "pt": {"por"}, "ro": {"ron", "rum"}, "ru": {"rus"}, "es": {"spa"},
    "sv": {"swe"}, "th": {"tha"}, "tr": {"tur"}, "uk": {"ukr"}, "vi": {"vie"},
}
PROGRESS_PREFIX = "MEDIAFORGE_PROGRESS "


def run_tool(command):
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise ValueError(result.stderr.decode("utf-8", errors="replace").strip() or "Media tool failed.")
    return result.stdout


def commentary(stream):
    return (stream.get("disposition", {}).get("comment", 0)
            or "commentary" in stream.get("tags", {}).get("title", "").casefold())


def choose_audio(streams, override, target_language="en"):
    if not streams:
        raise ValueError("No audio tracks found.")
    if override:
        if override > len(streams):
            raise ValueError(f"Audio track {override} is unavailable.")
        return streams[override - 1]
    matching_tags = LANGUAGE_TAGS.get(target_language, set()) | {target_language}
    matching = [stream for stream in streams if stream_language(stream) in matching_tags]
    if matching:
        return max(matching, key=lambda stream: (
            not commentary(stream),
            stream.get("disposition", {}).get("default", 0),
        ))
    if len(streams) == 1:
        return streams[0]
    defaults = [stream for stream in streams if not commentary(stream) and stream.get("disposition", {}).get("default")]
    if len(defaults) == 1:
        return defaults[0]
    raise ValueError(f"No audio track matched {target_language} and there is no single default track. Select the audio track manually.")


def stream_language(stream):
    return stream.get("tags", {}).get("language", "").strip().casefold().replace("_", "-").split("-")[0]


@cache
def load_text_translator(target_language):
    if target_language == "en":
        return None
    try:
        from argostranslate import translate
    except ImportError as error:
        raise RuntimeError("Install Argos Translate in this Python environment: python -m pip install argostranslate==1.11.0") from error
    source = translate.get_language_from_code("en")
    target = translate.get_language_from_code(target_language)
    route = source.get_translation(target) if source and target else None
    if route is None:
        raise ValueError(f"Install the selected language model: argospm update, then argospm install translate-en_{target_language}.")
    return route.translate


def progress_counter(report, stage, total):
    started = monotonic()
    last_report = started
    report(stage, 0, total)

    def update(completed):
        nonlocal last_report
        now = monotonic()
        if completed == total or now - last_report >= 0.5:
            elapsed = now - started
            eta = elapsed * (total - completed) / completed if elapsed >= 1 and completed else None
            report(stage, completed, total, eta)
            last_report = now

    return update


def find_dialogue(audio, spans, model, confidence, target_language, report):
    candidates = []
    uncertain = 0
    update = progress_counter(report, "Identifying speech languages", len(spans))
    for index, (start, end) in enumerate(spans, 1):
        clip = audio[start:end]
        language, probability, _ = model.detect_language(audio=clip)
        if probability < confidence:
            uncertain += 1
        elif language != target_language:
            candidates.append((start, end, language))
        update(index)

    if uncertain:
        print(f"Skipped {uncertain} speech segments with uncertain language.", flush=True)
    print(f"Pass 2: translating {len(candidates)} segment(s) to {target_language}.", flush=True)
    if not candidates:
        return
    if target_language != "en":
        report("Preparing text translation")
    translate_text = load_text_translator(target_language)
    update = progress_counter(report, "Translating dialogue", len(candidates))
    for index, (start, end, language) in enumerate(candidates, 1):
        clip = audio[start:end]
        # Whisper translates into English. English speech only needs transcription.
        segments, _ = model.transcribe(
            clip, language=language, task="transcribe" if language == "en" else "translate",
            condition_on_previous_text=False,
            beam_size=5, vad_filter=False, log_progress=False,
        )
        clip_length = len(clip) / SAMPLE_RATE
        for segment in segments:
            text = " ".join(segment.text.split())
            cue_start = max(0.0, segment.start)
            cue_end = min(clip_length, segment.end)
            if text and round(cue_end * 1000) > round(cue_start * 1000):
                if translate_text is not None:
                    text = " ".join(translate_text(text).split())
                if not text:
                    continue
                offset = start / SAMPLE_RATE
                yield offset + cue_start, offset + cue_end, text, language
        update(index)


def timestamp(seconds):
    minutes, millis = divmod(round(seconds * 1000), 60000)
    hours, minutes = divmod(minutes, 60)
    seconds, millis = divmod(millis, 1000)
    return f"{hours:02}:{minutes:02}:{seconds:02},{millis:03}"


def write_srt(output, cues):
    # Stage on the destination filesystem so simultaneous runs cannot replace a sidecar.
    with NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n", dir=output.parent,
                            prefix=".mediaforge-", suffix=".tmp", delete=False) as file:
        temporary = Path(file.name)
        try:
            for index, (start, end, text, _) in enumerate(cues, 1):
                file.write(f"{index}\n{timestamp(start)} --> {timestamp(end)}\n{text}\n\n")
            file.close()
            if os.name == "nt":
                temporary.rename(output)
            else:
                os.link(temporary, output)
        finally:
            file.close()
            temporary.unlink(missing_ok=True)


def speech_spans(audio, get_speech_timestamps, options, report):
    # Limit the VAD working set while retaining the original media timeline.
    block_size = 180 * SAMPLE_RATE
    blocks = range(0, len(audio), block_size)
    update = progress_counter(report, "Finding speech", len(blocks))
    for index, begin in enumerate(blocks, 1):
        block = audio[begin:begin + block_size]
        for span in get_speech_timestamps(block, options):
            yield begin + span["start"], begin + span["end"]
        update(index)


def process_video(path, output, args, get_model, report):
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    streams = json.loads(run_tool([
        args.ffprobe, "-v", "error", "-select_streams", "a", "-show_streams", "-of", "json", str(path),
    ])).get("streams", [])
    track = choose_audio(streams, args.audio_track, args.target_language)
    print(f"Decoding audio track {streams.index(track) + 1} ({stream_language(track) or 'untagged'}).", flush=True)
    pcm = Path(args.work_dir) / "audio.f32"
    try:
        report("Decoding audio")
        run_tool([
            args.ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-copyts",
            "-start_at_zero", "-i", str(path), "-map", f"0:{track['index']}",
            "-af", "aresample=16000:async=1:first_pts=0", "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-c:a", "pcm_f32le", "-f", "f32le", str(pcm),
        ])
        if pcm.stat().st_size == 0:
            print("No audio samples.", flush=True)
            return False
        print("Pass 1: detecting speech and identifying its language.", flush=True)
        with pcm.open("rb") as file:
            with mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as mapped:
                audio = np.ndarray(shape=(len(mapped) // 4,), dtype="<f4", buffer=mapped)
                options = VadOptions(min_speech_duration_ms=200, min_silence_duration_ms=300,
                                     max_speech_duration_s=6, speech_pad_ms=100)
                spans = list(speech_spans(audio, get_speech_timestamps, options, report))
                cues = []
                if spans:
                    report("Preparing speech model")
                    cues = list(find_dialogue(audio, spans, get_model(), args.confidence,
                                              args.target_language, report))
                del audio
    finally:
        pcm.unlink(missing_ok=True)

    if not cues:
        print("No confident foreign-language cues found.", flush=True)
        return False
    report("Writing SRT")
    write_srt(output, sorted(cues))
    languages = ", ".join(sorted({language for _, _, _, language in cues}))
    print(f"Created {output} ({len(cues)} cues; detected languages: {languages}).", flush=True)
    return True


def local_model_path(directory):
    path = directory.resolve()
    if not path.is_dir():
        raise ValueError(f"Local model folder does not exist: {path}")
    required = ("model.bin", "config.json", "tokenizer.json")
    missing = [name for name in required if not (path / name).is_file()]
    if missing:
        raise ValueError(f"Choose a downloaded CTranslate2 Whisper model folder. Missing: {', '.join(missing)}.")
    return str(path)


def installed_files(package, filename):
    try:
        distribution = metadata.distribution(package)
    except metadata.PackageNotFoundError:
        return []
    return [Path(distribution.locate_file(file)) for file in distribution.files or ()
            if file.name.casefold() == filename.casefold()]


def windows_toolkits():
    root = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "NVIDIA GPU Computing Toolkit" / "CUDA"
    paths = [Path(value) for name, value in os.environ.items() if name.startswith("CUDA_PATH") and value]
    paths.extend(sorted(root.glob("v*")))
    return list(dict.fromkeys(path for path in paths if path.is_dir()))


class CudaLibraryError(RuntimeError):
    """A required CUDA library could not be found or loaded."""


def load_windows_library(filename, package, toolkits):
    # Load by absolute path so CTranslate2's native LoadLibrary call can reuse this module.
    paths = installed_files(package, filename)
    paths.extend(directory / filename for toolkit in toolkits
                 for directory in (toolkit / "bin", toolkit / "bin" / "x64"))
    paths.extend(Path(directory.strip('"')) / filename
                 for directory in os.environ.get("PATH", "").split(os.pathsep)
                 if Path(directory.strip('"')).is_absolute())
    errors = []
    for path in dict.fromkeys(paths):
        if path.is_file():
            try:
                return ctypes.WinDLL(str(path)), path
            except OSError as error:
                errors.append(f"{path}: {error}")
    if errors:
        raise CudaLibraryError(f"{filename} was found but Windows could not load it. " + " | ".join(errors))
    raise CudaLibraryError(f"{filename} was not found in {package}, installed toolkits, or PATH.")


def report_nvidia():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace", timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode == 0 and result.stdout.strip():
            print("NVIDIA GPU, driver, VRAM: " + result.stdout.strip(), flush=True)
            return
        if result.stderr.strip():
            print("nvidia-smi: " + result.stderr.strip(), flush=True)
    except (OSError, subprocess.TimeoutExpired) as error:
        print(f"nvidia-smi unavailable: {error}", flush=True)


def report_windows_cuda():
    report_nvidia()
    toolkits = windows_toolkits()
    descriptions = []
    for path in toolkits:
        try:
            version = json.loads((path / "version.json").read_text(encoding="utf-8"))["cuda"]["version"]
        except (OSError, ValueError, KeyError, TypeError):
            version = ""
        descriptions.append(f"{path} ({version})" if version else str(path))
    print("CUDA Toolkit folders: " + (", ".join(descriptions) or "none detected"), flush=True)
    for package in ("nvidia-cublas-cu12", "nvidia-cudnn-cu12"):
        try:
            version = metadata.version(package)
        except metadata.PackageNotFoundError:
            version = "not installed"
        print(f"{package}: {version}", flush=True)


def check_cublas_handle(library):
    handle = ctypes.c_void_p()
    status = library.cublasCreate_v2(ctypes.byref(handle))
    if status != 0:
        raise RuntimeError(f"cuBLAS failed to initialize on the GPU (status {status}).")
    library.cublasDestroy_v2(handle)


def compute_type_for(device, diagnostic=False):
    if device == "cpu":
        return "int8"

    import ctranslate2

    if sys.platform == "win32":
        toolkits = windows_toolkits()
        # Official 4.x Windows wheels currently use CUDA 12. A newer Toolkit
        # may be installed alongside the versioned cuBLAS runtime wheel.
        cublas, path = load_windows_library("cublas64_12.dll", "nvidia-cublas-cu12", toolkits)
        if diagnostic:
            print(f"Loaded cuBLAS: {path}", flush=True)
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", ctranslate2.__version__)
        version = tuple(map(int, match.groups())) if match else ()
        if version and version < (4, 6, 3):
            cudnn_major = 9 if version >= (4, 5, 0) else 8
            _, cudnn_path = load_windows_library(f"cudnn64_{cudnn_major}.dll", "nvidia-cudnn-cu12", toolkits)
            if diagnostic:
                print(f"Loaded cuDNN: {cudnn_path}", flush=True)

    count = ctranslate2.get_cuda_device_count()
    if count == 0:
        raise RuntimeError("CTranslate2 cannot see a CUDA device. Check the NVIDIA driver and the CTranslate2 build.")
    supported = ctranslate2.get_supported_compute_types("cuda")
    if diagnostic:
        print(f"CTranslate2 sees {count} CUDA device(s). Compute types: {', '.join(sorted(supported))}", flush=True)
        if sys.platform == "win32":
            check_cublas_handle(cublas)
            print("cuBLAS initialized on the GPU.", flush=True)
    for compute_type in ("float16", "int8_float32", "float32"):
        if compute_type in supported:
            return compute_type
    raise RuntimeError("This NVIDIA device has no supported Whisper compute type.")


def load_model(model_source, device, compute_type, whisper_model, local):
    label = "local Whisper model" if local else "Whisper preset"
    print(f"Loading {label} {model_source} on {device.upper()} ({compute_type}).", flush=True)
    model = whisper_model(model_source, device=device, compute_type=compute_type,
                          local_files_only=local)
    if not model.model.is_multilingual:
        raise ValueError("Choose a multilingual Whisper model trained for speech translation.")
    return model


def pip_install_command(*packages):
    package_args = " ".join(packages)
    if sys.platform == "win32":
        executable = sys.executable.replace("'", "''")
        return f"& '{executable}' -m pip install {package_args}"
    import shlex

    return f"{shlex.quote(sys.executable)} -m pip install {package_args}"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("path", type=Path, nargs="?")
    parser.add_argument("--check-runtime", action="store_true")
    parser.add_argument("--ffmpeg")
    parser.add_argument("--ffprobe")
    parser.add_argument("--work-dir")
    models = parser.add_mutually_exclusive_group()
    models.add_argument("--model", choices=["small", "medium", "large-v3"], default="medium")
    models.add_argument("--model-dir", type=Path)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--audio-track", type=int, default=0)
    parser.add_argument("--target-language", choices=sorted(LANGUAGE_TAGS), default="en")
    parser.add_argument("--confidence", type=float, default=0.65)
    args = parser.parse_args()
    if args.audio_track < 0 or not 0 <= args.confidence <= 1:
        parser.error("Audio track must be nonnegative and confidence must be between 0 and 1.")

    if not args.check_runtime and not all((args.path, args.ffmpeg, args.ffprobe, args.work_dir)):
        parser.error("A video or folder, --ffmpeg, --ffprobe, and --work-dir are required for generation.")

    if args.check_runtime:
        print(f"Python: {sys.executable} ({platform.python_version()}, {platform.machine()})", flush=True)
        for package in ("faster-whisper", "ctranslate2"):
            try:
                version = metadata.version(package)
            except metadata.PackageNotFoundError:
                version = "not installed"
            print(f"{package}: {version}", flush=True)
        if args.device == "cuda" and sys.platform == "win32":
            report_windows_cuda()
    try:
        from faster_whisper import WhisperModel
        compute_type = compute_type_for(args.device, diagnostic=args.check_runtime)
    except ImportError as error:
        print(f"Whisper could not start: {error}")
        if isinstance(error, ModuleNotFoundError):
            print("Install the Whisper runtime using this PowerShell command:" if sys.platform == "win32"
                  else "Install the Whisper runtime using this command:")
            print(pip_install_command("faster-whisper==1.2.1"))
        else:
            print("Check the Python and package versions shown above. Use 64-bit Python on Windows.")
        return 1
    except (RuntimeError, OSError, ValueError) as error:
        print(f"{args.device.upper()} runtime check failed: {error}")
        if isinstance(error, CudaLibraryError):
            print("Install the supported GPU libraries into this Python environment using PowerShell:")
            print(pip_install_command("ctranslate2==4.9.2", "nvidia-cublas-cu12"))
        if args.device == "cuda":
            print("Select CPU to generate subtitles without any CUDA libraries.")
        return 1

    if args.check_runtime:
        print(f"{args.device.upper()} runtime ready ({compute_type}).", flush=True)
        return 0

    try:
        source = local_model_path(args.model_dir) if args.model_dir else args.model
    except (OSError, ValueError) as error:
        print(error)
        return 1

    model = None
    model_error = None

    def get_model():
        nonlocal model, model_error
        if model_error is not None:
            raise model_error
        if model is None:
            try:
                model = load_model(source, args.device, compute_type, WhisperModel, local=args.model_dir is not None)
            except Exception as error:
                model_error = error
                raise
        return model

    root = args.path.resolve()
    if not root.exists():
        print(f"Path unavailable: {root}")
        return 1
    paths = [root] if root.is_file() else sorted(
        path for path in root.rglob("*") if path.suffix.lower() in VIDEO_EXTENSIONS and path.is_file()
    )
    if not paths:
        print("No supported video files found.")
        return 1

    created = skipped = no_cues = failed = 0
    for index, path in enumerate(paths, 1):
        def report(stage, completed=None, total=None, eta=None):
            print(PROGRESS_PREFIX + json.dumps({
                "stage": stage, "file": index, "files": len(paths),
                "completed": completed, "total": total, "eta": eta,
            }), flush=True)

        output = path.with_suffix(f".{args.target_language}.forced.srt")
        print(f"[{index}/{len(paths)}] {path}", flush=True)
        report("Checking video")
        try:
            if output.exists():
                raise FileExistsError(output)
            if process_video(path, output, args, get_model, report):
                created += 1
            else:
                no_cues += 1
        except FileExistsError:
            skipped += 1
            print(f"Skipped existing {output}.", flush=True)
        except Exception as error:
            failed += 1
            print(f"Failed: {error}", flush=True)
            if args.device == "cuda":
                print("Use Check runtime to validate GPU libraries, or try CPU if GPU inference fails.", flush=True)
    print(f"Completed: {created} created, {skipped} skipped, {no_cues} without cues, {failed} failed.")
    return int(failed > 0)


if __name__ == "__main__":
    sys.exit(main())
