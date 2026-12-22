namespace Freefall;

static class Options
{
    public static readonly string[] Modes = ["Dry-run", "Background", "Drive", "Guide"];
    public static string Hint(string mode) => mode switch
    {
        "Background" => "Works inside one app. Your pointer stays put.",
        "Guide" => "Shows how to do it. You make the clicks.",
        "Drive" => "Controls the pointer and keyboard.",
        _ => "Plans every step without clicking or typing."
    };
    public static FrameworkElement ModesBar(Preferences p, Action update) =>
        Tabs(Modes, p.Mode, m => { p.Mode = m; update(); }, m => m != "Drive" && (!p.Demo || m == "Dry-run"));

    public static FrameworkElement Agents(Preferences p, Action update, bool compact = false)
    {
        var grid = Equal(2);
        foreach (var a in Agent.All)
        {
            bool on = a == p.Agent;
            var row = Pair(Row(Icon(a.Vendor switch { "fake" => "\uE768", "ollama" => "\uE770", _ => "\uE753" }, 15, on ? "accent" : "sub"),
                Txt(a.Name, 14, on ? "accent" : "ink", true).Space(l: 9)), Icon(on ? "\uE73E" : "\uEA3A", 14, on ? "accent" : "muted"));
            var btn = Btn(row, () =>
            {
                p.Vendor = a.Vendor;
                if (p.Demo) p.Mode = "Dry-run";
                update();
            }, on ? "warm" : "card").Named("Choose " + a.Name);
            btn.HorizontalContentAlignment = HorizontalAlignment.Stretch;
            btn.Padding = new Thickness(13, compact ? 9 : 12, 13, compact ? 9 : 12);
            grid.Children.Add(Box(btn, "none", 0, 9, on ? "orange" : "line").Space(0, 0, 8, 8));
        }
        var pane = Col(grid);
        if (p.Vendor == "chatgpt") pane.Children.Add(new ChatGPTPlan(p));
        if (!p.Demo)
        {
            var vendor = p.Vendor;
            var field = Field(p.Models.GetValueOrDefault(vendor, p.Agent.Model), "Model ID");
            field.TextChanged += (_, _) =>
            {
                if (field.Text.Trim() == "") p.Models.Remove(vendor);
                else p.Models[vendor] = field.Text.Trim();
            };
            pane.Children.Add(Txt(vendor == "chatgpt" ? "Codex model · default uses your Codex settings" : "Model ID", 13, "sub", true).Space(t: 5, b: 5));
            pane.Children.Add(field);
        }
        if (p.Agent.Key != "") pane.Children.Add(Key(p, p.Agent));
        if (p.Vendor != "chatgpt") pane.Children.Add(Txt(p.Agent.Detail, 13, "sub").Space(t: 8));
        return pane;
    }

    static FrameworkElement Key(Preferences p, Agent a)
    {
        var name = a.Key;
        var password = new PasswordBox
        {
            Padding = new Thickness(8, 7, 8, 7),
            BorderBrush = B("line"),
            Background = B("surface"),
            Foreground = B("ink"),
            CaretBrush = B("ink")
        }.Named(a.Name + " API key");
        var title = Txt("", 13, "sub", true);
        var note = Txt("", 12, "sub");
        void Status()
        {
            title.Text = a.Name + " API key" + (p.Keys.ContainsKey(name) ? "   ·   Saved" : p.Has(name) ? "   ·   From environment" : "");
        }
        Status();
        var save = Btn("Save", () =>
        {
            if (string.IsNullOrWhiteSpace(password.Password)) { note.Text = "Enter a key first."; return; }
            p.Keys[name] = password.Password.Trim();
            password.Clear(); p.Save(); Status(); note.Text = "Encrypted for this Windows account.";
        }, "track");
        var remove = Link("Remove", () =>
        {
            if (!p.Keys.ContainsKey(name)) { note.Text = "No key is stored in Freefall."; return; }
            if (MessageBox.Show("Remove the saved " + a.Name + " key?", "Freefall", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) != MessageBoxResult.Yes) return;
            p.Keys.Remove(name); password.Clear(); p.Save(); Status(); note.Text = "Saved key removed.";
        });
        return Col(Pair(title, remove), Pair(password, save.Space(l: 7)), note.Space(t: 3)).Space(t: 6);
    }

    public static FrameworkElement Voice(Preferences p, Action refresh)
    {
        var speech = new Dictionary<string, string>
        {
            ["Off"] = "Off",
            ["openai:gpt-4o-mini-transcribe"] = "OpenAI",
            ["whisper:small"] = "Whisper",
            ["parakeet:v3"] = "Parakeet"
        };
        var pane = Col(Txt("Push to talk", 15, "ink", true),
            Tabs(speech.Values.ToArray(), speech[p.Speech], s => { p.Speech = speech.Single(pair => pair.Value == s).Key; refresh(); },
                s => s == "OpenAI" || s == "Off" || File.Exists(Path.Combine(Path.GetDirectoryName(Session.Python)!,
                    @"Lib\site-packages\onnx_asr\__init__.py"))).Space(t: 10, b: 10),
            Txt(p.Speech switch
            {
                "Off" => "Type your requests. Whisper and Parakeet require an optional on-device speech runtime.",
                "openai:gpt-4o-mini-transcribe" => "Sends your recording to OpenAI for transcription.",
                _ => "Requires the selected on-device speech model and its runtime. The Windows MSI does not include those optional components."
            }, 13, "sub"));
        if (p.Speech.StartsWith("openai:")) pane.Children.Add(Key(p, Agent.All.First(a => a.Vendor == "openai")));
        pane.Children.Add(Rule().Space(t: 14, b: 9));
        pane.Children.Add(Toggle("Speak replies", "Read written replies using the Windows voice.", p.Speak, v => p.Speak = v));
        pane.Children.Add(Pair(Txt("Windows default voice", 13, "sub"), Link("Test voice", () => Speak("Hello. This is Freefall."))));
        pane.Children.Add(Rule().Space(t: 14, b: 14));
        pane.Children.Add(Txt("Live conversation", 15, "ink", true));
        pane.Children.Add(Txt("Gemini Live receives the microphone and shared screen while Live is on. Headphones help prevent echo.", 13, "sub").Space(t: 5));
        pane.Children.Add(Key(p, Agent.All.First(a => a.Vendor == "gemini")));
        return pane;
    }

    static dynamic? speaker;
    public static void Speak(string text)
    {
        try
        {
            speaker ??= Activator.CreateInstance(Type.GetTypeFromProgID("SAPI.SpVoice", true)!);
            speaker!.Speak(text, 3 | 16); // async, purge pending, plain text
        }
        catch (Exception e) { MessageBox.Show("Windows speech is unavailable. " + e.Message, "Freefall"); }
    }
    public static FrameworkElement Share(Preferences p, Action refresh)
    {
        var box = Col(Txt("Share", 15, "ink", true));
        if (p.Demo)
        {
            box.Children.Add(Txt("Demo uses a simulated screen. It cannot see or change your apps.", 14, "sub").Space(t: 7));
            return box;
        }
        var apps = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var proc in Process.GetProcesses())
        {
            using (proc)
            {
                try
                {
                    if (proc.Id != Environment.ProcessId && proc.MainWindowHandle != IntPtr.Zero) apps.Add(proc.ProcessName);
                }
                catch (InvalidOperationException) { }
                catch (System.ComponentModel.Win32Exception) { }
            }
        }
        var field = Field(p.Target, "App executable name");
        field.TextChanged += (_, _) => p.Target = field.Text.Trim();
        var list = new ComboBox { ItemsSource = apps.ToList(), Text = "Running apps", Padding = new Thickness(7, 5, 7, 5), SelectedItem = p.Target };
        list.Named("Choose a running app");
        list.SelectionChanged += (_, _) => { if (list.SelectedItem is string s) field.Text = s; };
        box.Children.Add(Txt("Choose a running app or enter its executable name. Leave it blank to share the primary display. Background requires one app.", 13, "sub").Space(t: 5, b: 12));
        box.Children.Add(Pair(list, Link("Refresh", refresh).Space(l: 6)));
        box.Children.Add(Pair(field.Space(t: 7), Link("Full screen", () => { list.SelectedIndex = -1; field.Clear(); }).Space(l: 6, t: 7)));
        return box;
    }
}

sealed class Settings : Sheet
{
    public static readonly string[] Panes = ["General", "Voice", "Models", "Safety", "Shortcuts", "Privacy", "About"];
    readonly Preferences p;
    public bool Practice;
    public Settings(Preferences preferences, string start = "General") : base("Freefall Settings", 730, 555)
    {
        p = preferences;
        Closed += (_, _) => p.Save();
        Page(start);
    }
    public void Page(string name)
    {
        Body.Children.Clear();
        ((Border)Content).Background = B("surface");
        ((Border)Content).BorderBrush = B("line");
        Header("Settings");
        var nav = Col();
        string[] icons = ["\uE713", "\uE720", "\uE950", "\uEA18", "\uE765", "\uE72E", "\uE946"];
        string[] fills = ["777E8A", "EC6338", "3387DE", "BF7915", "777E8A", "258365", "777E8A"];
        for (int i = 0; i < Panes.Length; i++)
        {
            var pane = Panes[i];
            var icon = Box(Icon(icons[i], 13, "white"), "none", 4, 5).Size(23, 23);
            icon.Background = Hex(fills[i]);
            var b = Btn(Row(icon, Txt(pane, 14, "ink", name == pane).Space(l: 9)), () => Page(pane), name == pane ? "track" : "none");
            b.HorizontalContentAlignment = HorizontalAlignment.Left;
            nav.Children.Add(b.Space(b: 4));
        }
        Docked(Box(nav, "card", 10, 12).Size(178), Dock.Left);
        var content = Col(Txt(name, 23, "ink", true).Space(b: 16));
        void Refresh() => Page(name);
        void Group(params UIElement[] controls) => content.Children.Add(Box(Col(controls), "card", 15, 12).Space(b: 12));
        switch (name)
        {
            case "General":
                Group(Txt("Input mode", 14, "ink", true), Options.ModesBar(p, Refresh).Space(t: 8, b: 5), Txt(Options.Hint(p.Mode), 13, "sub"));
                Group(Toggle("Show the buddy", "Show an orange drop while a task runs.", p.Buddy, x => p.Buddy = x),
                    Toggle("Follow my cursor", "Move the buddy near the pointer during a task.", p.Follow, x => p.Follow = x),
                    Toggle("Keep Freefall on top", "Keep the command window above other apps.", p.Pinned, x => p.Pinned = x));
                Group(Txt("Appearance", 14, "ink", true), Tabs(["System", "Light", "Dark"], p.Theme, x => { p.Theme = x; Palette(x); Refresh(); }).Space(t: 9));
                break;
            case "Models": Group(Options.Agents(p, Refresh, true)); break;
            case "Voice": Group(Options.Voice(p, Refresh)); break;
            case "Safety":
                Group(Txt("Esc twice stops everything", 16, "ink", true), Txt("Press Escape twice within one second. If an elevated window intercepts the keys, click Stop in Freefall.", 14, "sub").Space(t: 5));
                Group(Txt("Confirm sensitive actions", 15, "ink", true), Txt("Always on. Approve or decline when asked. Closing the prompt or letting it expire declines the action.", 14, "sub").Space(t: 5));
                Group(Txt("Drive is locked", 15, "ink", true), Txt("The Windows preview still needs real-desktop input safety checks. Use Background with one selected app for actions.", 14, "sub").Space(t: 5));
                break;
            case "Shortcuts":
                Group(Toggle("Ctrl + Alt + Space", "Show Freefall from any app.", p.AskShortcut, x => p.AskShortcut = x),
                    Toggle("Ctrl + Space", "Hold to talk. Select a speech model and an agent first.", p.TalkShortcut, x => p.TalkShortcut = x));
                Group(Txt("Enter     Send the request", 14, "ink", true), Txt("Esc twice     Stop the current task", 14, "ink", true).Space(t: 12), Txt("Shortcuts are registered when you close Settings.", 13, "sub").Space(t: 12)); break;
            case "Privacy":
                Group(Options.Share(p, Refresh));
                Group(Toggle("Keep history on this PC", "Save new tasks only, encrypted for your Windows account. Turning this off clears saved history. Earlier tasks stay visible until you quit.", p.Remember, x => { p.Remember = x; p.Save(); }),
                    Pair(Txt($"{p.History.Count} tasks", 13, "sub"), Link("Clear history", () =>
                    {
                        if (MessageBox.Show("Clear all task history?", "Freefall", MessageBoxButton.YesNo, MessageBoxImage.Question, MessageBoxResult.No) == MessageBoxResult.Yes)
                        {
                            p.History.Clear(); p.Save(); Refresh();
                        }
                    })));
                Group(Txt("Session logging is off. Freefall does not save screen frames or microphone recordings in History.", 13, "sub")); break;
            case "About":
                Group(Row(DropMark(52), Col(Txt("Freefall", 21, "ink", true), Txt("Windows desktop preview   ·   0.3.0", 14, "sub")).Space(l: 12)),
                    Txt("An open-source voice and screen assistant.", 14, "sub").Space(t: 12));
                Group(Txt(File.Exists(Session.Python) ? "Bundled brain found" : "Install the Windows MSI to add the brain.", 14, "ink", true),
                    Link("Project and releases", () => Process.Start(new ProcessStartInfo("https://github.com/walidboulanouar/freefall/releases") { UseShellExecute = true })).Space(t: 9));
                Group(Link("Run setup again", () => { var setup = new Setup(p) { Owner = this }; if (setup.ShowDialog() == true && setup.Practice) { Practice = true; Close(); } })); break;
        }
        Body.Children.Add(Scroll(content.Space(20, 16, 20, 18)));
    }
}
