using MediaForge.Tooling;
using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Threading;

namespace SimilarVideoFinder.App.Shell;

internal static class SuiteSmoke
{
    private sealed class FixtureTool : IToolModule
    {
        public string Id { get; init; } = "fixture";
        public string Name => "Fixture";
        public string Description => "Test module";
        public string Category => "Tests";
        public bool Fail { get; set; }
        public ToolContext? Context { get; private set; }
        public Window CreateWindow(ToolContext context)
        {
            Context = context;
            if (Fail) throw new InvalidOperationException("Expected fixture failure");
            return new Window { Width = 200, Height = 100, ShowInTaskbar = false, WindowStartupLocation = WindowStartupLocation.Manual, Left = -10000, Top = -10000 };
        }
    }

    public static async void Run(SuiteWindow shell, ToolRegistry registry)
    {
        var checks = new List<string>();
        void Check(bool condition, string label)
        {
            if (!condition) throw new InvalidOperationException(label);
            checks.Add(label);
        }
        try
        {
            await shell.Dispatcher.InvokeAsync(() => { }, DispatcherPriority.ApplicationIdle);
            Check(registry.Modules.Count == 3 && registry.Find("DUPLICATE-FINDER") != null && registry.Find("media-integrity") != null && registry.Find("forced-subtitles") != null, "Built-in registration and case-insensitive lookup");
            foreach (string id in new[] { "", "../escape", "with space" })
            {
                bool rejected = false;
                try { _ = new ToolRegistry([new FixtureTool { Id = id }]); } catch (ArgumentException) { rejected = true; }
                Check(rejected, "Reject invalid ID: " + id);
            }
            bool duplicateRejected = false;
            try { _ = new ToolRegistry([new FixtureTool(), new FixtureTool { Id = "FIXTURE" }]); } catch (ArgumentException) { duplicateRejected = true; }
            Check(duplicateRejected, "Reject duplicate module IDs");

            var search = (TextBox)shell.FindName("SearchBox");
            var cards = (ItemsControl)shell.FindName("ToolCards");
            search.Text = "does-not-exist";
            Check(cards.Items.Count == 0, "Tool search excludes unrelated tools");
            search.Text = "library";
            Check(cards.Items.Count == 1, "Tool search matches categories");
            search.Text = "";
            foreach (bool dark in new[] { false, true })
            {
                ThemeManager.Apply(dark); ((CheckBox)shell.FindName("DarkModeToggle")).IsChecked = dark; shell.UpdateLayout();
                var content = (FrameworkElement)shell.Content;
                var bitmap = new RenderTargetBitmap((int)content.ActualWidth, (int)content.ActualHeight, 96, 96, PixelFormats.Pbgra32);
                bitmap.Render(content);
                var encoder = new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(bitmap));
                using var file = File.Create(Path.Combine(App.DataDirectory, dark ? "suite-dark.png" : "suite-light.png")); encoder.Save(file);
            }
            ThemeManager.Apply(App.DarkMode);
            var subtitles = shell.OpenTool("forced-subtitles");
            Check(subtitles.FindName("StartButton") is Button { IsEnabled: true }, "Forced Subtitle Generator opens from the launcher");
            Check(subtitles.FindName("LocalModelBox") is TextBox && subtitles.FindName("DeviceBox") is ComboBox,
                "Forced Subtitle Generator exposes local model and device selection");
            Check(subtitles.FindName("DownloadModelButton") is Button { IsEnabled: true }
                && subtitles.FindName("ModelStorageBox") is TextBox storage
                && storage.Text == MediaForge.SubtitleModels.WhisperModels.DefaultModelsDirectory(AppContext.BaseDirectory),
                "Subtitle model download controls use portable storage beside the executable");
            Check(subtitles.FindName("CheckRuntimeButton") is Button { IsEnabled: true }
                && subtitles.FindName("CopyDiagnosticsButton") is Button { IsEnabled: false },
                "Subtitle diagnostics are available before opening a video, with copying enabled after a check");
            Check(subtitles.FindName("RecoveryPassesBox") is ComboBox { SelectedIndex: 2 }
                && subtitles.FindName("LanguageModelsBox") is TextBox
                && subtitles.FindName("OnlineLookupBox") is CheckBox { IsChecked: false },
                "Subtitle recovery passes, model assignments and opt-in online lookup are available");
            var language = (ComboBox)subtitles.FindName("LanguageBox");
            var previousLanguage = language.SelectedValue;
            var alternateLanguage = Equals(previousLanguage, "fr") ? "de" : "fr";
            language.SelectedValue = alternateLanguage;
            ((Button)subtitles.FindName("SavePreferencesButton")).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            subtitles.Close();
            subtitles = shell.OpenTool("forced-subtitles");
            language = (ComboBox)subtitles.FindName("LanguageBox");
            Check(Equals(language.SelectedValue, alternateLanguage), "Preferred subtitle language persists after reopening");
            language.SelectedValue = previousLanguage;
            ((Button)subtitles.FindName("SavePreferencesButton")).RaiseEvent(new RoutedEventArgs(Button.ClickEvent));
            foreach (bool dark in new[] { false, true })
            {
                ThemeManager.Apply(dark); subtitles.UpdateLayout();
                var content = (FrameworkElement)subtitles.Content;
                var picture = new RenderTargetBitmap((int)content.ActualWidth, (int)content.ActualHeight, 96, 96, PixelFormats.Pbgra32); picture.Render(content);
                var encoder = new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(picture));
                using var file = File.Create(Path.Combine(App.DataDirectory, dark ? "subtitle-models-dark.png" : "subtitle-models-light.png")); encoder.Save(file);
            }
            ThemeManager.Apply(App.DarkMode);
            subtitles.Close();
            var checker = shell.OpenTool("media-integrity");
            Check(ReferenceEquals(checker, shell.OpenTool("MEDIA-INTEGRITY")), "Integrity Checker reuses its open window");
            var checkerStart = (Button)checker.FindName("StartButton");
            for (int i = 0; i < 150 && !checkerStart.IsEnabled; i++) await Task.Delay(200);
            Check(checkerStart.IsEnabled, "Integrity Checker initialises bundled tools");
            Check(await ((Integrity.IntegrityWindow)checker).RunSmokeAsync(), "Integrity Checker scans, filters, shows diagnostics and exports results through the UI");
            foreach (bool dark in new[] { false, true })
            {
                ThemeManager.Apply(dark); checker.UpdateLayout();
                var content = (FrameworkElement)checker.Content;
                var image = new RenderTargetBitmap((int)content.ActualWidth, (int)content.ActualHeight, 96, 96, PixelFormats.Pbgra32); image.Render(content);
                var encoder = new PngBitmapEncoder(); encoder.Frames.Add(BitmapFrame.Create(image));
                using var file = File.Create(Path.Combine(App.DataDirectory, dark ? "integrity-dark.png" : "integrity-light.png")); encoder.Save(file);
            }
            ThemeManager.Apply(App.DarkMode);
            checker.Close();
            var window = shell.OpenTool("duplicate-finder");
            Check(ReferenceEquals(window, shell.OpenTool("DUPLICATE-FINDER")), "Opening a running tool reuses its window");
            window.WindowState = WindowState.Minimized;
            shell.OpenTool("duplicate-finder");
            Check(window.WindowState == WindowState.Normal, "Reopening restores a minimised window");
            var scanButton = (Button)window.FindName("ScanButton");
            for (int i = 0; i < 150 && !scanButton.IsEnabled; i++) await Task.Delay(200);
            Check(scanButton.IsEnabled, "Duplicate Finder initialises through launcher with bundled media tools");
            window.Close();
            var reopened = shell.OpenTool("duplicate-finder");
            Check(!ReferenceEquals(window, reopened), "Closed tools can be opened again");
            var reopenedScan = (Button)reopened.FindName("ScanButton");
            for (int i = 0; i < 150 && !reopenedScan.IsEnabled; i++) await Task.Delay(200);
            Check(reopenedScan.IsEnabled, "Reopened tool initialises successfully");
            reopened.Close();

            var fixture = new FixtureTool { Fail = true };
            var fixtureShell = new SuiteWindow(new([fixture]), ["--suite-smoke"]);
            fixtureShell.Show();
            bool failed = false;
            try { fixtureShell.OpenTool("fixture"); } catch (InvalidOperationException) { failed = true; }
            Check(failed, "Failed module creation is reported");
            fixture.Fail = false;
            var fixtureWindow = fixtureShell.OpenTool("fixture");
            Check(fixtureWindow.IsVisible, "Module creation can be retried after failure");
            Check(fixture.Context?.DataDirectory == Path.Combine(App.DataDirectory, "modules", "fixture"), "New tools receive isolated data directories");
            fixtureWindow.Close(); fixtureShell.Close();
            File.WriteAllText(Path.Combine(App.DataDirectory, "suite-smoke.json"), JsonSerializer.Serialize(new { Success = true, Checks = checks }, new JsonSerializerOptions { WriteIndented = true }));
            Application.Current.Shutdown(0);
        }
        catch (Exception ex)
        {
            File.WriteAllText(Path.Combine(App.DataDirectory, "suite-smoke.json"), JsonSerializer.Serialize(new { Success = false, Checks = checks, Error = ex.ToString() }, new JsonSerializerOptions { WriteIndented = true }));
            Application.Current.Shutdown(1);
        }
    }
}
