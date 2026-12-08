# Forced Subtitle Generator

MediaForge checks short stretches of speech on the selected audio track and translates dialogue in other languages into one forced SRT. Choose the language you normally watch in under **Preferences** and select **Save preference** to make it the default. English is selected on a fresh installation. For example, with English selected, separate French, Italian and German lines on the same soundtrack produce English cues in `Cars 2.en.forced.srt`. English speech is omitted. The module works on a video or recursively on a folder, including Windows-accessible network shares.

## Setup

Use a 64-bit Python installation (Python 3.11 is a good starting point). In PowerShell, install the inference runtime into that Python environment:

```powershell
python -m pip install faster-whisper==1.2.1
```

In MediaForge, open **Forced Subtitle Generator**. Set **Python executable** to the same interpreter. The default is `python.exe` on PATH. It also accepts a full path to a virtual environment's `Scripts\python.exe`.

Choose a preset and select **Download selected model** to install it directly in MediaForge. No video or Python installation is needed for the download itself. Alternatively, **Generate forced SRT** downloads a missing preset automatically before starting the Python worker. Downloads show the current file, downloaded bytes and percentage, and can be cancelled with **Cancel**. Tiny, Base, Small, Medium, Large v2 and Large v3 are multilingual CTranslate2 Whisper models; downloads may use several GB of disk space. Medium remains the default.

After a model is downloaded, choose a video or folder and select **Generate forced SRT**. Try a single film first. CPU is the default. Inference runs on your machine, and media and audio stay local. Python and faster-whisper are still required for inference, as described above; installing a model does not install that runtime.

## Subtitle languages other than English

Whisper translates speech into English. For another subtitle language, MediaForge passes the English text through a local Argos Translate model. The Preferences section shows the setup commands for the selected language. Run them once in the same Python environment that MediaForge uses. For example, for French:

```powershell
python -m pip install argostranslate==1.11.0
argospm update
argospm install translate-en_fr
```

Initial package installation and sentence-splitting setup may need an internet connection. The audio and subtitle text are processed locally. With French selected, French dialogue is omitted, English speech is transcribed then translated, and other detected languages are translated via English. The resulting sidecar ends in `.fr.forced.srt`.

## Portable working folder and model downloads

The default folders are beside the actual EXE, regardless of the directory it is launched from:

```text
MediaForge.exe
MediaForge-Data/
  models/       downloaded, verified model folders
  work/         temporary subtitle work (removed after each run)
```

Use **Model download folder** or **Choose storage…** to change where models are stored, and **Open model storage** to open the selected folder. The EXE folder must be writable for temporary work. Keep the `MediaForge-Data` folder with the EXE when moving the application if you want the models available offline. A custom download-folder choice applies to the current window; it can also be selected again after reopening the tool.

MediaForge downloads model files directly from the matching public `Systran/faster-whisper-*` repository on Hugging Face. It pins every file to the same repository revision and verifies sizes and published SHA-256/Git blob checksums before installing the model. All model files, including available vocabulary and preprocessor configuration, are retained together. Existing model folders are never overwritten. Incomplete or cancelled transfers are not treated as installed models; retrying starts a fresh download. If an explicitly requested re-download finds a complete matching installation, it verifies and reuses it.

Completed presets are detected locally on later runs, without contacting Hugging Face. The subtitle worker is always given the downloaded folder in local-only/offline mode, so normal generation does not fall back to a hidden model download. Local corruption or missing model files can be addressed with **Download selected model** again. A fresh verified copy is installed without deleting the older folder. Download errors are shown in the log; if a firewall blocks Hugging Face or its model CDN, allow those hosts or choose a previously downloaded local model.

## Use your own model

Select a complete model folder with **Choose model…**, including models you already keep in the previous app-data location or elsewhere. The picker expects the folder containing `model.bin`, `config.json`, and `tokenizer.json`. Keep any vocabulary and preprocessor files from the same download alongside them. Clear the local model field to use the preset again. The download button selects the downloaded preset by clearing a local override when the download completes.

Use a **multilingual Whisper model in CTranslate2 (faster-whisper) format** that supports speech-to-English translation. A raw PyTorch, Safetensors or Whisper.cpp GGML/GGUF checkpoint needs a compatible CTranslate2 export. English-only and transcription-only models such as Whisper Turbo are unsuitable for this translation workflow. Local model selection uses the supplied files without downloading weights.

## NVIDIA hardware acceleration on Windows

**CPU** uses no CUDA Toolkit or NVIDIA libraries. The Media Integrity Checker's Windows hardware decoding uses Direct3D 11 Video Acceleration independently of the subtitle engine.

For **NVIDIA CUDA**, keep your current NVIDIA driver and Toolkit, if installed. The official CTranslate2 Windows wheel uses CUDA 12 cuBLAS libraries. Those libraries can be installed in the same Python environment as faster-whisper without installing a second Toolkit:

```powershell
python -m pip install ctranslate2==4.9.2 nvidia-cublas-cu12
```

This CTranslate2 version uses its own CUDA convolution for Whisper and does not require a separate cuDNN package. MediaForge checks for the NVIDIA Python package and can also use compatible DLLs from an installed Toolkit or PATH. Run the command with the interpreter configured in **Python executable**. The cuBLAS wheel is a substantial download, and MediaForge installs no packages automatically.

Select **NVIDIA CUDA**, then **Check runtime** to see the selected interpreter, installed package versions, detected Toolkit folders, driver and GPU information, and the loaded DLL path. The status below the buttons shows whether the selected runtime is ready. If a required library is missing, the log shows a PowerShell command for the exact Python executable in use. **Copy diagnostics** copies the latest runtime check for sharing, including environment paths and package versions. The check initializes cuBLAS on the GPU without downloading a Whisper model. GPU generation also runs the check before downloading a model. A model can still exceed the available VRAM, so check the generation log for model-specific errors or select **CPU** to run without GPU dependencies.

## Audio and output

- A single video shows a list of audio tracks with their embedded language tags, titles and available default or commentary flags. Untagged tracks show **Unknown language**. The displayed tags describe the soundtrack metadata and can differ from the languages spoken within it.
- **0 — Automatic** prefers a track tagged with the preferred subtitle language, prioritizing regular dialogue over commentary and then the default flag. If no tag matches, it uses the only audio track or a single non-commentary default track. Select a track explicitly for ambiguous files. For a folder, `0` makes this decision separately for each video. A number selects that 1-based audio track for every video in the folder.
- The first pass identifies the language of each short speech segment independently. The second pass translates confident speech in other languages, keeps the original timestamps, and merges the results into one ordered SRT.
- The progress display shows the current video out of the batch, the active stage, and the percentage and estimated time remaining for stages with measurable progress. The estimate updates as work finishes and varies with the audio and model speed.
- Existing sidecars with the exact output name are skipped, and videos are opened read-only. A video with no usable forced cues gets no new sidecar. The log reports the scan results and any errors. The destination folder must be writable.
- Temporary decoded audio uses about 230 MB of local disk per hour of video. Cancel stops the current worker and keeps completed SRTs.
- Subtitle playback and automatic selection depend on your player. Sidecar filenames include the selected language code and the forced tag.

## Recover more dialogue

**Extra recovery passes** defaults to two. Choose zero to three extra scans. Recovery varies speech sensitivity, padding and overlapping window lengths, so quiet dialogue and short language switches have more chances to be recognised. It filters uncertain model output and removes overlapping duplicates. Extra passes take longer. The log reports how many cues came from references, the initial scan and recovery.

Enter optional language hints such as `de, it` when you expect German and Italian on an English track. Hints lower the acceptance threshold for those languages when Whisper detects them. Speech already in the output language is still skipped.

Under **Translation models by spoken language**, enter one assignment per line, such as `de=large-v3` and `it=large-v2`, or point a language at a compatible local folder, such as `de=C:\Models\German`. Missing presets download automatically. The main model detects speech languages, and MediaForge groups translation work by assigned model and unloads the previous model before switching. The built-in presets are multilingual. A custom model must support Whisper speech translation and use the CTranslate2 format.

MediaForge also reads embedded forced text subtitle tracks tagged for your output language. In **Optional subtitle sources**, you can choose a timed forced SRT in the output language for an individual video. Check that its timing matches your copy. To revisit a video with an existing forced SRT, enable **Save an enhanced copy if a forced SRT already exists**. MediaForge writes a separate file such as `Film.enhanced.en.forced.srt` and preserves the previous SRT.

## OpenSubtitles lookup

Open online lookup in **Optional subtitle sources** and enter an [OpenSubtitles.com API key](https://www.opensubtitles.com/en/consumers). The app uses the key for this session, or reads `OPENSUBTITLES_API_KEY` from the environment. The provider applies its anonymous download quota. Online lookup sends a video fingerprint and title IDs when applicable. Your filenames, paths and media stay on your computer.

If a forced subtitle matches the exact video fingerprint, MediaForge merges those cues automatically. If there is no usable exact match, it can look up title matches using a filename tag such as `{tmdb-603}`, `[tmdbid=603]` or `tt0133093`. For a single video you can enter a numeric TMDB ID or an IMDb ID beginning with `tt`. With series IDs in filenames, use `S01E02` naming to identify the episode. A manually entered ID should identify the movie or episode directly. Title-only matches are listed in the log. After checking the timing, you can use one as the timed SRT reference.

## Review the result

Language detection works best on clear phrases. Brief lines, speech mixed with music, overlapping voices and language changes within one short segment can be missed or misidentified. Whisper supports many languages, with varying quality. Review the generated cues before relying on them. This tool infers foreign dialogue from the soundtrack. It cannot recover the editorial choices of an official forced track, such as dialogue deliberately left untranslated, or read signs and other on-screen text.
