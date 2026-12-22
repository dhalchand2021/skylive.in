global using System;
global using System.Collections.Generic;
global using System.Linq;
global using System.Diagnostics;
global using System.IO;
global using System.Threading;
global using System.Threading.Tasks;
global using System.Windows;
global using System.Windows.Controls;
global using System.Windows.Media;
global using System.Windows.Input;
global using System.Text;
global using System.Text.Json;
global using static Freefall.UI;

using System.Security.Cryptography;
using System.Text.Json.Serialization;

namespace Freefall;

record Agent(string Name, string Vendor, string Model, string Key, string Detail)
{
    public static readonly Agent[] All = [
        new("Demo", "fake", "demo", "", "Practice on a simulated screen. No account needed."),
        new("ChatGPT plan", "chatgpt", "default", "", "Use your ChatGPT plan through Codex."),
        new("Local", "ollama", "qwen3-vl:4b-instruct", "", "Use a vision model running in Ollama on this PC."),
        new("OpenRouter", "openrouter", "anthropic/claude-haiku-5.5", "OPENROUTER_API_KEY", "Choose a model through OpenRouter."),
        new("OpenAI", "openai", "gpt-6-luna", "OPENAI_API_KEY", "Use an OpenAI API key for planning or speech."),
        new("Anthropic", "anthropic", "claude-haiku-5-5", "ANTHROPIC_API_KEY", "Plan with Claude."),
        new("Gemini", "gemini", "gemini-3.1-flash-lite", "GEMINI_API_KEY", "Use Google AI Studio for planning or Live."),
        new("DeepSeek", "deepseek", "deepseek-flash", "DEEPSEEK_API_KEY", "Use a DeepSeek API key.")
    ];
}

sealed class Step
{
    public string Id { get; set; } = "";
    public string Label { get; set; } = "";
    public bool? Ok { get; set; }
    public double?[] Times { get; set; } = new double?[6];
    public double Total => Times.Sum(x => x ?? 0);
}

sealed class Entry
{
    public string Title { get; set; } = "";
    public string Model { get; set; } = "";
    public string Mode { get; set; } = "";
    public string Reply { get; set; } = "";
    public DateTime Start { get; set; } = DateTime.Now;
    public List<Step> Steps { get; set; } = [];
    public double Seconds { get; set; }
    public string Status { get; set; } = "Starting";
    [JsonIgnore] public bool SessionOnly { get; set; }
    [JsonIgnore] public string Duration => TimeSpan.FromSeconds(Seconds).ToString(@"m\:ss");
}

sealed class Preferences
{
    // Loading an existing profile resumes its setting without treating it as a new opt-in.
    [JsonConstructor]
    public Preferences(bool remember = false) => this.remember = remember;

    bool remember;
    public bool Remember
    {
        get => remember;
        set
        {
            // Each opt-in starts fresh, even if previously saved tasks are still visible.
            if (value && !remember)
                foreach (var entry in History) entry.SessionOnly = true;
            remember = value;
        }
    }

    public bool Setup { get; set; }
    public bool Buddy { get; set; } = true;
    public bool Follow { get; set; }
    public bool Pinned { get; set; }
    public bool Speak { get; set; }
    public bool TalkShortcut { get; set; } = true;
    public bool AskShortcut { get; set; } = true;
    public string Theme { get; set; } = "System";
    public string Vendor { get; set; } = "fake";
    public string Speech { get; set; } = "Off";
    public string Mode { get; set; } = "Dry-run";
    public string Target { get; set; } = "";
    public string CodexPath { get; set; } = "";
    [JsonIgnore] public bool PlanReady { get; set; }
    public Dictionary<string, string> Models { get; set; } = [];
    public Dictionary<string, string> Keys { get; set; } = [];
    public List<Entry> History { get; set; } = [];
    [JsonIgnore] public Agent Agent => Agent.All.First(a => a.Vendor == Vendor);
    [JsonIgnore] public string Model => Vendor + ":" + Models.GetValueOrDefault(Vendor, Agent.Model);
    [JsonIgnore] public bool Demo => Vendor == "fake";
    public bool Has(string key) => key == "" || Keys.ContainsKey(key) || !string.IsNullOrWhiteSpace(Environment.GetEnvironmentVariable(key));

    // Protect prompts, transcripts and model keys under the current Windows login.
    static readonly string FileName = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Freefall", "Desktop", "profile.dat");
    public static Preferences Load() => LoadFrom(FileName);
    internal static Preferences LoadFrom(string path)
    {
        if (!File.Exists(path)) return new();
        byte[] bytes = ProtectedData.Unprotect(File.ReadAllBytes(path), null, DataProtectionScope.CurrentUser);
        return JsonSerializer.Deserialize<Preferences>(bytes) ?? throw new InvalidDataException("Empty profile");
    }
    public void Save()
    {
        if (!App.Testing) SaveTo(FileName);
    }
    internal void SaveTo(string path)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        var saved = (Preferences)MemberwiseClone();
        saved.History = Remember ? History.Where(entry => !entry.SessionOnly).ToList() : [];
        var data = ProtectedData.Protect(JsonSerializer.SerializeToUtf8Bytes(saved), null, DataProtectionScope.CurrentUser);
        File.WriteAllBytes(path + ".new", data);
        File.Move(path + ".new", path, true);
    }
}
