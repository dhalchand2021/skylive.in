using System;
using System.IO;
using System.Linq;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Diagnostics;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Threading.Tasks;
using System.Speech.Recognition;
using System.Runtime.InteropServices;
using System.Net;
using System.Net.Sockets;

using System.Collections.Generic;
class Notch
{
    static string data =
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "Freefall");
    static string dir =
        File.Exists(Path.Combine(data, @"bin\freefall-windows.exe"))
            ? data
            : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Freefall");
    static string cfg = Path.Combine(data, "notch.dat"),
                  log = Path.Combine(Environment.CurrentDirectory, "notch-test.txt");
    static string[] providers = { "Offline", "OpenAI", "Gemini", "Anthropic", "OpenRouter", "OpenCode" }, defaults = {
        "", "gpt-4.1", "gemini-2.5-flash", "claude-sonnet-4-6", "anthropic/claude-sonnet-4.6", "mimo-v2.6-flash-free"
    };
    Window w;
    TextBox task, model;
    ComboBox provider, mode, target;
    PasswordBox secret;
    int vendor;
    string key = "", id = "";
    bool autoRun = true, readAloud;
    string spokenReply;
    System.Speech.Synthesis.SpeechSynthesizer narrator;
    bool open, busy, listening, testing, hot;
    SpeechRecognitionEngine speech;
    Process brain, client;
    volatile bool cancel;
    [DllImport("user32.dll")]
    static extern bool RegisterHotKey(IntPtr h, int n, uint mods, uint vk);
    [DllImport("user32.dll")]
    static extern bool SetWindowDisplayAffinity(IntPtr h, uint flags);
    T C<T>(string n)
        where T : FrameworkElement
    {
        return (T)w.FindName(n);
    }
    void Show(string n, bool v)
    {
        C<FrameworkElement>(n).Visibility = v ? Visibility.Visible : Visibility.Collapsed;
    }
    void Click(string n, Action a)
    {
        C<Button>(n).Click += (s, e) => a();
    }
    void Say(string s)
    {
        C<TextBlock>("status").Text = s;
    }
    void Expand(bool b)
    {
        open = b;
        w.Width = b ? 408 : 164;
        w.Left = Math.Round((SystemParameters.PrimaryScreenWidth - w.Width) / 2);
        w.Top = SystemParameters.WorkArea.Top;
        Show("panel", b);
        if (b)
        {
            w.Activate();
            if (!busy)
                Apps();
        }
    }
    const string DesktopGuide = "Entire display (guide only)";
    void Apps()
    {
        var old = target.SelectedItem as string;
        var names = new SortedSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var p in Process.GetProcesses())
            try
            {
                if (p.MainWindowHandle != IntPtr.Zero && p.Id != Process.GetCurrentProcess().Id &&
                    Regex.IsMatch(p.ProcessName, @"^[\w .-]+$") &&
                    !Regex.IsMatch(p.ProcessName, "^(WindowsTerminal|ApplicationFrameHost)$", RegexOptions.IgnoreCase))
                    names.Add(p.ProcessName);
            }
            catch
            {
            }
            finally
            {
                p.Dispose();
            }
        names.Add(DesktopGuide);
        target.ItemsSource = names;
        target.SelectedItem = old;
    }
    void Home()
    {
        Show("prefs", false);
        Show("main", true);
        Show("options", vendor > 0);
        Show("demo", vendor == 0);
        C<TextBlock>("hint").Text =
            (vendor == 0 ? "Offline  ·  Try “open calculator”, “open notepad” or “what time is it”. Add an API key " +
                               "in Settings for AI tasks."
                         : providers[vendor] + "  ·  " + id + "\nSelect a running app. Press Esc twice to stop.");
        Say((hot ? "Ctrl + Alt + F to speak. " : "Click Speak. ") +
            (autoRun ? "Clear commands run after a pause." : "Review, then run."));
    }
    void Prefs()
    {
        Show("main", false);
        Show("prefs", true);
        provider.SelectedIndex = vendor;
        model.Text = id;
        secret.Password = key;
        C<CheckBox>("auto").IsChecked = autoRun;
        C<CheckBox>("read").IsChecked = readAloud;
        Say("English dictation uses your Windows microphone.");
    }
    void Save()
    {
        int n = provider.SelectedIndex;
        string m = model.Text.Trim(), k = secret.Password.Trim();
        if (n > 0 && (!Regex.IsMatch(m, @"^[a-zA-Z0-9./:_-]+$") || k.Length == 0))
        {
            Say("Enter a model ID and an API key.");
            return;
        }
        if (n == 0)
            m = k = "";
        autoRun = C<CheckBox>("auto").IsChecked == true;
        readAloud = C<CheckBox>("read").IsChecked == true;
        Directory.CreateDirectory(data);
        File.WriteAllBytes(cfg, ProtectedData.Protect(
                                    Encoding.UTF8.GetBytes(n + "\n" + m + "\n" + k + "\n" + autoRun + "\n" + readAloud),
                                    null, DataProtectionScope.CurrentUser));
        vendor = n;
        id = m;
        key = k;
        secret.Clear();
        Home();
        Say("Settings saved.");
    }
    void Listen(bool on)
    {
        listening = on;
        C<TextBlock>("micLabel").Text = on ? "Cancel" : "Speak";
        C<TextBlock>("brand").Text = on ? "■ Stop mic" : session ? "■ Stop" : "Freefall";
        foreach (string n in new[] { "settings", "run", "demo", "grid" })
            C<Button>(n).IsEnabled = !on;
    }
    static Grammar Commands()
    {
        var commands = new List<string> { "open calculator", "open notepad",       "what time is it",
                                          "open settings",   "open file explorer", "show grid",
                                          "hide grid",       "stop listening",     "click here" };
        foreach (string word in digits)
        {
            commands.Add("zoom " + word);
            commands.Add("point " + word);
        }
        return new Grammar(new Choices(commands.ToArray()));
    }
    void Speak(string text)
    {
        if (!readAloud || testing || string.IsNullOrWhiteSpace(text))
            return;
        try
        {
            if (narrator == null)
                narrator = new System.Speech.Synthesis.SpeechSynthesizer();
            narrator.SpeakAsyncCancelAll();
            narrator.SpeakAsync(text.Substring(0, Math.Min(text.Length, 600)));
        }
        catch
        {
            Say(text + " (Voice playback unavailable.)");
        }
    }
    // Explicit local navigation. No screen pixels or model requests are used here.
    Window grid;
    Rect area;
    int depth, sessionVersion;
    bool session, cancelling;
    DateTime pointUntil;
    [StructLayout(LayoutKind.Sequential)]
    struct Pos
    {
        public int X, Y;
    }
    Pos lastPoint;
    [DllImport("user32.dll")]
    static extern bool GetCursorPos(out Pos point);
    static readonly string[] digits = { "one", "two", "three", "four", "five", "six", "seven", "eight", "nine" };
    [DllImport("user32.dll")]
    static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")]
    static extern void mouse_event(uint flags, uint x, uint y, uint data, UIntPtr extra);
    static Rect Cell(Rect parent, int i)
    {
        double dx = parent.Width / 3, dy = parent.Height / 3;
        return new Rect(parent.X + i % 3 * dx, parent.Y + i / 3 * dy, dx, dy);
    }
    void ClearGrid()
    {
        if (grid != null)
            grid.Close();
        grid = null;
    }
    void DrawGrid()
    {
        ClearGrid();
        var cells = new System.Windows.Controls.Primitives.UniformGrid { Columns = 3, Rows = 3 };
        for (int i = 0; i < 9; i++)
        {
            var number = new TextBlock { Text = (i + 1).ToString(),
                                         FontSize = depth > 1 ? 12 : 20,
                                         Foreground = System.Windows.Media.Brushes.White,
                                         FontWeight = FontWeights.Bold,
                                         HorizontalAlignment = HorizontalAlignment.Center,
                                         VerticalAlignment = VerticalAlignment.Center };
            var label = new Border { CornerRadius = new CornerRadius(7),
                                     Background = new System.Windows.Media.SolidColorBrush(
                                         System.Windows.Media.Color.FromArgb(195, 25, 29, 44)),
                                     Child = number,
                                     HorizontalAlignment = HorizontalAlignment.Center,
                                     VerticalAlignment = VerticalAlignment.Center,
                                     Padding = new Thickness(depth > 1 ? 2 : 7, 1, depth > 1 ? 2 : 7, 1) };
            cells.Children.Add(new Border { BorderThickness = new Thickness(1),
                                            BorderBrush = System.Windows.Media.Brushes.Coral, Child = label });
        }
        grid = new Window { WindowStyle = WindowStyle.None,
                            AllowsTransparency = true,
                            ResizeMode = ResizeMode.NoResize,
                            Background = System.Windows.Media.Brushes.Transparent,
                            ShowActivated = false,
                            ShowInTaskbar = false,
                            Topmost = true,
                            Left = area.X,
                            Top = area.Y,
                            Width = area.Width,
                            Height = area.Height,
                            Content = cells };
        grid.Show();
        w.Topmost = false;
        w.Topmost = true;
    }
    bool Navigate(string t)
    {
        if (t == "click here")
        {
            Pos current;
            if (DateTime.UtcNow < pointUntil && GetCursorPos(out current) && current.X == lastPoint.X &&
                current.Y == lastPoint.Y)
            {
                pointUntil = DateTime.MinValue;
                mouse_event(2, 0, 0, 0, UIntPtr.Zero);
                mouse_event(4, 0, 0, 0, UIntPtr.Zero);
            }
            else
            {
                Expand(true);
                Say("Point to a grid cell first. Click expires after 12 seconds or if the pointer moves.");
            }
            return true;
        }
        pointUntil = DateTime.MinValue;
        if (t == "show grid")
        {
            area = new Rect(0, 0, SystemParameters.PrimaryScreenWidth, SystemParameters.PrimaryScreenHeight);
            depth = 0;
            DrawGrid();
            Expand(false);
            return true;
        }
        if (grid == null)
            return false;
        if (t == "hide grid" || t == "stop listening")
        {
            EndSession();
            return true;
        }
        var parts = t.Split(' ');
        int i = parts.Length == 2 ? Array.IndexOf(digits, parts[1]) : -1;
        if (parts.Length == 2 && Regex.IsMatch(parts[1], "^[1-9]$"))
            i = int.Parse(parts[1]) - 1;
        if (i >= 0 && (parts[0] == "zoom" || parts[0] == "point"))
        {
            area = Cell(area, i);
            if (parts[0] == "zoom" && depth < 2)
            {
                depth++;
                DrawGrid();
                Expand(false);
                return true;
            }
            var pt = grid.PointToScreen(
                new Point(grid.ActualWidth * ((i % 3) + 0.5) / 3, grid.ActualHeight * ((i / 3) + 0.5) / 3));
            ClearGrid();
            Expand(false);
            if (SetCursorPos((int)Math.Round(pt.X), (int)Math.Round(pt.Y)) && GetCursorPos(out lastPoint))
                pointUntil = DateTime.UtcNow.AddSeconds(12);
            return true;
        }
        ClearGrid();
        Say("Grid closed. Say show grid to start again.");
        return true;
    }
    void EndSession()
    {
        pointUntil = DateTime.MinValue;
        session = false;
        C<TextBlock>("brand").Text = "Freefall";
        sessionVersion++;
        ClearGrid();
        C<Button>("session").Content = "Voice session";
        if (listening && speech != null)
        {
            cancelling = true;
            speech.RecognizeAsyncCancel();
        }
        if (narrator != null)
            narrator.SpeakAsyncCancelAll();
        if (busy)
            Stop();
        Say("Stopped.");
    }
    async void NextTurn()
    {
        if (!session || busy || listening)
            return;
        int version = ++sessionVersion;
        await Task.Delay(550);
        while (session && version == sessionVersion && narrator != null &&
               narrator.State == System.Speech.Synthesis.SynthesizerState.Speaking)
            await Task.Delay(150);
        if (session && version == sessionVersion && !busy && !listening)
            Mic();
    }
    void BeginSession()
    {
        if (session || listening || busy)
        {
            EndSession();
            return;
        }
        session = true;
        sessionVersion++;
        C<Button>("session").Content = "End session";
        Mic();
    }
    void VoiceResult(RecognitionResult result)
    {
        task.Text = result.Text;
        if (result.Text.TrimEnd('.').ToLowerInvariant() == "stop listening")
        {
            EndSession();
            return;
        }
        if (!autoRun || result.Confidence < 0.72f)
        {
            EndSession();
            Expand(true);
            Say("Review the words, then press Run command.");
            return;
        }
        Run();
        NextTurn();
    }
    void Mic()
    {
        if (busy)
            return;
        if (listening)
        {
            speech.RecognizeAsyncCancel();
            return;
        }
        if (narrator != null)
            narrator.SpeakAsyncCancelAll();
        if (!session || open)
        {
            Expand(true);
            Home();
        }
        try
        {
            if (speech == null)
            {
                speech = new SpeechRecognitionEngine(new System.Globalization.CultureInfo("en-US"));
                speech.LoadGrammar(Commands());
                speech.LoadGrammar(new DictationGrammar());
                speech.InitialSilenceTimeout = TimeSpan.FromSeconds(7);
                speech.EndSilenceTimeout = TimeSpan.FromMilliseconds(950);
                speech.SpeechHypothesized += (sender, hyp) =>
                    w.Dispatcher.BeginInvoke(new Action(() =>
                                                        {
                                                            if (listening && open)
                                                                Say("Hearing… " + hyp.Result.Text);
                                                        }));
                speech.RecognizeCompleted += (s, e) => w.Dispatcher.BeginInvoke(
                    new Action(() =>
                               {
                                   Listen(false);
                                   speech.SetInputToNull();
                                   if (e.Cancelled || cancelling)
                                   {
                                       EndSession();
                                       return;
                                   }
                                   if (e.Error != null || e.Result == null)
                                   {
                                       EndSession();
                                       Say("I didn’t catch that. Check your microphone and try again.");
                                       return;
                                   }
                                   VoiceResult(e.Result);
                               }));
            }
            cancelling = false;
            speech.SetInputToDefaultAudioDevice();
            Listen(true);
            Say("Listening… speak now, then pause.");
            speech.RecognizeAsync(RecognizeMode.Single);
        }
        catch (Exception e)
        {
            if (speech != null)
            {
                speech.Dispose();
                speech = null;
            }
            Listen(false);
            EndSession();
            Say("Microphone unavailable. " + e.Message);
        }
    }
    void Run()
    {
        string t = task.Text.Trim();
        if (t == "")
        {
            Say("Click Speak or type a command first.");
            return;
        }
        if (Navigate(t.TrimEnd('.', '?', '!').ToLowerInvariant()))
            return;
        string app = null;
        switch (t.TrimEnd('.', '?', '!').ToLowerInvariant())
        {
        case "open notepad":
            app = "notepad.exe";
            break;
        case "open calculator":
            app = "calc.exe";
            break;
        case "open file explorer":
            app = "explorer.exe";
            break;
        case "open settings":
            EndSession();
            Prefs();
            return;
        case "what time is it":
            Say(DateTime.Now.ToShortTimeString());
            Speak(DateTime.Now.ToShortTimeString());
            return;
        }
        if (app != null)
        {
            Process.Start(
                Path.Combine(Environment.GetFolderPath(app == "explorer.exe" ? Environment.SpecialFolder.Windows
                                                                             : Environment.SpecialFolder.System),
                             app));
            Expand(false);
            return;
        }
        if (vendor == 0)
        {
            Say("That needs a model. Add your provider and key in Settings.");
            return;
        }
        if (target.SelectedItem == null)
        {
            Apps();
            Say("Choose an open app to share, then run again.");
            return;
        }
        if ((string)target.SelectedItem == DesktopGuide && mode.SelectedIndex == 1)
        {
            Say("Choose Dry-run for whole-screen guidance. Background actions require one app.");
            return;
        }
        Work(false);
    }
    string token, url;
    Process Start(string path, string args, bool ai)
    {
        var i = new ProcessStartInfo(Path.Combine(dir, path), args) { WorkingDirectory = dir,
                                                                      UseShellExecute = false,
                                                                      CreateNoWindow = true,
                                                                      RedirectStandardOutput = true,
                                                                      RedirectStandardError = true,
                                                                      RedirectStandardInput = true,
                                                                      StandardOutputEncoding = Encoding.UTF8,
                                                                      StandardErrorEncoding = Encoding.UTF8 };
        foreach (var k in i.EnvironmentVariables.Keys.Cast<string>().ToArray())
            if (Regex.IsMatch(k, "^(FREEFALL_|OPENAI_|ANTHROPIC_|GEMINI_|OPENROUTER_|GOOGLE_API_KEY|CLAUDE_API_KEY)",
                              RegexOptions.IgnoreCase))
                i.EnvironmentVariables.Remove(k);
        i.EnvironmentVariables["FREEFALL_OWNER_TOKEN"] = token;
        i.EnvironmentVariables["FREEFALL_OWNER_BRAIN"] = url;
        if (providers[vendor] == "OpenCode")
        {
            i.EnvironmentVariables["FREEFALL_OPENAI_COMPATIBLE_BASE_URL"] = "https://opencode.ai/inference/openai/v1";
            if (ai)
                i.EnvironmentVariables["OPENAI_COMPATIBLE_API_KEY"] = key;
        }
        else if (ai)
            i.EnvironmentVariables[providers[vendor].ToUpperInvariant() + "_API_KEY"] = key;
        return Process.Start(i);
    }
    void Kill(Process p)
    {
        try
        {
            if (p != null && !p.HasExited)
                p.Kill();
        }
        catch
        {
        }
    }
    void Stop()
    {
        cancel = true;
        Kill(client);
        Kill(brain);
    }
    string Client(string args)
    {
        if (cancel)
            throw new OperationCanceledException();
        client = Start(@"bin\freefall-windows.exe", "--brain " + url + " " + args, false);
        var a = client.StandardOutput.ReadToEndAsync();
        var b = client.StandardError.ReadToEndAsync();
        if (cancel)
            Kill(client);
        if (!client.WaitForExit(95000))
            throw new Exception("Task timed out.");
        string output = a.Result + "\n" + b.Result;
        if (client.ExitCode != 0)
            throw new Exception(output.Trim());
        return output;
    }
    static string Quote(string t)
    {
        return "\"" +
               Regex.Replace(t, @"(\\*)(\""|$)",
                             m => new string('\\', m.Groups[1].Length * 2) + (m.Groups[2].Length > 0 ? "\\\"" : "")) +
               "\"";
    }
    string Execute(bool demo, string text, string app, bool act)
    {
        var l = new TcpListener(IPAddress.Loopback, 0);
        l.Start();
        int port = ((IPEndPoint)l.LocalEndpoint).Port;
        l.Stop();
        url = "ws://127.0.0.1:" + port + "/v1/session";
        byte[] bytes = new byte[32];
        using (var rng = RandomNumberGenerator.Create()) rng.GetBytes(bytes);
        token = BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();
        brain = Start(
            @"brain\python\python.exe",
            "-I -B -m freefall.cli serve --host 127.0.0.1 --port " + port + " --only-named-hosted --provider " +
                (demo ? "fake:demo --decider fake --stt fake:search"
                      : (providers[vendor] == "OpenCode" ? "openai-compatible" : providers[vendor].ToLowerInvariant()) +
                            ":" + id),
            !demo);
        var err = brain.StandardError.ReadToEndAsync();
        brain.BeginOutputReadLine();
        for (int j = 0; j < 160; j++)
        {
            if (cancel)
                throw new OperationCanceledException();
            if (brain.HasExited)
                throw new Exception(err.Result);
            try
            {
                using (var c = new TcpClient("127.0.0.1", port)) break;
            }
            catch
            {
                Thread.Sleep(100);
            }
        }
        // Verify the owner proof and discover recipients before allowing real capture.
        string probe = Client("--fake");
        if (!probe.Contains("brain verified:"))
            throw new Exception("Could not verify the local Freefall service.");
        string services = probe.Split('\n').First(x => x.StartsWith("hosted services"));

        bool desktop = app == DesktopGuide;
        if (!demo)
        {
            if (testing)
                return services;
            if (services.StartsWith("hosted services: none"))
                throw new Exception("Check your provider configuration.");
            bool yes = w.Dispatcher.Invoke(
                () => MessageBox.Show(
                          w,
                          services +
                              (desktop ? "\n\nShare your ENTIRE display, visible app text and command with these " +
                                             "services? Close private windows first.\n\n"
                                       : "\n\nShare screenshots and app text from " + app +
                                             (" and your command with these services? Freefall targets the topmost " +
                                              "instance of this app.\n\n")) +
                              (act ? "Allow clicks and typing in " + app + " for this task?"
                                   : "Preview only. No clicks or typing.") +
                              "\n\n" + text,
                          "Freefall • Confirm task", MessageBoxButton.YesNo, MessageBoxImage.Question,
                          MessageBoxResult.No) == MessageBoxResult.Yes);
            if (!yes || cancel || brain.HasExited)
                return "Cancelled. No screen shared.";
            w.Dispatcher.Invoke(() =>
                                {
                                    Say("Running… press Esc twice to stop.");
                                    Expand(false);
                                });
        }
        var output =
            Client((demo      ? "--fake"
                    : desktop ? "--yes --mode guide"
                              : "--yes --private " + Quote(app) + " --mode " + (act ? "background" : "dry-run")) +
                   " --seconds 80 --text " + Quote(text));
        var lines = output.Split('\n')
                        .Where(x => x.StartsWith("say: ") || x.StartsWith("stopped:"))
                        .Select(x => Regex.Replace(x, "^say: ", ""));
        spokenReply = string.Join(" ", lines);
        return (demo ? "Offline demo complete. " : "") + (lines.Any() ? string.Join("\n", lines) : output.Trim());
    }
    async void Work(bool demo)
    {
        if (busy)
            return;
        if (!File.Exists(Path.Combine(dir, @"bin\freefall-windows.exe")) ||
            !File.Exists(Path.Combine(dir, @"brain\python\python.exe")))
        {
            Say("Install Freefall for Windows first. See the README for setup.");
            if (testing)
            {
                File.AppendAllText(log, "Missing Freefall");
                w.Close();
            }
            return;
        }
        busy = true;
        cancel = false;
        C<TextBlock>("brand").Text = "■ Stop task";
        Show("stop", true);
        foreach (string n in new[] { "settings", "mic", "run", "demo", "options", "task" })
            C<FrameworkElement>(n).IsEnabled = false;
        Say("Starting Freefall…");
        string text = demo ? "Show me a dry run" : task.Text.Trim(), app = target.SelectedItem as string;
        bool act = mode.SelectedIndex == 1;
        string result;
        spokenReply = null;
        try
        {
            result = await Task.Run(() => Execute(demo, text, app, act));
        }
        catch (Exception e)
        {
            result = "Freefall could not finish. " + e.Message;
            if (key.Length > 0)
                result = result.Replace(key, "[hidden]");
        }
        finally
        {
            Kill(client);
            Kill(brain);
        }
        busy = false;
        C<TextBlock>("brand").Text = "Freefall";
        Show("stop", false);
        foreach (string n in new[] { "settings", "mic", "run", "demo", "options", "task" })
            C<FrameworkElement>(n).IsEnabled = true;
        Expand(true);
        Say(cancel ? "Stopped." : result);
        if (!cancel)
            Speak(spokenReply);
        if (!cancel && session)
            NextTurn();
        if (testing)
        {
            File.AppendAllText(log, result);
            w.Close();
        }
    }
    void StyleMode()
    {
        foreach (var n in new[] { "dry", "act" })
            C<Button>(n).Background =
                (System.Windows.Media.Brush) new System.Windows.Media.BrushConverter().ConvertFromString(
                    (mode.SelectedIndex == 0) == (n == "dry") ? "#353740" : "#15161B");
        C<TextBlock>("explain").Text = mode.SelectedIndex == 0
                                           ? "Previews actions without clicking or typing."
                                           : "Works inside the selected app. Your pointer stays put.";
    }
    void Init()
    {
        using (var s = Assembly.GetExecutingAssembly().GetManifestResourceStream("ui.xaml")) w =
            (Window)XamlReader.Load(s);
        task = C<TextBox>("task");
        task.TextChanged += (s, e) => Show("placeholder", task.Text.Length == 0);
        provider = C<ComboBox>("provider");
        mode = C<ComboBox>("mode");
        target = C<ComboBox>("target");
        model = C<TextBox>("model");
        secret = C<PasswordBox>("secret");
        provider.ItemsSource = providers;
        provider.SelectionChanged += (s, e) =>
        {
            if (provider.SelectedIndex >= 0)
            {
                model.Text = defaults[provider.SelectedIndex];
                secret.Clear();
            }
        };
        mode.ItemsSource = new[] { "Dry-run", "Background" };
        mode.SelectedIndex = 0;
        StyleMode();
        Click("dry", () =>
                     {
                         mode.SelectedIndex = 0;
                         StyleMode();
                     });
        Click("act", () =>
                     {
                         mode.SelectedIndex = 1;
                         StyleMode();
                     });
        target.DropDownOpened += (s, e) => Apps();
        if (!testing && File.Exists(cfg))
            try
            {
                var data = Encoding.UTF8
                               .GetString(ProtectedData.Unprotect(File.ReadAllBytes(cfg), null,
                                                                  DataProtectionScope.CurrentUser))
                               .Split('\n');
                id = data[1];
                key = data[2];
                vendor = int.Parse(data[0]);
                autoRun = data.Length < 4 || data[3] == "True";
                readAloud = data.Length >= 5 && data[4] == "True";
            }
            catch
            {
                vendor = 0;
            }
        Click("toggle", () =>
                        {
                            if (busy || session || listening || grid != null)
                                EndSession();
                            else
                                Expand(!open);
                        });
        Click("session", BeginSession);
        Click("grid", () =>
                      {
                          if (busy || listening)
                              return;
                          Navigate("show grid");
                          BeginSession();
                      });
        Click("hide", () => Expand(false));
        Click("mic", () =>
                     {
                         if (session || listening)
                             EndSession();
                         else
                             Mic();
                     });
        Click("run", Run);
        Click("demo", () => Work(true));
        Click("stop", EndSession);
        Click("settings", () =>
                          {
                              EndSession();
                              Prefs();
                          });
        Click("save", Save);
        Click("back", Home);
        Click("quit", () => w.Close());
        task.KeyDown += (s, e) =>
        {
            if (e.Key == System.Windows.Input.Key.Enter && !busy && !listening)
            {
                e.Handled = true;
                Run();
            }
        };
        w.PreviewKeyDown += (s, e) =>
        {
            if (e.Key == System.Windows.Input.Key.Escape)
            {
                if (session || busy || listening || grid != null)
                    EndSession();
                else
                    Expand(false);
            }
        };
        w.Closed += (s, e) =>
        {
            EndSession();
            if (speech != null)
                speech.Dispose();
            if (narrator != null)
                narrator.Dispose();
        };
        w.SourceInitialized += (s, e) =>
        {
            var h = new WindowInteropHelper(w).Handle;
            SetWindowDisplayAffinity(h, 17);
            hot = !testing && RegisterHotKey(h, 79, 0x4003, 70);
            HwndSource.FromHwnd(h).AddHook(delegate(IntPtr a, int msg, IntPtr wp, IntPtr lp, ref bool handled) {
                if (msg == 0x312)
                {
                    handled = true;
                    if (session || busy || listening || grid != null)
                        EndSession();
                    else
                        Mic();
                }
                return IntPtr.Zero;
            });
            Expand(false);
            Home();
        };
        // Offline smoke test uses synthetic speech and the bundled fake provider.
        if (testing)
            w.Loaded += async (s, e) =>
            {
                await Task.Delay(400);
                Expand(true);
                Prefs();
                Home();
                if (testing)
                {
                    vendor = 1;
                    id = defaults[1];
                    Home();
                    await Task.Delay(450);
                    w.UpdateLayout();

                    var bmp = new System.Windows.Media.Imaging.RenderTargetBitmap(
                        408, 530, 96, 96, System.Windows.Media.PixelFormats.Pbgra32);
                    bmp.Render(w);
                    var enc = new System.Windows.Media.Imaging.PngBitmapEncoder();
                    enc.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(bmp));
                    using (var fs = File.Create(Path.Combine(Environment.CurrentDirectory, "notch-preview.png")))
                        enc.Save(fs);
                    vendor = 0;
                    id = "";
                    Home();
                }
                var testCell = Cell(new Rect(0, 0, 900, 600), 8);
                if (testCell.X != 600 || testCell.Y != 400 || testCell.Width != 300)
                    throw new Exception("Grid geometry failed");
                task.Text = "what time is it";
                Run();
                File.WriteAllText(log, "Shortcut " + hot + " UI " + w.Width + " " + C<TextBlock>("status").Text + "\n");
                try
                {
                    using (var sp = new SpeechRecognitionEngine(new System.Globalization.CultureInfo("en-US")))
                    {
                        sp.LoadGrammar(new DictationGrammar());
                        sp.LoadGrammar(Commands());
                        foreach (string phrase in new[] { "open calculator", "zoom five", "point three", "click here",
                                                          "stop listening" })
                            using (var stream = new MemoryStream()) using (
                                var synth = new System.Speech.Synthesis.SpeechSynthesizer())
                            {
                                synth.SetOutputToWaveStream(stream);
                                synth.Speak(phrase);
                                synth.SetOutputToNull();
                                stream.Position = 0;

                                sp.SetInputToWaveStream(stream);
                                var result = sp.Recognize();
                                sp.SetInputToNull();
                                File.AppendAllText(log,
                                                   "Voice: " + (result == null ? "unrecognized" : result.Text) + "\n");
                            }
                        File.AppendAllText(log, "Synthetic speech test finished\n");
                    }
                }
                catch (Exception ex)
                {
                    File.AppendAllText(log, ex.Message + "\n");
                }
                vendor = Array.IndexOf(providers, "OpenCode");
                id = defaults[vendor];
                key = "offline-placeholder";
                try
                {
                    File.AppendAllText(log, await Task.Run(() => Execute(false, "", "", false)) + "\n");
                }
                catch (Exception ex)
                {
                    File.AppendAllText(log, ex.Message + "\n");
                }
                finally
                {
                    Kill(brain);
                    vendor = 0;
                    key = id = "";
                }
                Work(true);
            };
    }
    [STAThread]
    static void Main(string[] args)
    {
        bool test = args.Contains("--test");
        bool first;
        using (var mutex = new Mutex(true, "Local\\FreefallNotch" + (test ? "Test" : ""), out first))
        {
            if (!first)
            {
                if (!test)
                    try
                    {
                        EventWaitHandle.OpenExisting("Local\\FreefallShow").Set();
                    }
                    catch
                    {
                    }
                return;
            }
            try
            {
                var app = new Application();
                var n = new Notch { testing = test };
                n.Init();
                if (!test)
                {
                    var signal = new EventWaitHandle(false, EventResetMode.AutoReset, "Local\\FreefallShow");
                    ThreadPool.RegisterWaitForSingleObject(
                        signal, (o, t) => n.w.Dispatcher.BeginInvoke(new Action(() => n.Expand(true))), null, -1,
                        false);
                }
                app.DispatcherUnhandledException += (s, e) =>
                {
                    e.Handled = true;
                    n.Say(e.Exception.Message);
                };
                app.Run(n.w);
            }
            catch (Exception e)
            {
                if (test)
                    File.WriteAllText(log, e.ToString());
                else
                    MessageBox.Show(e.Message, "Freefall Notch");
            }
        }
    }
}
