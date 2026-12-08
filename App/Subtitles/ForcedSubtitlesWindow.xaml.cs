using MediaForge.Tooling;
using MediaForge.SubtitleModels;
using Microsoft.Win32;
using System.ComponentModel;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Net.Http;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace SimilarVideoFinder.App.Subtitles;

public partial class ForcedSubtitlesWindow : Window
{
    private readonly ToolContext context;
    private CancellationTokenSource? cancellation;
    private bool closeAfterRun;
    private int modelStatusRevision;
    private static readonly HttpClient ModelHttp = new() { Timeout = Timeout.InfiniteTimeSpan };
    private string ModelsDirectory => Path.GetFullPath(ModelStorageBox.Text.Trim().Trim('"'));
    private string SelectedPreset => (string)ModelBox.SelectedItem;

    public ForcedSubtitlesWindow(ToolContext context)
    {
        this.context = context;
        InitializeComponent();
        ModelBox.ItemsSource = WhisperModels.Presets;
        ModelBox.SelectedItem = "medium";
        LoadPreferences();
        ModelStorageBox.Text = WhisperModels.DefaultModelsDirectory(AppContext.BaseDirectory);
        RefreshModelStatus();
        Closing += OnClosing;
        if (context.Arguments.Contains("--suite-smoke"))
        {
            ShowInTaskbar = false;
            WindowStartupLocation = WindowStartupLocation.Manual;
            Left = -10000;
            Top = -10000;
        }
    }

    private void ModelSelection_Changed(object sender, SelectionChangedEventArgs e) => RefreshModelStatus();
    private void ModelStorage_Changed(object sender, TextChangedEventArgs e) => RefreshModelStatus();
    private async void RefreshModelStatus()
    {
        if (ModelStatusText == null || ModelStorageBox == null || ModelBox?.SelectedItem == null) return;
        int revision = ++modelStatusRevision;
        try
        {
            string root = ModelsDirectory, preset = SelectedPreset;
            var installed = await Task.Run(() => WhisperModels.FindInstalled(root, preset));
            if (revision == modelStatusRevision)
                ModelStatusText.Text = installed == null ? $"{preset} is not downloaded in this folder." : $"{preset} is ready for offline use.";
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        { if (revision == modelStatusRevision) ModelStatusText.Text = "Choose a writable model download folder. " + ex.Message; }
    }

    private void BrowseStorage_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFolderDialog { Title = "Choose where downloaded Whisper models are stored" };
        if (dialog.ShowDialog(this) == true) ModelStorageBox.Text = dialog.FolderName;
    }

    private Progress<ModelDownloadProgress> DownloadUpdates() => new(p =>
    {
        WorkProgress.Visibility = Visibility.Visible;
        WorkProgressText.Visibility = Visibility.Visible;
        WorkProgress.IsIndeterminate = p.Percent == null;
        WorkProgress.Value = p.Percent ?? 0;
        string size = p.TotalBytes > 0 ? $" — {p.ReceivedBytes / 1048576d:N1} / {p.TotalBytes / 1048576d:N1} MiB ({p.Percent:N0}%)" : "";
        WorkProgressText.Text = p.Stage + ": " + p.File + size;
        StatusText.Text = p.Stage + "…";
    });

    private async Task<string> EnsurePresetAsync(bool checkServer, CancellationToken token, string? overridePreset = null)
    {
        string preset = overridePreset ?? SelectedPreset, root = ModelsDirectory;
        var installed = await Task.Run(() => WhisperModels.FindInstalled(root, preset), token);
        if (!checkServer && installed != null) { AppendLog($"Using downloaded {preset}: {installed.Directory}"); return installed.Directory; }
        AppendLog($"Downloading {preset} into {root}. Media files are not uploaded.");
        var updates = DownloadUpdates();
        var model = await Task.Run(() => new WhisperModelDownloader(ModelHttp).DownloadAsync(preset, root, updates, token), token);
        AppendLog($"Model verified and ready: {model.Directory}");
        return model.Directory;
    }

    private void SetBusy(bool busy)
    {
        OptionsPanel.IsEnabled = !busy; StartButton.IsEnabled = !busy && audioProbe == null; CancelButton.IsEnabled = busy;
        if (!busy) WorkProgress.IsIndeterminate = false;
        if (busy) { WorkProgress.Visibility = Visibility.Collapsed; WorkProgressText.Visibility = Visibility.Collapsed; }
    }

    private async void DownloadModel_Click(object sender, RoutedEventArgs e)
    {
        if (cancellation != null) return;
        using var run = new CancellationTokenSource(); cancellation = run;
        SetBusy(true); LogBox.Clear();
        try
        {
            string directory = await EnsurePresetAsync(true, run.Token);
            run.Token.ThrowIfCancellationRequested();
            LocalModelBox.Clear();
            StatusText.Text = $"{SelectedPreset} is downloaded and ready. Select a video to generate subtitles.";
            ModelStatusText.Text = directory;
        }
        catch (OperationCanceledException) { StatusText.Text = "Model download cancelled. Previously installed models were kept."; }
        catch (Exception ex) { StatusText.Text = "Unable to download the model. See the log and retry."; AppendLog(ex.Message); }
        finally { cancellation = null; SetBusy(false); RefreshModelStatus(); if (closeAfterRun) Close(); }
    }

    private void BrowseVideo_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFileDialog
        {
            Filter = "Video files|*.mkv;*.mp4;*.m4v;*.avi;*.mov;*.wmv;*.ts;*.m2ts;*.webm;*.mpg;*.mpeg|All files|*.*"
        };
        if (dialog.ShowDialog(this) == true) InputBox.Text = dialog.FileName;
    }

    private void BrowseFolder_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFolderDialog();
        if (dialog.ShowDialog(this) == true) InputBox.Text = dialog.FolderName;
    }

    private void BrowseModel_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            Directory.CreateDirectory(ModelsDirectory);
            var dialog = new OpenFolderDialog
            {
                Title = "Choose a CTranslate2 Whisper model folder",
                InitialDirectory = Directory.Exists(LocalModelBox.Text) ? LocalModelBox.Text : ModelsDirectory
            };
            if (dialog.ShowDialog(this) == true) LocalModelBox.Text = dialog.FolderName;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            StatusText.Text = ex.Message;
        }
    }

    private void OpenModels_Click(object sender, RoutedEventArgs e)
    {
        try
        {
            Directory.CreateDirectory(ModelsDirectory);
            Process.Start(new ProcessStartInfo(ModelsDirectory) { UseShellExecute = true })?.Dispose();
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or Win32Exception)
        {
            StatusText.Text = ex.Message;
        }
    }

    private const string RuntimeHelp = "Check the selected device and Python environment before generating subtitles.";
    private StringBuilder? runtimeReport;

    private void RuntimeSettings_Changed(object sender, RoutedEventArgs e)
    {
        runtimeReport = null;
        if (CopyDiagnosticsButton != null) CopyDiagnosticsButton.IsEnabled = false;
        if (RuntimeStatusText != null) RuntimeStatusText.Text = RuntimeHelp;
    }

    private void CopyDiagnostics_Click(object sender, RoutedEventArgs e)
    {
        if (runtimeReport == null) return;
        try
        {
            Clipboard.SetText(runtimeReport.ToString());
            StatusText.Text = "Runtime diagnostics copied.";
        }
        catch (System.Runtime.InteropServices.ExternalException)
        {
            StatusText.Text = "Clipboard unavailable. Select and copy the runtime details from the log.";
        }
    }

    private string SelectedDevice => DeviceBox.SelectedIndex == 1 ? "cuda" : "cpu";

    private async void CheckRuntime_Click(object sender, RoutedEventArgs e) => await RunSubtitleWorkerAsync(checkOnly: true);

    private async void Start_Click(object sender, RoutedEventArgs e) => await RunSubtitleWorkerAsync(checkOnly: false);

    private void BrowseReference_Click(object sender, RoutedEventArgs e)
    {
        var dialog = new OpenFileDialog { Filter = "SubRip subtitles (*.srt)|*.srt" };
        if (dialog.ShowDialog(this) == true) ReferenceSrtBox.Text = dialog.FileName;
    }

    private async Task RunSubtitleWorkerAsync(bool checkOnly)
    {
        if (cancellation != null || (!checkOnly && audioProbe != null)) return;
        string input = InputBox.Text.Trim().Trim('"');
        string python = PythonBox.Text.Trim().Trim('"');
        int track = 0;
        if (python.Length == 0 || (!checkOnly && (input.Length == 0 || !TryGetAudioTrack(out track))))
        {
            StatusText.Text = checkOnly ? "Choose a Python executable." :
                "Choose a video or folder, a Python executable and a valid audio track number.";
            return;
        }

        bool online = !checkOnly && OnlineLookupBox.IsChecked == true;
        string titleId = online ? TitleIdBox.Text.Trim() : "";
        string apiKey = online ? SubtitleApiKeyBox.Password.Trim() : "";
        string referenceSrt = checkOnly ? "" : ReferenceSrtBox.Text.Trim().Trim('"');
        if (online && apiKey.Length == 0 &&
            string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable("OPENSUBTITLES_API_KEY")))
        {
            StatusText.Text = "Enter an OpenSubtitles API key or turn off online lookup.";
            return;
        }
        if (online && titleId.Length > 0 &&
            !System.Text.RegularExpressions.Regex.IsMatch(titleId, @"\A(?:[0-9]{1,10}|tt[0-9]{5,12})\z",
                System.Text.RegularExpressions.RegexOptions.IgnoreCase))
        {
            StatusText.Text = "Enter a numeric TMDB ID or an IMDb ID starting with tt.";
            return;
        }
        if ((titleId.Length > 0 || referenceSrt.Length > 0) && !File.Exists(input))
        {
            StatusText.Text = "A manual title ID or reference SRT requires a single video.";
            return;
        }
        if (referenceSrt.Length > 0 && !File.Exists(referenceSrt))
        {
            StatusText.Text = "Choose an accessible reference SRT.";
            return;
        }

        string localModel = LocalModelBox.Text.Trim().Trim('"');
        string device = SelectedDevice;
        string targetLanguage = SelectedLanguage.Code;
        string workDirectory = Path.Combine(WhisperModels.WorkDirectory(AppContext.BaseDirectory),
            "forced-subtitles-" + Guid.NewGuid().ToString("N"));
        using var run = new CancellationTokenSource();
        cancellation = run;
        SetBusy(true);
        LogBox.Clear();
        bool checkingRuntime = checkOnly || device == "cuda";
        if (checkingRuntime)
        {
            runtimeReport = new StringBuilder()
                .AppendLine($"MediaForge {Assembly.GetExecutingAssembly().GetName().Version?.ToString(3)} runtime diagnostics")
                .AppendLine($"Selected device: {(device == "cuda" ? "NVIDIA CUDA" : "CPU")}")
                .AppendLine($"Configured Python: {python}");
            CopyDiagnosticsButton.IsEnabled = false;
            RuntimeStatusText.Text = "Checking runtime…";
        }
        StatusText.Text = "Preparing subtitle tools…";
        try
        {
            Directory.CreateDirectory(workDirectory);
            string script = Path.Combine(workDirectory, "forced_subtitles.py");
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("Tools.forced_subtitles.py")
                ?? throw new IOException("The subtitle worker is missing."))
            using (var file = File.Create(script))
                resource.CopyTo(file);

            if (checkingRuntime)
            {
                StatusText.Text = device == "cuda" ? "Checking NVIDIA GPU runtime…" : "Checking CPU runtime…";
                int result = await RunWorkerAsync(python, script, ["--check-runtime", "--device", device], run.Token, runtimeReport);
                runtimeReport?.AppendLine($"Runtime check exit code: {result}");
                RuntimeStatusText.Text = result == 0
                    ? $"{(device == "cuda" ? "NVIDIA CUDA" : "CPU")} runtime ready."
                    : "Runtime check failed. See the log for the cause and setup instructions.";
                if (result != 0 || checkOnly)
                {
                    StatusText.Text = RuntimeStatusText.Text;
                    return;
                }
                checkingRuntime = false;
            }

            string[] hints = LanguageHintsBox.Text.Split([',', ' ', '\t'], StringSplitOptions.RemoveEmptyEntries);
            if (hints.Any(code => !IsLanguageCode(code)))
                throw new ArgumentException("Use two- or three-letter language codes, such as de, it or fr.");
            var modelRules = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            foreach (string line in LanguageModelsBox.Text.Split('\n', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries))
            {
                string[] parts = line.Split('=', 2, StringSplitOptions.TrimEntries);
                if (parts.Length != 2 || !IsLanguageCode(parts[0]) || parts[1].Length == 0 ||
                    !modelRules.TryAdd(parts[0].ToLowerInvariant(), parts[1].Trim('"')))
                    throw new ArgumentException("Enter one unique language model per line, such as de=large-v3.");
            }

            if (localModel.Length == 0) localModel = await EnsurePresetAsync(false, run.Token);
            var modelPaths = new Dictionary<string, string>(StringComparer.Ordinal);
            var downloadedPresets = new Dictionary<string, string>(StringComparer.Ordinal);
            if (LocalModelBox.Text.Trim().Length == 0) downloadedPresets.Add(SelectedPreset, localModel);
            foreach (var (language, selection) in modelRules)
            {
                string preset = selection.ToLowerInvariant();
                string directory;
                if (WhisperModels.Presets.Contains(preset))
                {
                    if (!downloadedPresets.TryGetValue(preset, out var installed))
                    {
                        installed = await EnsurePresetAsync(false, run.Token, preset);
                        downloadedPresets.Add(preset, installed);
                    }
                    directory = installed;
                }
                else
                {
                    directory = Path.GetFullPath(selection);
                    if (!Directory.Exists(directory))
                        throw new IOException($"The model folder for {language} does not exist: {directory}");
                }
                modelPaths.Add(language, directory);
            }
            if (!Directory.Exists(localModel)) throw new IOException("The selected local model folder does not exist.");
            var processor = await Task.Run(() => ToolBundle.Prepare(App.DataDirectory));
            run.Token.ThrowIfCancellationRequested();

            StatusText.Text = "Generating subtitles…";
            WorkProgress.Visibility = Visibility.Visible;
            WorkProgress.IsIndeterminate = true;
            WorkProgressText.Visibility = Visibility.Visible;
            WorkProgressText.Text = "Starting subtitle worker…";
            using (var resource = Assembly.GetExecutingAssembly().GetManifestResourceStream("Tools.subtitle_sources.py")
                ?? throw new IOException("The subtitle sources module is missing."))
            using (var file = File.Create(Path.Combine(workDirectory, "subtitle_sources.py")))
                resource.CopyTo(file);

            List<string> arguments = [
                Path.GetFullPath(input), "--ffmpeg", processor.FFmpegPath, "--ffprobe", processor.FFprobePath,
                "--work-dir", workDirectory, "--device", device, "--target-language", targetLanguage,
                "--audio-track", track.ToString(CultureInfo.InvariantCulture), "--model-dir", Path.GetFullPath(localModel)
            ];
            arguments.AddRange(["--recovery-passes", RecoveryPassesBox.SelectedIndex.ToString(CultureInfo.InvariantCulture)]);
            if (hints.Length > 0) arguments.AddRange(["--language-hints", string.Join(",", hints).ToLowerInvariant()]);
            foreach (var (language, directory) in modelPaths)
                arguments.AddRange(["--language-model", $"{language}={directory}"]);
            if (EnhancedCopyBox.IsChecked == true) arguments.Add("--enhanced-copy");
            if (online) arguments.Add("--online");
            if (titleId.Length > 0) arguments.AddRange(["--title-id", titleId]);
            if (referenceSrt.Length > 0) arguments.AddRange(["--reference-srt", Path.GetFullPath(referenceSrt)]);
            int exitCode = await RunWorkerAsync(python, script, arguments, run.Token, apiKey: apiKey);
            StatusText.Text = exitCode == 0 ? "Finished. See the log for results." : "Finished with errors. See the log for details.";
        }
        catch (OperationCanceledException)
        {
            if (checkingRuntime)
            {
                RuntimeStatusText.Text = "Runtime check cancelled.";
                runtimeReport?.AppendLine(RuntimeStatusText.Text);
            }
            StatusText.Text = checkOnly ? "Runtime check cancelled." : "Cancelled. Completed SRTs were kept.";
        }
        catch (Exception ex)
        {
            StatusText.Text = checkOnly ? "Unable to run the runtime check." : "Unable to run the subtitle generator.";
            if (checkingRuntime) RuntimeStatusText.Text = "Runtime check could not start. See the log for details.";
            if (ex is Win32Exception)
            {
                const string advice = "Check the Python executable setting. If a Windows Store alias cannot start, choose the full path to a working Python installation.";
                if (checkingRuntime) runtimeReport?.AppendLine(advice);
                AppendLog(advice);
            }
            if (checkingRuntime) runtimeReport?.AppendLine(ex.Message);
            AppendLog(ex.Message);
        }
        finally
        {
            WorkProgress.Visibility = Visibility.Collapsed;
            WorkProgressText.Visibility = Visibility.Collapsed;
            try { if (Directory.Exists(workDirectory)) Directory.Delete(workDirectory, recursive: true); }
            catch (IOException ex) { AppendLog(ex.Message); }
            catch (UnauthorizedAccessException ex) { AppendLog(ex.Message); }
            cancellation = null;
            SetBusy(false); RefreshModelStatus();
            CopyDiagnosticsButton.IsEnabled = runtimeReport != null;
            if (closeAfterRun) Close();
        }
    }

    private async Task<int> RunWorkerAsync(string python, string script, IReadOnlyList<string> args, CancellationToken token, StringBuilder? diagnostics = null, string apiKey = "")
    {
        token.ThrowIfCancellationRequested();
        var start = new ProcessStartInfo(python)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = Path.GetDirectoryName(script)!
        };
        foreach (string argument in new[] { "-X", "utf8", "-u", script })
            start.ArgumentList.Add(argument);
        foreach (string argument in args)
            start.ArgumentList.Add(argument);
        start.Environment["HF_HUB_OFFLINE"] = "1";
        start.Environment["TRANSFORMERS_OFFLINE"] = "1";
        if (apiKey.Length > 0) start.Environment["OPENSUBTITLES_API_KEY"] = apiKey;

        using var process = Process.Start(start) ?? throw new IOException("Unable to start Python.");
        using var registration = token.Register(() =>
        {
            try { process.Kill(entireProcessTree: true); }
            catch (InvalidOperationException) { }
            catch (Win32Exception) { }
        });
        var stderr = process.StandardError.ReadToEndAsync();
        while (await process.StandardOutput.ReadLineAsync() is string line)
        {
            diagnostics?.AppendLine(line);
            if (!TryShowWorkerProgress(line)) AppendLog(line);
        }
        await process.WaitForExitAsync();
        string error = await stderr;
        if (!string.IsNullOrWhiteSpace(error))
        {
            diagnostics?.AppendLine(error.Trim());
            AppendLog(error.Trim());
        }
        token.ThrowIfCancellationRequested();
        return process.ExitCode;
    }

    private static bool IsLanguageCode(string code) => code.Length is 2 or 3 && code.All(char.IsAsciiLetter);

    private bool TryGetAudioTrack(out int track)
    {
        if (AudioTracksBox.SelectedValue is int selected)
        {
            track = selected;
            return true;
        }
        return int.TryParse(TrackBox.Text, NumberStyles.None, CultureInfo.InvariantCulture, out track);
    }

    private bool TryShowWorkerProgress(string line)
    {
        const string prefix = "MEDIAFORGE_PROGRESS ";
        if (!line.StartsWith(prefix, StringComparison.Ordinal)) return false;
        try
        {
            using var json = JsonDocument.Parse(line[prefix.Length..]);
            var item = json.RootElement;
            string message = $"Video {item.GetProperty("file").GetInt32()} of {item.GetProperty("files").GetInt32()} · {item.GetProperty("stage").GetString()}";
            var total = item.GetProperty("total");
            bool measurable = total.ValueKind == JsonValueKind.Number && total.GetInt32() > 0;
            WorkProgress.IsIndeterminate = !measurable;
            if (measurable)
            {
                int count = total.GetInt32();
                int complete = item.GetProperty("completed").GetInt32();
                double percent = complete * 100d / count;
                WorkProgress.Value = percent;
                message += $" · {complete:N0}/{count:N0} ({percent:N0}%)";
                var eta = item.GetProperty("eta");
                if (eta.ValueKind == JsonValueKind.Number && complete < count)
                {
                    var remaining = TimeSpan.FromSeconds(Math.Clamp(Math.Ceiling(eta.GetDouble()), 0, 365 * 86400));
                    string duration = remaining.TotalHours >= 1
                        ? $"{(int)remaining.TotalHours}h {remaining.Minutes:D2}m"
                        : $"{remaining.Minutes}m {remaining.Seconds:D2}s";
                    message += $" · About {duration} left in this stage";
                }
            }
            WorkProgressText.Text = message;
            return true;
        }
        catch (JsonException) { return false; }
        catch (InvalidOperationException) { return false; }
        catch (KeyNotFoundException) { return false; }
        catch (FormatException) { return false; }
    }

    private void AppendLog(string line)
    {
        LogBox.AppendText(line + Environment.NewLine);
        LogBox.ScrollToEnd();
    }

    private void Cancel_Click(object sender, RoutedEventArgs e)
    {
        CancelButton.IsEnabled = false;
        cancellation?.Cancel();
    }

    private void OnClosing(object? sender, CancelEventArgs e)
    {
        audioProbe?.Cancel();
        if (cancellation == null) return;
        e.Cancel = true;
        closeAfterRun = true;
        cancellation.Cancel();
    }
}
