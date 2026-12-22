namespace Freefall;

sealed class Setup : Sheet
{
    readonly Preferences p;
    int page;
    public bool Practice;
    public Setup(Preferences preferences) : base("Set up Freefall", 720, 700)
    {
        p = preferences;
        Page(0);
        PreviewKeyDown += (_, e) => { if (e.Key == Key.Escape) { e.Handled = true; if (page > 0) Page(page - 1); else Close(); } };
    }
    public void Page(int index)
    {
        page = index;
        Body.Children.Clear();
        var tabs = Row();
        int current = index switch { 0 or 1 => 0, 2 => 1, 3 => 2, _ => 3 };
        string[] names = ["Agent", "Permissions", "Voice"];
        for (int i = 0; i < 3; i++)
        {
            var pill = Box(Txt((i < current ? "✓" : (i + 1).ToString()) + "   " + names[i], 13, i == current ? "white" : "sub", true),
                i == current ? "action" : "none", 0, 19);
            pill.Padding = new Thickness(14, 7, 14, 7);
            tabs.Children.Add(pill);
        }
        var bar = Pair(Row(DropMark(28), Txt("Freefall", 20, "ink", true).Space(l: 8)),
            Row(Box(tabs, "card", 3, 21, "line"), Symbol("\uE8BB", "Close setup", Close, 14).Space(l: 12)));
        bar.Background = Brushes.Transparent;
        Docked(Drag(bar).Space(27, 20, 17, 17), Dock.Top);
        var back = Link("‹  Back", () => Page(index - 1));
        back.HorizontalAlignment = HorizontalAlignment.Left;
        if (index == 0) back.Visibility = Visibility.Hidden;
        var next = ActionButton(index switch { 1 => "I understand", 4 => "Done", _ => "Continue" }, () =>
        {
            if (index == 0 && p.Vendor == "chatgpt" && !p.PlanReady)
            {
                MessageBox.Show(this, "Check your Codex sign-in or choose another agent.", "ChatGPT plan");
                return;
            }
            if (index == 0 && !p.Has(p.Agent.Key)) { MessageBox.Show("Save an API key or choose Demo or Local.", "Choose an agent"); return; }
            if (index == 1 && !p.Demo && p.Mode == "Background" && p.Target == "") { MessageBox.Show("Choose one app for Background mode."); return; }
            if (index < 4) Page(index + 1); else Complete(false);
        });
        Docked(Pair(back, next).Space(34, 15, 36, 20), Dock.Bottom); Docked(Rule(), Dock.Bottom);
        string[] titles = ["Pick your agent", "What is sent, and to whom", "Let Freefall see, hear and act", "Talk to it", "Try it safely"];
        string[] subs = ["It plans every step. Choose a service or start with an offline demo.",
            "Nothing is shared until you agree.",
            "You control access on Windows. Only enable what you need.",
            "Pick a speech model for push to talk, or keep using the keyboard.",
            "Try the built-in practice task. Nothing on your PC is clicked or typed."];
        var body = Col(Txt(titles[index], 30, "ink", true), Txt(subs[index], 16, "sub").Space(t: 6, b: 22));
        void Add(UIElement item) => body.Children.Add(item);
        void Card(string icon, string title, string note, FrameworkElement? action = null)
        {
            var detail = Col(Txt(title, 15, "ink", true), Txt(note, 14, "sub").Space(t: 4, r: 8));
            var line = new DockPanel();
            line.Children.Add(Icon(icon, 22, "accent").Space(4, 0, 17));
            line.Children.Add(action == null ? detail : Pair(detail, action));
            Add(Box(line, "card", 15, 12, "line").Space(b: 10));
        }
        void Reload() => Page(page);
        switch (index)
        {
            case 0:
                Add(Txt("Choose a provider", 14, "sub", true).Space(b: 9));
                Add(Options.Agents(p, Reload));
                if (p.Demo) Add(Box(Pair(Row(Icon("\uE73E", 14, "ok"), Txt("Demo model selected", 14, "ok", true).Space(l: 9)),
                    ActionButton("Try demo now", () => Complete(true))), "card", 13).Space(t: 18));
                break;
            case 1:
                Docked(Hero(p.Demo ? "Simulated screen" : p.Agent.Name + "  ·  " + (p.Target == "" ? "Primary display" : "One app")), Dock.Top);
                Add(Box(Options.Share(p, Reload), "card", 16).Space(b: 13));
                Card("\uE72E", p.Agent.Name + "   ·   " + p.Model, p.Demo ? "Your request stays on this device." : p.Vendor == "ollama" ? "Your request and shared view go to the local Ollama server." : "Your request, shared screen and available app text go to " + (p.Vendor == "chatgpt" ? "OpenAI through Codex" : p.Agent.Name) + " for planning.");
                break;
            case 2:
                Docked(Hero("You're in control"), Dock.Top);
                Card("\uE7F4", "Screen capture", "The yellow Windows border marks capture. A task ends sharing when it finishes.");
                Card("\uE720", "Microphone", "Optional for speech and Live. Allow desktop apps to use the microphone in Windows Settings.",
                    Link("Open Settings", () => Process.Start(new ProcessStartInfo("ms-settings:privacy-microphone") { UseShellExecute = true })));
                Card("\uEA18", "App control", "Dry-run and Guide send no clicks or keys. Background acts only in one app. Press Esc twice to stop.");
                break;
            case 3:
                Add(Box(Options.Voice(p, Reload), "card", 16));
                break;
            case 4:
                Docked(Hero("Practice on a simulated screen"), Dock.Top);
                Card("\uE768", "Show me a dry run", "The demo plans a click and types a short greeting on a simulated screen.", ActionButton("Try demo", () => Complete(true)));
                Card("\uE713", "You're ready", "Open the orange drop in the system tray to ask a question. Change your model, sharing and shortcuts in Settings.");
                break;
        }
        Body.Children.Add(Scroll(body.Space(38, 16, 38, 22)));
    }
    void Complete(bool practice)
    {
        Practice = practice; p.Setup = true; p.Save(); DialogResult = true;
    }
}

sealed class History : Sheet
{
    readonly Preferences p;
    readonly Action<string> reuse;
    readonly StackPanel list = Col(), detail = Col();
    public History(Preferences prefs, Action<string> reuse) : base("Freefall History", 780, 520)
    {
        p = prefs; this.reuse = reuse;
        Header("History");
        var search = Field("", "Search tasks");
        var caption = Txt("Search tasks", 13, "sub", true).Space(b: 5);
        DockPanel.SetDock(caption, Dock.Top);
        search.TextChanged += (_, _) => Filter(search.Text.Trim());
        var left = new DockPanel(); left.Children.Add(caption);
        DockPanel.SetDock(search, Dock.Top); left.Children.Add(search.Space(b: 8)); left.Children.Add(Scroll(list));
        Docked(Box(left, "card", 12).Size(235), Dock.Left);
        Body.Children.Add(Scroll(detail.Space(20, 14, 20, 16)));
        Filter("");
    }
    void Filter(string query)
    {
        list.Children.Clear(); detail.Children.Clear();
        var shown = p.History.Where(t => t.Title.Contains(query, StringComparison.OrdinalIgnoreCase)).ToList();
        if (shown.Count == 0) { detail.Children.Add(Txt(query == "" ? "No tasks yet" : "No tasks match your search", 15, "sub")); return; }
        foreach (var group in shown.GroupBy(t => t.Start.Date == DateTime.Today ? "Today" : t.Start.Date == DateTime.Today.AddDays(-1) ? "Yesterday" : "Earlier"))
        {
            list.Children.Add(Txt(group.Key, 13, "sub", true).Space(7, 8, 0, 5));
            foreach (var item in group)
            {
                var title = Txt(item.Title, 14, "ink", true); title.TextWrapping = TextWrapping.NoWrap; title.TextTrimming = TextTrimming.CharacterEllipsis;
                var b = Btn(Col(title, Txt($"{item.Start:t}   ·   {item.Status}", 12, "sub").Space(t: 3)), () => Select(item));
                b.HorizontalContentAlignment = HorizontalAlignment.Stretch; b.Tag = item; list.Children.Add(b);
            }
        }
        Select(shown[0]);
    }
    void Select(Entry item)
    {
        foreach (var b in list.Children.OfType<Button>()) b.Background = B(b.Tag == item ? "surface" : "none");
        detail.Children.Clear();
        void Add(UIElement c) => detail.Children.Add(c);
        Add(Txt(item.Title, 21, "ink", true));
        Add(Txt($"{item.Mode}   ·   {item.Status}   ·   {item.Duration}   ·   {item.Start:g}", 13, "sub").Space(t: 7, b: 4));
        Add(Txt(item.Model, 13, "sub").Space(b: 12));
        if (item.Reply != "") Add(Box(Txt(item.Reply)).Space(b: 10));
        Add(Row(Link("Copy summary", () => Copy(item.Title + "\n" + item.Reply + "\n" + string.Join("\n", item.Steps.Select(x => x.Label)))),
            Link("Use again", () => { Close(); reuse(item.Title); })).Space(b: 10));
        if (item.Steps.Count == 0) return;
        Add(Rule()); Add(Txt("Steps", 16, "ink", true).Space(t: 12, b: 8));
        Add(Equal(6, new[] { "See", "Send", "Think", "Act", "App", "Check" }.Select(n => Txt(n, 13, "sub", true)).ToArray()));
        foreach (var step in item.Steps)
        {
            Add(Txt(step.Label, 14, step.Ok == false ? "danger" : "ink", true).Space(t: 12, b: 3));
            Add(Equal(6, step.Times.Select(v => Txt(v is null ? "—" : $"{v:0} ms", 12, "sub")).ToArray()));
        }
    }
    public static void Copy(string text)
    {
        try { Clipboard.SetText(text); } catch (System.Runtime.InteropServices.COMException) { MessageBox.Show("The clipboard is in use. Try again."); }
    }
}
