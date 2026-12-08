using SimilarVideoFinder.Core;
using System.ComponentModel;
using System.Globalization;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace SimilarVideoFinder.App.Subtitles;

public partial class ForcedSubtitlesWindow
{
    private sealed record SubtitleLanguage(string Code, string Name);
    private sealed record AudioTrackOption(int Number, string Label);

    private static readonly SubtitleLanguage[] Languages = [
        new("ar", "Arabic"), new("zh", "Chinese"), new("cs", "Czech"), new("da", "Danish"),
        new("nl", "Dutch"), new("en", "English"), new("fi", "Finnish"), new("fr", "French"),
        new("de", "German"), new("el", "Greek"), new("he", "Hebrew"), new("hi", "Hindi"),
        new("hu", "Hungarian"), new("id", "Indonesian"), new("it", "Italian"), new("ja", "Japanese"),
        new("ko", "Korean"), new("pl", "Polish"), new("pt", "Portuguese"), new("ro", "Romanian"),
        new("ru", "Russian"), new("es", "Spanish"), new("sv", "Swedish"), new("th", "Thai"),
        new("tr", "Turkish"), new("uk", "Ukrainian"), new("vi", "Vietnamese")
    ];

    private static readonly Dictionary<string, string> LegacyLanguageCodes = new(StringComparer.OrdinalIgnoreCase)
    {
        ["alb"] = "sq", ["arm"] = "hy", ["baq"] = "eu", ["bur"] = "my", ["chi"] = "zh",
        ["cmn"] = "zh", ["cze"] = "cs", ["dut"] = "nl", ["fre"] = "fr", ["geo"] = "ka",
        ["ger"] = "de", ["gre"] = "el", ["ice"] = "is", ["mac"] = "mk", ["mao"] = "mi",
        ["may"] = "ms", ["per"] = "fa", ["rum"] = "ro", ["slo"] = "sk", ["tib"] = "bo",
        ["wel"] = "cy"
    };

    private CancellationTokenSource? audioProbe;
    private string savedLanguage = "en";
    private string PreferencesPath => Path.Combine(context.DataDirectory, "subtitle-language.txt");
    private SubtitleLanguage SelectedLanguage => (SubtitleLanguage)LanguageBox.SelectedItem;

    private void LoadPreferences()
    {
        string? warning = null;
        try
        {
            if (File.Exists(PreferencesPath))
            {
                string code = File.ReadAllText(PreferencesPath).Trim();
                savedLanguage = Languages.FirstOrDefault(language => language.Code == code)?.Code ?? "en";
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            warning = "Could not read the saved language. English is selected.";
        }

        LanguageBox.ItemsSource = Languages;
        LanguageBox.SelectedValue = savedLanguage;
        if (warning != null) ShowPreferenceStatus(warning);
    }

    private void Language_Changed(object sender, SelectionChangedEventArgs e)
    {
        if (LanguageBox.SelectedItem is not SubtitleLanguage language) return;
        string code = language.Code;
        LanguageText.Text = $"Dialogue already in {language.Name} is skipped. Output filename ends in .{code}.forced.srt.";
        TranslationSetupBox.Visibility = code == "en" ? Visibility.Collapsed : Visibility.Visible;
        if (code != "en")
        {
            LanguageText.Text += " Run this one-time setup in the selected Python environment.";
            TranslationSetupBox.Text = $"python -m pip install argostranslate==1.11.0\nargospm update\nargospm install translate-en_{code}";
        }
        SavePreferencesButton.IsEnabled = code != savedLanguage;
        PreferencesStatus.Visibility = Visibility.Collapsed;
    }

    private void SavePreferences_Click(object sender, RoutedEventArgs e)
    {
        string temporary = PreferencesPath + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            string code = SelectedLanguage.Code;
            File.WriteAllText(temporary, code);
            File.Move(temporary, PreferencesPath, overwrite: true);
            savedLanguage = code;
            SavePreferencesButton.IsEnabled = false;
            ShowPreferenceStatus($"Saved {SelectedLanguage.Name} as the default subtitle language.");
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        {
            ShowPreferenceStatus("Could not save the preference. " + ex.Message);
        }
        finally
        {
            try { File.Delete(temporary); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
    }

    private void ShowPreferenceStatus(string message)
    {
        PreferencesStatus.Text = message;
        PreferencesStatus.Visibility = Visibility.Visible;
    }

    private async void Input_Changed(object sender, TextChangedEventArgs e)
    {
        if (StartButton == null) return;
        audioProbe?.Cancel();
        AudioTracksBox.ItemsSource = null;
        AudioTracksBox.Visibility = Visibility.Collapsed;
        TrackBox.Visibility = Visibility.Visible;
        string input = InputBox.Text.Trim().Trim('"');
        if (input.Length == 0)
        {
            audioProbe = null;
            StartButton.IsEnabled = cancellation == null;
            AudioTracksText.Text = "Choose a video to see its audio tracks. Enter 0 for automatic selection.";
            return;
        }

        using var probe = new CancellationTokenSource();
        audioProbe = probe;
        StartButton.IsEnabled = false;
        AudioTracksText.Text = "Checking for audio tracks…";
        try
        {
            await Task.Delay(250, probe.Token);
            string path = Path.GetFullPath(input);
            var kind = await Task.Run(() => (File: File.Exists(path), Folder: Directory.Exists(path)), probe.Token);
            probe.Token.ThrowIfCancellationRequested();
            if (!kind.File)
            {
                AudioTracksText.Text = kind.Folder
                    ? "For a folder, enter 0 for automatic selection or a track number to use for every video."
                    : "Choose an accessible video or folder.";
                return;
            }

            var processor = await Task.Run(() => ToolBundle.Prepare(App.DataDirectory), probe.Token);
            probe.Token.ThrowIfCancellationRequested();
            var tracks = await processor.ProbeAudioTracksAsync(path, probe.Token);
            probe.Token.ThrowIfCancellationRequested();
            if (tracks.Count == 0)
            {
                AudioTracksText.Text = "This video has no audio tracks.";
                return;
            }

            List<AudioTrackOption> choices = [new(0, "0 — Automatic")];
            for (int i = 0; i < tracks.Count; i++)
                choices.Add(new(i + 1, TrackLabel(i + 1, tracks[i])));
            AudioTracksBox.ItemsSource = choices;
            AudioTracksBox.SelectedIndex = 0;
            AudioTracksBox.Visibility = Visibility.Visible;
            TrackBox.Visibility = Visibility.Collapsed;
            AudioTracksText.Text = "Languages are shown as tagged in the video. Automatic prefers a track tagged with your chosen subtitle language.";
        }
        catch (OperationCanceledException) when (probe.IsCancellationRequested) { }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or Win32Exception or
                                   ArgumentException or NotSupportedException or JsonException or TimeoutException)
        {
            if (!probe.IsCancellationRequested)
                AudioTracksText.Text = $"Could not list audio tracks. Enter 0 or a track number. {ex.Message}";
        }
        finally
        {
            if (ReferenceEquals(audioProbe, probe))
            {
                audioProbe = null;
                StartButton.IsEnabled = cancellation == null;
            }
        }
    }

    private static string TrackLabel(int number, MediaTrack track)
    {
        string tag = track.Language.Trim();
        string code = tag.Replace('_', '-').Split('-')[0];
        string language;
        if (code.Length == 0 || code.Equals("und", StringComparison.OrdinalIgnoreCase))
        {
            language = "Unknown language";
        }
        else
        {
            string lookup = LegacyLanguageCodes.GetValueOrDefault(code, code);
            var culture = CultureInfo.GetCultures(CultureTypes.NeutralCultures).FirstOrDefault(candidate =>
                candidate.Name.Equals(lookup, StringComparison.OrdinalIgnoreCase) ||
                candidate.ThreeLetterISOLanguageName.Equals(lookup, StringComparison.OrdinalIgnoreCase));
            language = culture == null ? tag : $"{culture.EnglishName} ({tag})";
        }

        List<string> parts = [$"{number} — {language}"];
        if (!string.IsNullOrWhiteSpace(track.Title)) parts.Add(track.Title);
        if (track.Default) parts.Add("Default");
        if (track.IsCommentary) parts.Add("Commentary");
        return string.Join(" · ", parts);
    }
}
