using System.Runtime.InteropServices;
using System.Windows.Interop;
using System.Windows.Threading;
using Forms = System.Windows.Forms;

namespace Freefall;

public partial class App : Application
{
    public static bool Testing;
    static Mutex? single;
    Forms.NotifyIcon? tray;
    PanelWindow? panel;
    public static bool TalkBound, AskBound;
    IntPtr hwnd;
    bool held;
    [DllImport("user32.dll")] static extern bool RegisterHotKey(IntPtr h, int id, uint modifiers, uint key);
    [DllImport("user32.dll")] static extern bool UnregisterHotKey(IntPtr h, int id);
    [DllImport("user32.dll")] static extern short GetAsyncKeyState(int key);

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        Testing = e.Args.Contains("--smoke-test");
        if (!Testing)
        {
            single = new Mutex(true, @"Local\Freefall.Desktop", out var created);
            if (!created) { MessageBox.Show("Freefall is running. Click the orange drop in the system tray.", "Freefall"); Shutdown(); return; }
        }
        Preferences p;
        try { p = Testing ? new Preferences { Theme = "Light" } : Preferences.Load(); }
        catch (Exception ex) { MessageBox.Show("Could not open the encrypted Freefall profile. " + ex.Message); Shutdown(1); return; }
        Palette(p.Theme);
        panel = new PanelWindow(p);
        MainWindow = panel;
        hwnd = new WindowInteropHelper(panel).EnsureHandle();
        if (Testing) { Smoke(panel, p); return; }
        bool practice = false;
        if (!p.Setup)
        {
            var setup = new Setup(p);
            if (setup.ShowDialog() != true) { Quit(); return; }
            practice = setup.Practice;
        }
        HwndSource.FromHwnd(hwnd).AddHook(Keys);
        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Ask Freefall", null, (_, _) => panel.Reveal());
        menu.Items.Add("History", null, (_, _) => panel.History());
        menu.Items.Add("Settings", null, (_, _) => panel.Settings());
        menu.Items.Add("Stop", null, (_, _) => panel.Stop());
        menu.Items.Add("Quit Freefall", null, (_, _) => Quit());
        tray = new Forms.NotifyIcon { Text = "Freefall", Icon = System.Drawing.Icon.ExtractAssociatedIcon(Environment.ProcessPath!), ContextMenuStrip = menu, Visible = true };
        tray.MouseClick += (_, args) => { if (args.Button == Forms.MouseButtons.Left) panel.Reveal(); };
        Bind(p);
        panel.Refresh(); panel.Reveal();
        if (practice) panel.Practice();
    }
    internal void Bind(Preferences p)
    {
        if (Testing) return;
        UnregisterHotKey(hwnd, 1); UnregisterHotKey(hwnd, 2);
        AskBound = p.AskShortcut && RegisterHotKey(hwnd, 1, 0x4003, 32);
        TalkBound = p.TalkShortcut && p.Speech != "Off" && !p.Demo && RegisterHotKey(hwnd, 2, 0x4002, 32);
    }
    IntPtr Keys(IntPtr h, int msg, IntPtr id, IntPtr arg, ref bool handled)
    {
        if (msg != 0x0312 || panel == null || !panel.IsEnabled) return IntPtr.Zero;
        handled = true;
        panel.Reveal();
        if ((int)id == 2 && !held && panel.CanStart)
        {
            held = true;
            if (!panel.StartTalkHold()) { held = false; return IntPtr.Zero; }
            var timer = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(50) };
            timer.Tick += (_, _) =>
            {
                if (GetAsyncKeyState(32) < 0 && GetAsyncKeyState(17) < 0) return;
                timer.Stop(); held = false; panel.ReleaseTalk();
            };
            timer.Start();
        }
        return IntPtr.Zero;
    }
    public void Quit()
    {
        panel?.Finish();
        UnregisterHotKey(hwnd, 1); UnregisterHotKey(hwnd, 2);
        tray?.Dispose();
        Shutdown();
    }

    public static string SmokeDirectory => Path.Combine(AppContext.BaseDirectory, "smoke");
    async void Smoke(PanelWindow panel, Preferences p)
    {
        Directory.CreateDirectory(SmokeDirectory);
        string report = Path.Combine(SmokeDirectory, "smoke.txt");
        try
        {
            HistoryPersistenceTest.Run();
            var setup = new Setup(p); setup.Show();
            for (int i = 0; i < 5; i++)
            {
                setup.Page(i); await Task.Delay(100); Shot((FrameworkElement)setup.Content, "setup" + i);
            }
            setup.Close();
            panel.Reveal(); await Task.Delay(150); Shot((FrameworkElement)panel.Content, "panel");
            var prefs = new Settings(p);
            prefs.Show();
            foreach (var pane in Settings.Panes)
            {
                prefs.Page(pane); await Task.Delay(60); Shot((FrameworkElement)prefs.Content, pane);
            }
            p.Vendor = "openai"; prefs.Page("Models"); await Task.Delay(60); Shot((FrameworkElement)prefs.Content, "provider");
            p.Vendor = "chatgpt"; prefs.Page("Models"); await Task.Delay(100);
            if (p.Model != "chatgpt:default" || p.Agent.Key != "" || p.PlanReady)
                throw new Exception("ChatGPT must use Codex and require a verified account");
            Shot((FrameworkElement)prefs.Content, "chatgpt");
            p.Vendor = "fake"; prefs.Close();
            var demo = panel.Run("Show me a dry run");
            await Task.Delay(100);
            Shot((FrameworkElement)panel.Content, "running");
            await demo;
            if (p.History.Count == 0 || p.History[0].Status != "Done" || p.History[0].Steps.Count < 3 || p.History[0].Steps.Any(step => step.Ok != true))
                throw new Exception("Demo failed. " + JsonSerializer.Serialize(p.History));
            await Task.Delay(100); Shot((FrameworkElement)panel.Content, "result");
            var history = new History(p, _ => { }); history.Show(); await Task.Delay(100);
            Shot((FrameworkElement)history.Content, "history"); history.Close();
            Palette("Dark"); panel.Refresh(); await Task.Delay(150); Shot((FrameworkElement)panel.Content, "dark");
            var cancel = panel.Run("Cancel demo");
            await Task.Delay(90); panel.Stop(); await cancel;
            if (p.History.Count != 2 || p.History[0].Status != "Stopped") throw new Exception("Cancellation failed");
            File.WriteAllText(report, "PASS " + JsonSerializer.Serialize(p.History));
            Quit();
        }
        catch (Exception ex) { File.WriteAllText(report, ex.ToString()); panel.Finish(); Shutdown(1); }
    }
}
