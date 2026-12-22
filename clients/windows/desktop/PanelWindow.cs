using System.Windows.Threading;

namespace Freefall;

sealed class PanelWindow : Sheet
{
    readonly Preferences p;
    readonly App app = (App)Application.Current;
    readonly DispatcherTimer clock = new() { Interval = TimeSpan.FromMilliseconds(250) };
    readonly Stopwatch elapsed = new();
    TextBox draft = null!;
    TextBlock status = null!, duration = null!;
    StackPanel activity = null!;
    Entry? now;
    Session? run;
    Window? buddy;
    TextBlock? buddyLabel;
    bool live, closing, practicing;
    TaskCompletionSource<bool>? hold;
    long lastEscape;
    string? request;
    DateTime deadline;
    string summary = "", reply = "", notice = "";
    public bool CanStart => run == null && IsEnabled;

    public PanelWindow(Preferences preferences) : base("Freefall", 396, 470)
    {
        p = preferences;
        WindowStartupLocation = WindowStartupLocation.Manual;
        ShowInTaskbar = true;
        SizeToContent = SizeToContent.Height;
        MaxHeight = Math.Min(745, SystemParameters.WorkArea.Height - 14);
        Left = SystemParameters.WorkArea.Right - Width - 20;
        Top = SystemParameters.WorkArea.Top + Math.Max(8, (SystemParameters.WorkArea.Height - 485) / 2);
        SizeChanged += (_, _) => Clamp();
        Closing += (_, e) => { if (!closing) { e.Cancel = true; HidePanel(); } };
        clock.Tick += (_, _) => Tick();
        PreviewKeyDown += (_, e) =>
        {
            if (e.Key != Key.Escape || e.IsRepeat || run == null) return;
            var time = Environment.TickCount64;
            if (time - lastEscape < 1000) Stop();
            lastEscape = time;
        };
        Refresh();
    }
    void HidePanel()
    {
        if (request != null) Decide(false);
        Hide();
    }
    void Clamp()
    {
        var a = SystemParameters.WorkArea;
        if (Top + ActualHeight > a.Bottom - 8) Top = Math.Max(a.Top, a.Bottom - ActualHeight - 8);
    }
    public void Reveal()
    {
        if (!IsEnabled) { OwnedWindows.OfType<Window>().LastOrDefault()?.Activate(); return; }
        if (!IsVisible) Show();
        WindowState = WindowState.Normal; Activate(); Clamp(); draft.Focus();
    }
    public void Finish()
    {
        closing = true; clock.Stop(); buddy?.Close(); run?.Dispose(); p.Save();
    }
    public void Practice()
    {
        Reveal();
        Dispatcher.InvokeAsync(async () => await Run("Show me a dry run", practice: true));
    }
    public void Settings(string page = "General")
    {
        if (!CanStart) return;
        Reveal();
        var settings = new Settings(p, page) { Owner = this }; settings.ShowDialog();
        app.Bind(p); Refresh(); if (settings.Practice) Practice();
    }
    public void History()
    {
        if (!CanStart) return;
        Reveal();
        new History(p, t => { draft.Text = t; draft.Focus(); }) { Owner = this }.ShowDialog();
    }
    void Tick()
    {
        if (now == null) return;
        if (hold != null && elapsed.Elapsed.TotalSeconds >= 60) ReleaseTalk();
        now.Seconds = elapsed.Elapsed.TotalSeconds;
        duration.Text = now.Duration;
        if (request != null)
        {
            int remaining = (int)Math.Ceiling((deadline - DateTime.Now).TotalSeconds);
            if (remaining <= 0) Decide(false);
            else status.Text = $"Waiting · {remaining}s";
        }
        if (buddy != null && p.Follow)
        {
            var pos = System.Windows.Forms.Cursor.Position;
            var point = PresentationSource.FromVisual(this)?.CompositionTarget?.TransformFromDevice.Transform(new Point(pos.X, pos.Y));
            if (point is Point pt)
            {
                buddy.Left = Math.Min(SystemParameters.WorkArea.Right - buddy.Width, pt.X + 19);
                buddy.Top = Math.Min(SystemParameters.WorkArea.Bottom - buddy.Height, pt.Y + 25);
            }
        }
    }
    public void Refresh()
    {
        string text = draft?.Text ?? "";
        Body.Children.Clear();
        ((Border)Content).Background = B("surface"); ((Border)Content).BorderBrush = B("line");
        Topmost = p.Pinned;
        bool idle = run == null;
        status = Txt(now?.Status ?? "Ready", 13, "sub", true);
        var dot = Box(null, idle ? "ok" : "orange", 0, 5).Size(8, 8).Space(r: 6);
        dot.VerticalAlignment = VerticalAlignment.Center;
        var settings = Symbol("\uE713", "Settings", () => Settings(), 17); settings.IsEnabled = idle;
        var stop = Btn("Stop", Stop, "warm", "danger", 13).Named("Stop task");
        stop.IsEnabled = run?.Stopping != true;
        var header = Pair(Row(DropMark(21), Txt("Freefall", 16, "ink", true).Space(l: 7)),
            Row(dot, status.Space(r: 4), idle ? settings : stop, Symbol("\uE921", "Hide in tray", HidePanel, 13)));
        header.Background = Brushes.Transparent;
        Docked(Drag(header).Space(15, 10, 8, 5), Dock.Top);
        var share = Btn(Pair(Txt(p.Demo || practicing ? "Demo  ·  Simulated screen" : p.Agent.Name + "  ·  " + (p.Target == "" ? "Primary display" : p.Target), 13, "sub"), Icon("\uE76C", 11, "muted")),
            () => Settings("Privacy")).Named("Screen sharing and privacy");
        share.HorizontalContentAlignment = HorizontalAlignment.Stretch; share.Padding = new Thickness(3, 3, 3, 3); share.IsEnabled = idle;
        Docked(share.Space(14, 0, 14, 9), Dock.Top);

        draft = Field(text, "Ask Freefall to do something"); draft.BorderThickness = new Thickness(0);
        draft.Padding = new Thickness(5, 0, 5, 0); draft.Background = Brushes.Transparent; draft.IsEnabled = idle;
        draft.KeyDown += (_, e) => { if (e.Key == Key.Return) { e.Handled = true; Submit(); } };
        var placeholder = Txt("Ask Freefall to do something", 14, "muted").Space(l: 8);
        placeholder.IsHitTestVisible = false;
        var entry = new Grid(); entry.Children.Add(placeholder); entry.Children.Add(draft);
        var microphone = Btn(Icon("\uE720", 15, run?.Recording == true ? "white" : "accent"), Talk).Named("Talk or finish recording");
        microphone.Padding = new Thickness(0);
        var ring = Box(microphone, run?.Recording == true ? "action" : "none", 0, 18, "orange").Size(33, 33);
        var submit = Btn(Icon("\uE74A", 15, "white"), Submit, "action").Named("Send request");
        submit.Padding = new Thickness(6); submit.Size(31, 31);
        void Changed()
        {
            bool empty = string.IsNullOrWhiteSpace(draft.Text);
            placeholder.Visibility = empty ? Visibility.Visible : Visibility.Hidden;
            submit.Visibility = empty || !idle ? Visibility.Collapsed : Visibility.Visible;
        }
        Changed(); draft.TextChanged += (_, _) => Changed();
        var askDock = new DockPanel();
        askDock.Children.Add(ring); DockPanel.SetDock(submit, Dock.Right); askDock.Children.Add(submit); askDock.Children.Add(entry);
        var ask = Box(askDock, "card", 7, 11, "line");
        draft.GotKeyboardFocus += (_, _) => ask.BorderBrush = B("orange");
        draft.LostKeyboardFocus += (_, _) => ask.BorderBrush = B("line");
        Docked(ask.Space(15, 0, 15, 6), Dock.Top);
        string keyboard = App.TalkBound ? "Hold Ctrl + Space to talk" : App.AskBound ? "Ctrl + Alt + Space to ask" : "Enter to send";
        Docked(Pair(Txt(keyboard, 12, "sub"), Txt("Esc twice to stop", 12, "sub")).Space(17, 0, 17, 13), Dock.Top);
        if (idle && !App.Testing)
        {
            bool askBusy = p.AskShortcut && !App.AskBound;
            bool talkBusy = p.TalkShortcut && p.Speech != "Off" && !p.Demo && !App.TalkBound;
            if (askBusy || talkBusy)
            {
                string key = askBusy ? "Ctrl + Alt + Space" : "Ctrl + Space";
                Docked(Pair(Txt($"{key} is unavailable.", 13, "danger"),
                    Link("Shortcuts", () => Settings("Shortcuts"))).Space(17, 0, 17, 8), Dock.Top);
            }
        }
        var toggle = Switch("Live conversation", live, enabled =>
        {
            if (!enabled) Stop();
            else if (!CanUseVoice(true)) Refresh();
            else _ = Run("Live conversation", liveMode: true);
        });
        toggle.IsEnabled = idle || live;
        Docked(Pair(Col(Txt("Live", 14, "ink", true), Txt(live ? "Microphone and shared screen" : "Talk while Freefall watches", 12, "sub")), toggle).Space(16, 0, 16, 11), Dock.Top);
        var modes = Options.ModesBar(practicing ? new Preferences() : p, () => { p.Save(); Refresh(); });
        modes.IsEnabled = idle;
        Docked(modes.Space(15, 0, 15, 6), Dock.Top);
        Docked(Txt(p.Demo || practicing ? "Demo plans a scripted task on a simulated screen." : Options.Hint(p.Mode), 13, "sub").Space(16, 0, 16, 13), Dock.Top);
        Docked(Rule(), Dock.Top);
        var preferences = Link("Settings", () => Settings()); preferences.IsEnabled = idle;
        var history = Link("History", History); history.IsEnabled = idle;
        Docked(Pair(Row(history, preferences), Link("Quit", app.Quit)).Space(10, 8, 10, 8), Dock.Bottom);
        Docked(Rule(), Dock.Bottom);
        activity = Col(); Body.Children.Add(Scroll(activity));
        Activity();
    }
    void Activity()
    {
        activity.Children.Clear();
        void Add(FrameworkElement item) => activity.Children.Add(item.Space(15, 10, 15, 4));
        if (request != null)
        {
            Add(Box(Col(Txt("Allow this action?", 15, "ink", true), Txt(summary, 14, "ink").Space(t: 6, b: 9),
                Pair(Btn("Decline", () => Decide(false), "track"), ActionButton("Allow once", () => Decide(true)))), "warm", 12, 10, "orange"));
        }
        string content = notice != "" ? notice : reply;
        if (content != "")
        {
            var card = Col(Pair(Txt(notice != "" ? "What happened" : "Answer", 14, "ink", true), Link("Dismiss", () => { notice = reply = ""; Activity(); })),
                Txt(content, 14, "ink").Space(t: 4, b: 5));
            var copy = Link("Copy", () => Freefall.History.Copy(content)); copy.HorizontalAlignment = HorizontalAlignment.Left; card.Children.Add(copy);
            Add(Box(card));
        }
        if (now != null)
        {
            duration = Txt(now.Duration, 13, "sub"); duration.FontFamily = new FontFamily("Consolas");
            var title = Txt(now.Title, 14, "ink", true); title.TextWrapping = TextWrapping.NoWrap; title.TextTrimming = TextTrimming.CharacterEllipsis;
            var timeline = Col(Pair(title, duration.Space(l: 6)));
            if (now.Steps.Count == 0) timeline.Children.Add(Txt(now.Status, 13, "sub").Space(t: 8));
            foreach (var step in now.Steps.TakeLast(7))
            {
                var mark = Icon(step.Ok switch { true => "\uE73E", false => "\uE711", _ => "\uECCA" }, 12, step.Ok == false ? "danger" : "accent");
                timeline.Children.Add(Pair(Row(Box(mark, "warm", 4, 15), Txt(step.Label).Space(l: 8)), Txt(step.Total > 0 ? $"{step.Total / 1000:F1} s" : "", 12, "sub")).Space(t: 6));
            }
            Add(Col(Txt("Now", 13, "sub", true).Space(b: 7), Box(timeline)));
        }
        if (run != null) return;
        var recent = Col(Pair(Txt("Recent", 13, "sub", true), Link("See all", History)));
        if (p.History.Count == 0) recent.Children.Add(Txt("Nothing yet. Ask for something above.", 13, "sub").Space(t: 5, b: 11));
        foreach (var t in p.History.Take(3))
        {
            var label = Txt(t.Title, 14); label.TextWrapping = TextWrapping.NoWrap; label.TextTrimming = TextTrimming.CharacterEllipsis;
            var line = new DockPanel();
            line.Children.Add(Icon(t.Status == "Done" ? "\uE73E" : "\uE711", 13, t.Status == "Done" ? "ok" : "danger").Space(r: 9));
            line.Children.Add(Pair(label, Txt(t.Duration + "   " + t.Start.ToString("HH:mm"), 12, "sub").Space(l: 10)));
            var button = Btn(line, History); button.HorizontalContentAlignment = HorizontalAlignment.Stretch; button.Padding = new Thickness(3, 6, 3, 6);
            recent.Children.Add(button);
        }
        Add(recent.Space(b: 8));
    }
    void Submit()
    {
        if (CanStart && !string.IsNullOrWhiteSpace(draft.Text)) _ = Run(draft.Text.Trim());
    }
    bool CanUseVoice(bool forLive)
    {
        if (p.Demo) { Settings("Models"); return false; }
        if (forLive ? !p.Has("GEMINI_API_KEY") : p.Speech == "Off" || (p.Speech.StartsWith("openai:") && !p.Has("OPENAI_API_KEY")))
        {
            Settings("Voice"); return false;
        }
        return true;
    }
    void Talk()
    {
        if (hold != null) { ReleaseTalk(); return; }
        if (run?.Recording == true && !live) { run.EndVoice(); SetStatus("Transcribing"); Refresh(); return; }
        if (CanStart && CanUseVoice(false)) _ = Run("Voice request", voice: true);
    }
    public bool StartTalkHold()
    {
        if (!CanStart || !CanUseVoice(false)) return false;
        _ = Run("Voice request", voice: true, shortcut: true);
        return hold != null;
    }
    public void ReleaseTalk()
    {
        if (hold == null) return;
        run?.FinishHold(); hold.TrySetResult(true); hold = null;
    }
    public void Stop()
    {
        if (run == null) return;
        SetStatus("Stopping"); request = null;
        hold?.TrySetResult(false); hold = null;
        run.Stop(); Activity();
    }
    void Decide(bool yes)
    {
        if (request == null) return;
        run?.Send(new { id = request, approve = yes && deadline > DateTime.Now });
        request = null; SetStatus("Working"); Activity();
    }
    void SetStatus(string label)
    {
        if (now == null) return;
        now.Status = label; status.Text = label;
        if (buddyLabel != null) buddyLabel.Text = label;
    }
    void Buddy()
    {
        if (!p.Buddy || App.Testing) return;
        buddyLabel = Txt(now!.Status, 13, "ink", true);
        buddy = new Window
        {
            Width = 155,
            Height = 46,
            AllowsTransparency = true,
            Background = Brushes.Transparent,
            WindowStyle = WindowStyle.None,
            ShowActivated = false,
            ShowInTaskbar = false,
            Topmost = true,
            ResizeMode = ResizeMode.NoResize,
            Left = SystemParameters.WorkArea.Right - 174,
            Top = SystemParameters.WorkArea.Bottom - 65,
            Content = Box(Row(DropMark(27), buddyLabel.Space(l: 7)), "surface", 7, 21, "line")
        };
        buddy.MouseLeftButtonDown += (_, _) => Reveal();
        buddy.Show();
    }

    public async Task Run(string text, bool voice = false, bool liveMode = false, bool practice = false, bool shortcut = false)
    {
        if (!CanStart) return;
        var options = practice ? new Preferences() : p;
        if (options.Mode == "Background" && options.Target == "") { Settings("Privacy"); return; }
        if (!options.Has(options.Agent.Key)) { Settings("Models"); return; }
        bool ConfirmShare(string disclosure)
        {
            if (options.Demo) return true;
            var what = options.Target == "" ? "your primary display" : "only " + options.Target;
            string details = $"Share {what} and available app text with {options.Agent.Name} ({options.Model}) for this request?\n\n{Options.Hint(options.Mode)}";
            details += "\n\n" + disclosure;
            if (options.Vendor == "chatgpt") details += "\nPlanning uses your ChatGPT plan through Codex. Usage limits apply.";
            if (voice) details += "\nVoice goes to " + options.Speech + ".";
            if (liveMode) details += "\nGemini Live will continuously receive your microphone and shared view until you stop.";
            return MessageBox.Show(this, details + "\n\nEsc twice stops the task.", "Freefall · Confirm sharing", MessageBoxButton.OKCancel, MessageBoxImage.Information, MessageBoxResult.Cancel) == MessageBoxResult.OK;
        }
        var session = run = new Session();
        var entry = now = new Entry { Title = text, Mode = options.Mode, Model = options.Model };
        bool done = false;
        practicing = practice;
        live = liveMode; notice = reply = ""; draft.Text = "";
        elapsed.Restart(); clock.Start(); Refresh(); Buddy();
        try
        {
            if (shortcut)
            {
                hold = new(TaskCreationOptions.RunContinuationsAsynchronously);
                session.Record(Fail, buffer: true); SetStatus("Listening"); Refresh();
                if (!await hold.Task || session.Stopping) return;
                SetStatus("Starting"); Refresh();
            }
            if (options.Vendor == "chatgpt") SetStatus("Checking Codex");
            await session.Run(options, voice, liveMode, (kind, d) =>
            {
                string S(string key) => d.ValueKind == JsonValueKind.Object && d.TryGetProperty(key, out var v) ? v.ToString() : "";
                switch (kind)
                {
                    case "ready":
                        if (!ConfirmShare(S("disclosure")) || session.Stopping) { draft.Text = voice || liveMode ? "" : text; Stop(); return; }
                        session.Send(new { start = true, text, voice, live = liveMode });
                        SetStatus("Working"); break;
                    case "record":
                        if (shortcut) { session.SendHeldAudio(); SetStatus("Transcribing"); break; }
                        session.Record(Fail); SetStatus("Listening"); Refresh(); break;
                    case "live.state":
                        if (d.GetProperty("on").GetBoolean()) { session.Record(Fail); SetStatus("Listening"); Refresh(); }
                        else notice = S("error");
                        break;
                    case "live.transcript":
                        if (S("role") == "agent") reply = S("text");
                        else if (S("text") != "") entry.Title = S("text");
                        break;
                    case "speaker": session.Play(d); return;
                    case "live.activity": if (S("interrupted") == "True") session.Silence(); return;
                    case "computer.label.updated": if (request == null) SetStatus(S("label")); break;
                    case "say": reply = S("text"); if (p.Speak && !live) Options.Speak(reply); break;
                    case "task.updated":
                        if (!live)
                        {
                            if (voice && S("title") != "") entry.Title = S("title");
                            done = S("state") == "done";
                        }
                        break;
                    case "confirm.request":
                        request = S("confirm_id"); summary = S("summary");
                        deadline = DateTime.Now.AddSeconds(Math.Clamp(d.GetProperty("countdown_s").GetDouble(), 0, 60));
                        SetStatus("Waiting for you"); Reveal(); break;
                    case "expired": request = null; break;
                    case "step":
                        string verb = S("verb");
                        var title = verb switch { "move" => "Move pointer", "click" => "Click", "type" => "Type text", "say" => "Speak", "done" => "Finish", "press" => "Press key", _ => verb };
                        entry.Steps.Add(new Step { Id = S("id"), Label = title });
                        break;
                    case "result":
                        var step = entry.Steps.LastOrDefault(x => x.Id == S("id"));
                        if (step != null) step.Ok = d.GetProperty("ok").GetBoolean();
                        if (S("error") != "") notice = S("error");
                        break;
                    case "clock.report":
                        var action = entry.Steps.LastOrDefault(x => x.Id == S("cmd_id"));
                        if (action != null) action.Times = new[] { "obs", "net", "inf", "disp", "app", "fb" }.Select(k =>
                            d.TryGetProperty(k, out var n) && n.ValueKind == JsonValueKind.Number ? (double?)n.GetDouble() : null).ToArray();
                        break;
                    case "error": notice = Session.Redact(S("message"), p); break;
                }
                Activity();
            });
        }
        catch (OperationCanceledException)
        {
            if (!session.Stopping) notice = "The session timed out or stopped responding.";
        }
        catch (Exception e) { notice = e.Message; }
        finally
        {
            clock.Stop(); buddy?.Close(); buddy = null; buddyLabel = null;
            if (options.Vendor == "chatgpt" && !options.PlanReady && !voice && !liveMode) draft.Text = text;
            if (!closing) session.Dispose();
            entry.Seconds = elapsed.Elapsed.TotalSeconds;
            notice = Session.Redact(notice, p);
            entry.Status = done ? "Done" : notice != "" ? "Failed" : "Stopped";
            entry.Reply = notice != "" ? notice : reply;
            p.History.Insert(0, entry);
            if (p.History.Count > 100) p.History.RemoveAt(100);
            request = null; now = null; run = null; live = false; practicing = false; hold = null;
            if (!closing) { p.Save(); Refresh(); draft.Focus(); }
        }
    }
    void Fail(string why) { notice = why; Stop(); }
}
