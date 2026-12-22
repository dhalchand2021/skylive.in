namespace Freefall;

// Setup and Settings share one sign-in control. Codex owns the browser flow,
// credential storage and account selection. Only a status word crosses stdout.
sealed class ChatGPTPlan : StackPanel
{
    readonly Preferences preferences;
    readonly TextBlock status = Txt("", 14, "ink", true);
    readonly StackPanel actions = Row();
    CancellationTokenSource? pending;

    public ChatGPTPlan(Preferences p)
    {
        preferences = p;
        p.PlanReady = false;
        Children.Add(status.Space(t: 6, b: 4));
        Children.Add(Txt("Planning uses your Codex allowance. No API key required. Voice and Live use separate services.", 13, "sub"));
        Children.Add(actions.Space(t: 6, b: 4));
        Loaded += (_, _) => _ = Refresh(false);
        Unloaded += (_, _) => pending?.Cancel();
    }

    internal static string Message(string state) => state switch
    {
        "chatgpt" => "Signed in with ChatGPT through Codex.",
        "api-key" => "Codex is using an API key. Sign in with ChatGPT to use your plan.",
        "signed-out" => "Sign in to Codex with your ChatGPT account.",
        "missing" => "No trusted Codex CLI found. Install Codex or choose an OpenAI-signed codex.exe.",
        "outdated" => "Use the updated Windows package with the ChatGPT plan provider.",
        "timeout" => "Codex took too long. Check your sign-in and try again.",
        "cancelled" => "Sign-in cancelled.",
        _ => "Could not verify your Codex sign-in. Update Codex and try again."
    };

    internal static void Configure(ProcessStartInfo start, Preferences p)
    {
        string? path = p.CodexPath.Length > 0 ? p.CodexPath : Environment.GetEnvironmentVariable("FREEFALL_CODEX_BIN");
        if (!string.IsNullOrWhiteSpace(path)) start.Environment["FREEFALL_CODEX_BIN"] = path;
    }

    internal static async Task<string> Check(Preferences p, bool login, CancellationToken cancellation)
    {
        p.PlanReady = false;
        if (App.Testing) return "signed-out";
        var root = Path.GetDirectoryName(Session.Python)!;
        if (!File.Exists(Path.Combine(root, @"Lib\site-packages\freefall\providers\windows_codex.py"))) return "outdated";
        var start = Session.StartInfo(Session.Python, "-I", "-B", "-m", "freefall.providers.windows_codex", login ? "login" : "status");
        Configure(start, p);
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        deadline.CancelAfter(TimeSpan.FromSeconds(login ? 210 : 40));
        try
        {
            using var process = Process.Start(start) ?? throw new IOException("Unable to check Codex.");
            process.StandardInput.Close();
            try
            {
                var output = process.StandardOutput.ReadToEndAsync(deadline.Token);
                process.BeginErrorReadLine();
                await process.WaitForExitAsync(deadline.Token);
                string state = (await output).Trim();
                if (process.ExitCode != 0) return "unknown";
                p.PlanReady = state == "chatgpt";
                return state;
            }
            finally
            {
                if (!process.HasExited) process.Kill(entireProcessTree: true);
            }
        }
        catch (OperationCanceledException) when (!cancellation.IsCancellationRequested) { return "timeout"; }
        catch (Exception error) when (error is IOException or System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            return "unknown";
        }
    }

    async Task Refresh(bool login)
    {
        if (pending != null) return;
        using var cancel = pending = new CancellationTokenSource();
        actions.Children.Clear();
        status.Text = login ? "Finish signing in with ChatGPT in your browser." : "Checking Codex sign-in…";
        if (login) actions.Children.Add(Link("Cancel sign-in", cancel.Cancel));
        string state;
        try { state = await Check(preferences, login, cancel.Token); }
        catch (OperationCanceledException) { state = "cancelled"; }
        finally { pending = null; }
        if (!IsLoaded) return;
        status.Text = Message(state);
        status.Foreground = B(state == "chatgpt" ? "ok" : "ink");
        actions.Children.Clear();
        if (state == "missing")
            actions.Children.Add(Btn("Install guide", () => Process.Start(new ProcessStartInfo("https://developers.openai.com/codex/windows/") { UseShellExecute = true }), "track"));
        else if (state != "chatgpt" && state != "outdated")
            actions.Children.Add(Btn("Sign in with ChatGPT", () =>
            {
                if (state == "api-key" && MessageBox.Show("Signing in changes the account used by your Codex CLI. Continue?",
                    "ChatGPT plan", MessageBoxButton.OKCancel, MessageBoxImage.Information, MessageBoxResult.Cancel) != MessageBoxResult.OK) return;
                _ = Refresh(true);
            }, "action", "white"));
        actions.Children.Add(Link("Check again", () => _ = Refresh(false)).Space(l: 5));
        actions.Children.Add(Link("Locate CLI", Choose));
        if (preferences.CodexPath.Length > 0) actions.Children.Add(Link("Auto", () =>
        {
            preferences.CodexPath = "";
            _ = Refresh(false);
        }).Named("Use automatic Codex discovery"));
    }

    void Choose()
    {
        var picker = new Microsoft.Win32.OpenFileDialog { Title = "Locate the signed Codex CLI", Filter = "Codex CLI|codex.exe" };
        if (picker.ShowDialog(Window.GetWindow(this)) != true) return;
        preferences.CodexPath = picker.FileName;
        _ = Refresh(false);
    }
}
