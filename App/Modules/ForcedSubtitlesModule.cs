using MediaForge.Tooling;
using System.Windows;

namespace SimilarVideoFinder.App.Modules;

public sealed class ForcedSubtitlesModule : IToolModule
{
    public string Id => "forced-subtitles";
    public string Name => "Forced Subtitle Generator";
    public string Description => "Translate dialogue spoken in other languages into a forced SRT in your preferred language.";
    public string Category => "Subtitles";
    public Window CreateWindow(ToolContext context) => new Subtitles.ForcedSubtitlesWindow(context);
}
