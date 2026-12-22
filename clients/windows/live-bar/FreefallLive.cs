// Freefall Live: a small bar for freefall_live.py. Build it with build.cmd.
// The bar only shows things and sends your answers. Everything Freefall does,
// and every safety check, happens in freefall_live.py and in Freefall itself.
//
// The look is Freefall's own: colours, the Drop, its flight and the pills follow
// app/Sources/FreefallClient/UI (Theme, BuddyViews, Flight) and OnboardingStyle
// in github.com/walidboulanouar/freefall, MIT License, Copyright its authors.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Linq;
using Path = System.IO.Path;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Interop;
using System.Windows.Markup;
using System.Windows.Media;
using System.Windows.Media.Animation;
using System.Windows.Media.Imaging;
using System.Windows.Shapes;
using System.Windows.Threading;

[assembly: System.Reflection.AssemblyTitle("Freefall Live")]
[assembly: System.Reflection.AssemblyProduct("Freefall Live")]
[assembly: System.Reflection.AssemblyVersion("1.0.0.0")]

static class Win32
{
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc p, IntPtr l);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindowEx(IntPtr p, IntPtr after, string cls, string title);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr FindWindow(string cls, string title);
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int n);
    [DllImport("user32.dll")] public static extern bool AllowSetForegroundWindow(int pid);
    [DllImport("user32.dll")] public static extern bool SetWindowDisplayAffinity(IntPtr h, uint a);
    [DllImport("user32.dll")] public static extern IntPtr GetMessageExtraInfo();
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr h, int id, uint mods, uint key);
    [DllImport("user32.dll")] public static extern int RegisterWindowMessage(string name);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("winmm.dll")] public static extern int waveInGetNumDevs();
    [StructLayout(LayoutKind.Sequential)] public struct Box { public int L, T, R, B; }
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out Box r);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int a, out int v, int n);
    [DllImport("dwmapi.dll")] public static extern int DwmSetWindowAttribute(IntPtr h, int a, ref int v, int n);
    [DllImport("kernel32.dll")] public static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern bool QueryFullProcessImageName(IntPtr h, int f, StringBuilder s, ref int n);
    [StructLayout(LayoutKind.Sequential)] public struct LastInput { public uint Size, Time; }
    [DllImport("user32.dll")] public static extern bool GetLastInputInfo(ref LastInput i);

    public static double IdleSeconds()
    {
        var i = new LastInput(); i.Size = 8;
        GetLastInputInfo(ref i);
        return unchecked((uint)Environment.TickCount - i.Time) / 1000.0;
    }

    // A job object: when this window ends, for any reason, Freefall ends with it.
    [DllImport("kernel32.dll")] static extern IntPtr CreateJobObject(IntPtr a, string n);
    [DllImport("kernel32.dll")] static extern bool SetInformationJobObject(IntPtr j, int c, ref JobLimits l, int n);
    [DllImport("kernel32.dll")] public static extern bool AssignProcessToJobObject(IntPtr j, IntPtr p);
    [DllImport("kernel32.dll")] public static extern bool TerminateJobObject(IntPtr j, uint code);
    [StructLayout(LayoutKind.Sequential)]
    struct JobLimits
    {
        public long PerProcessTime, PerJobTime; public uint Flags; public UIntPtr MinSet, MaxSet; public uint ActiveProcesses;
        public UIntPtr Affinity; public uint Priority, Scheduling;
        public ulong R1, R2, R3, R4, R5, R6; public UIntPtr ProcessMemory, JobMemory, PeakProcess, PeakJob;
    }
    public static IntPtr NewJob()
    {
        IntPtr j = CreateJobObject(IntPtr.Zero, null);
        var l = new JobLimits(); l.Flags = 0x2000; // kill on close
        if (!SetInformationJobObject(j, 9, ref l, Marshal.SizeOf(typeof(JobLimits)))) throw new System.ComponentModel.Win32Exception();
        return j;
    }
}

public class AppItem
{
    public string Exe { get; set; }
    public string Name { get; set; }
    public string Title { get; set; }
    public ImageSource Icon { get; set; }
    public IntPtr Window;

    static readonly HashSet<string> Skip = new HashSet<string>(StringComparer.OrdinalIgnoreCase) {
        "ApplicationFrameHost", "WindowsTerminal", "TextInputHost", "ShellExperienceHost", "StartMenuExperienceHost", "SearchHost", "NVIDIA Share", "NVIDIA Overlay", "Skydive" };

    // Open windows, front to back. Freefall uses the app's frontmost window, so each app is listed once.
    public static List<AppItem> Open()
    {
        var found = new List<AppItem>();
        var seen = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        uint me = (uint)Process.GetCurrentProcess().Id;
        Win32.EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            if (!Win32.IsWindowVisible(h) || Win32.IsIconic(h) || (Win32.GetWindowLong(h, -20) & 0x80) != 0) return true;
            int cloaked;
            if (Win32.DwmGetWindowAttribute(h, 14, out cloaked, 4) == 0 && cloaked != 0) return true;
            var t = new StringBuilder(300);
            Win32.GetWindowText(h, t, 300);
            if (t.Length == 0 || t.ToString() == "Program Manager") return true;
            IntPtr core = Win32.FindWindowEx(h, IntPtr.Zero, "Windows.UI.Core.CoreWindow", null); // a Store app inside its frame
            uint pid;
            Win32.GetWindowThreadProcessId(core != IntPtr.Zero ? core : h, out pid);
            if (pid == me) return true;
            string path = PathOf(pid);
            if (path == null) return true;
            string exe = Path.GetFileNameWithoutExtension(path);
            if (Skip.Contains(exe) || !seen.Add(exe)) return true;
            found.Add(new AppItem { Exe = exe, Name = NameOf(path, exe), Title = t.ToString(), Icon = IconOf(path), Window = h });
            return true;
        }, IntPtr.Zero);
        return found;
    }

    static string PathOf(uint pid)
    {
        IntPtr p = Win32.OpenProcess(0x1000, false, pid);
        if (p == IntPtr.Zero) return null;
        try { var s = new StringBuilder(1024); int n = 1024; return Win32.QueryFullProcessImageName(p, 0, s, ref n) ? s.ToString() : null; }
        finally { Win32.CloseHandle(p); }
    }
    static string NameOf(string path, string exe)
    {
        try { string d = FileVersionInfo.GetVersionInfo(path).FileDescription; return string.IsNullOrWhiteSpace(d) || d.Length > 40 ? exe : d.Trim(); }
        catch (Exception) { return exe; }
    }
    static ImageSource IconOf(string path)
    {
        try
        {
            using (var i = System.Drawing.Icon.ExtractAssociatedIcon(path))
            {
                var s = Imaging.CreateBitmapSourceFromHIcon(i.Handle, Int32Rect.Empty, BitmapSizeOptions.FromEmptyOptions());
                s.Freeze();
                return s;
            }
        }
        catch (Exception) { return null; }
    }
}

// Records one spoken task and lets Whisper write it down (freefall_live.py _hear).
// Both happen on this PC: nothing is sent and no recording is kept.
class Listener
{
    public event Action<string> Says;
    public event Action<string, string> Ended; // the text, or what went wrong
    public static string Wave = null; // tests: hear this file instead of the microphone
    static Process whisper;
    static readonly object One = new object(); // one sentence at a time
    static readonly DispatcherTimer Unload = new DispatcherTimer { Interval = TimeSpan.FromMinutes(5) }; // it takes about 1.5 GB of memory
    readonly Dispatcher ui = Dispatcher.CurrentDispatcher;
    volatile bool stop, over;
    const string Again = "Didn't catch that, please repeat";

    static string Lib { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "voice-lib"); } }

    public static bool Ready
    {
        get { return Directory.Exists(Lib) && File.Exists(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), @".freefall\models\whisper-large-v3-turbo-quantized\decoder_model_merged_quantized.onnx")); }
    }

    static bool Has(Microsoft.Win32.RegistryKey root, string path, string part)
    {
        try
        {
            using (var k = root.OpenSubKey(path)) return k != null && Array.Exists(k.GetSubKeyNames(), delegate(string n) { return n.IndexOf(part, StringComparison.OrdinalIgnoreCase) >= 0; });
        }
        catch (Exception) { return false; }
    }

    // Clean-up tools remove Windows voice typing (the InpApp package) together with the AI features.
    // Older versions of Windows have it elsewhere, and no mark of a removal.
    public static bool VoiceTypingRemoved()
    {
        return Has(Microsoft.Win32.Registry.LocalMachine, @"SOFTWARE\Microsoft\Windows\CurrentVersion\Appx\AppxAllUserStore\Deprovisioned", ".InpApp_")
            && !Has(Microsoft.Win32.Registry.CurrentUser, @"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages", ".InpApp_");
    }

    static Process Whisper() // loads while you speak
    {
        if (whisper != null && !whisper.HasExited) return whisper;
        whisper = Process.Start(new ProcessStartInfo(Worker.Python, "-I -B -u -X utf8 \"" + Worker.Script + "\" _hear") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, StandardOutputEncoding = Encoding.UTF8 });
        return whisper;
    }

    public void Start()
    {
        Unload.Stop(); Unload.Tick -= Free; Unload.Tick += Free;
        var t = new Thread(Listen) { IsBackground = true }; t.Start();
    }

    static void Free(object s, EventArgs e) { Unload.Stop(); if (whisper != null) try { whisper.StandardInput.Close(); } catch (Exception) { } whisper = null; }

    public void Stop() { if (stop) Cancel(); else stop = true; } // the second click gives up on the text
    public void Cancel() { End("", ""); }

    void Say(string text) { ui.BeginInvoke(new Action(delegate { if (!over) Says(text); })); }

    void End(string text, string problem)
    {
        ui.BeginInvoke(new Action(delegate { if (over) return; over = stop = true; Unload.Start(); Ended(text, problem); }));
    }

    void Listen()
    {
        try
        {
            Process w; lock (One) w = Whisper();
            byte[] sound = Wave != null ? Record(new WaveFile(Wave)) : Record(new Microphone());
            if (over) return;
            if (sound == null) { End("", stop ? "" : "Heard nothing. Check the microphone in Windows sound settings"); return; }
            if (sound.Length == 0) { End("", Again); return; }
            Say("Writing it down");
            string line; lock (One) { w.StandardInput.WriteLine(Convert.ToBase64String(sound)); w.StandardInput.Flush(); line = w.StandardOutput.ReadLine(); }
            if (line == null) { End("", "Whisper stopped working. Try again"); return; }
            var m = new JavaScriptSerializer().Deserialize<Dictionary<string, string>>(line);
            string text; m.TryGetValue("text", out text);
            if (text == null) End("", "Whisper could not start: " + m["problem"]); else End(text, text.Length > 0 ? "" : Again);
        }
        catch (Exception e) { End("", e.Message); }
    }

    // One sentence, up to the pause after it or a click. Null: nobody spoke.
    byte[] Record(ISound from)
    {
        var all = new MemoryStream(); int blocks = 0, loud = 0, heard = 0, first = -1, last = 0; double floor = 1000;
        using (from)
        {
            Say("Listening, speak now");
            while (!over && !stop)
            {
                byte[] b = from.Next(); // a tenth of a second
                all.Write(b, 0, b.Length); blocks++;
                double sum = 0; for (int i = 0; i + 1 < b.Length; i += 2) { double v = BitConverter.ToInt16(b, i); sum += v * v; }
                double level = Math.Sqrt(sum / Math.Max(1, b.Length / 2));
                floor = Math.Min(level, floor * 1.02 + 1);
                loud = level > Math.Max(150, floor * 4) ? loud + 1 : 0; if (loud > 0) heard++;
                if (loud >= 2) { if (first < 0) { first = blocks - loud; Say("Listening"); } last = blocks; }
                if (first < 0 ? blocks >= 80 : blocks - last >= 18 || blocks - first >= 280) break; // 8 s of nothing; a pause; Whisper hears 30 s at most
            }
        }
        if (first < 0) return null;
        if (heard < 5) return new byte[0]; // a click or a cough: Whisper would make words of it
        int skip = Math.Max(0, first - 5) * 3200; var a = all.ToArray(); var cut = new byte[a.Length - skip]; Array.Copy(a, skip, cut, 0, cut.Length);
        return cut;
    }

    interface ISound : IDisposable { byte[] Next(); }

    class WaveFile : ISound
    {
        readonly byte[] data; int at = 44;
        public WaveFile(string path) { data = File.ReadAllBytes(path); }
        public byte[] Next() { Thread.Sleep(100); var b = new byte[3200]; if (at < data.Length) Array.Copy(data, at, b, 0, Math.Min(3200, data.Length - at)); at += 3200; return b; }
        public void Dispose() { }
    }

    class Microphone : ISound
    {
        [StructLayout(LayoutKind.Sequential)] struct Format { public ushort Tag, Channels; public uint Rate, Bytes; public ushort Align, Bits, Extra; }
        [StructLayout(LayoutKind.Sequential)] struct Header { public IntPtr Data; public uint Length, Got; public IntPtr User; public uint Flags, Loops; public IntPtr Next, Reserved; }
        [DllImport("winmm.dll")] static extern int waveInOpen(out IntPtr h, int device, ref Format f, IntPtr callback, IntPtr user, int flags);
        [DllImport("winmm.dll")] static extern int waveInPrepareHeader(IntPtr h, IntPtr header, int size);
        [DllImport("winmm.dll")] static extern int waveInUnprepareHeader(IntPtr h, IntPtr header, int size);
        [DllImport("winmm.dll")] static extern int waveInAddBuffer(IntPtr h, IntPtr header, int size);
        [DllImport("winmm.dll")] static extern int waveInStart(IntPtr h);
        [DllImport("winmm.dll")] static extern int waveInReset(IntPtr h);
        [DllImport("winmm.dll")] static extern int waveInClose(IntPtr h);
        const int Size = 3200; static readonly int Head = Marshal.SizeOf(typeof(Header));
        readonly IntPtr h; readonly IntPtr[] headers = new IntPtr[10]; int turn;

        public Microphone()
        {
            var f = new Format { Tag = 1, Channels = 1, Rate = 16000, Bytes = 32000, Align = 2, Bits = 16 };
            if (waveInOpen(out h, -1, ref f, IntPtr.Zero, IntPtr.Zero, 0) != 0) throw new InvalidOperationException("Windows could not open the microphone");
            for (int i = 0; i < headers.Length; i++)
            {
                headers[i] = Marshal.AllocHGlobal(Head + Size);
                Marshal.StructureToPtr(new Header { Data = headers[i] + Head, Length = Size }, headers[i], false);
                waveInPrepareHeader(h, headers[i], Head); waveInAddBuffer(h, headers[i], Head);
            }
            waveInStart(h);
        }

        public byte[] Next()
        {
            IntPtr p = headers[turn]; turn = (turn + 1) % headers.Length;
            for (int wait = 0; (((Header)Marshal.PtrToStructure(p, typeof(Header))).Flags & 1) == 0; wait++) // done
            {
                if (wait > 250) throw new InvalidOperationException("The microphone sends nothing");
                Thread.Sleep(20);
            }
            var b = new byte[((Header)Marshal.PtrToStructure(p, typeof(Header))).Got]; Marshal.Copy(p + Head, b, 0, b.Length);
            waveInAddBuffer(h, p, Head);
            return b;
        }

        public void Dispose()
        {
            waveInReset(h);
            foreach (IntPtr p in headers) { waveInUnprepareHeader(h, p, Head); Marshal.FreeHGlobal(p); }
            waveInClose(h);
        }
    }
}

// One run of freefall_live.py --gui: one JSON object per line, both ways.
class Worker
{
    static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    readonly Process p = new Process();
    readonly IntPtr job = Win32.NewJob();
    public event Action<Dictionary<string, object>> Message;
    public event Action Exited;

    public static string Python { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"Freefall\brain\python\python.exe"); } }
    public static string Script { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "freefall_live.py"); } }

    public void Start(string task, AppItem where, Dispatcher ui)
    {
        p.StartInfo = new ProcessStartInfo(Python, "-I -B -u -X utf8 \"" + Script + "\" --gui") {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile) };
        p.Start();
        Win32.AssignProcessToJobObject(job, p.Handle);
        Send(new Dictionary<string, object> { { "task", task }, { "app", where.Exe }, { "name", where.Name } });
        p.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e) { if (!string.IsNullOrEmpty(e.Data)) Post(ui, new Dictionary<string, object> { { "ev", "log" }, { "text", e.Data } }); };
        p.BeginErrorReadLine();
        var t = new Thread(delegate()
        {
            string line;
            while ((line = p.StandardOutput.ReadLine()) != null)
            {
                Dictionary<string, object> m;
                try { m = Json.Deserialize<Dictionary<string, object>>(line); } catch (Exception) { m = new Dictionary<string, object> { { "ev", "log" }, { "text", line } }; }
                if (m != null) Post(ui, m);
            }
            p.WaitForExit();
            ui.BeginInvoke(new Action(delegate { if (Exited != null) Exited(); }));
        });
        t.IsBackground = true;
        t.Start();
    }

    void Post(Dispatcher ui, Dictionary<string, object> m) { ui.BeginInvoke(new Action(delegate { if (Message != null) Message(m); })); }

    void Send(Dictionary<string, object> m)
    {
        try { byte[] b = new UTF8Encoding(false).GetBytes(Json.Serialize(m) + "\n"); p.StandardInput.BaseStream.Write(b, 0, b.Length); p.StandardInput.BaseStream.Flush(); }
        catch (IOException) { } // it has already ended
        catch (InvalidOperationException) { }
    }
    public void Answer(int id, bool yes)
    {
        try { Win32.AllowSetForegroundWindow(p.Id); } catch (InvalidOperationException) { } // so Freefall can go back to your app
        Send(new Dictionary<string, object> { { "answer", id }, { "yes", yes } });
    }
    public void Stop() { Send(new Dictionary<string, object> { { "stop", true } }); }
    public void Kill() { Win32.TerminateJobObject(job, 1); }
}

// The Drop: it shows where Freefall is going and what it is doing. Clicks pass
// through it, and Freefall's own screenshots leave it out.
class Pointer
{
    const double Cx = 320, Cy = 180; // where the tip is inside its window
    const int Dots = 12;
    readonly Window w;
    readonly Canvas root;
    readonly FrameworkElement drop, pill, pause, check;
    readonly Shape body, ripple, dot;
    readonly System.Windows.Media.Effects.DropShadowEffect glow;
    readonly TextBlock label;
    readonly Ellipse[] trail = new Ellipse[Dots];
    readonly RotateTransform tilt = new RotateTransform();
    readonly ScaleTransform scale = new ScaleTransform();
    IntPtr hwnd;
    Point from, bend, to, at;
    DateTime begun; double ms = 1; bool flying, follow, on, hold;
    readonly DispatcherTimer leave = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(1300) };

    [StructLayout(LayoutKind.Sequential)] struct Pt { public int X, Y; }
    [DllImport("user32.dll")] static extern bool GetCursorPos(out Pt p);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
    [DllImport("user32.dll")] static extern int SetWindowLong(IntPtr h, int i, int v);

    public Pointer()
    {
        w = (Window)XamlReader.Parse(Ui.Pointer);
        root = (Canvas)w.Content;
        drop = (FrameworkElement)w.FindName("Drop"); pill = (FrameworkElement)w.FindName("Pill"); label = (TextBlock)w.FindName("Label");
        body = (Shape)w.FindName("Body"); ripple = (Shape)w.FindName("Ripple"); dot = (Shape)w.FindName("Dot"); pause = (FrameworkElement)w.FindName("Pause"); check = (FrameworkElement)w.FindName("Check");
        glow = (System.Windows.Media.Effects.DropShadowEffect)drop.Effect;
        drop.RenderTransform = new TransformGroup { Children = { scale, tilt } };
        for (int i = 0; i < Dots; i++) { trail[i] = new Ellipse { Visibility = Visibility.Collapsed }; trail[i].SetResourceReference(Shape.FillProperty, "Canopy"); root.Children.Insert(0, trail[i]); }
        leave.Tick += delegate { Hide(); };
        w.SourceInitialized += delegate
        {
            hwnd = new WindowInteropHelper(w).Handle;
            SetWindowLong(hwnd, -20, Win32.GetWindowLong(hwnd, -20) | 0x80000 | 0x20 | 0x80 | 0x08000000); // layered, click-through, no taskbar, never active
            Win32.SetWindowDisplayAffinity(hwnd, 0x11);
        };
    }
    public Window Window { get { return w; } }

    // followMouse: Freefall is moving the real mouse, so stay beside it. Otherwise fly there by ourselves.
    public void Go(double x, double y, string text, bool followMouse, double duration)
    {
        leave.Stop();
        if (!on)
        {
            Pt p; GetCursorPos(out p); at = new Point(p.X, p.Y);
            w.Left = -6000; w.Show(); CompositionTarget.Rendering += Frame; on = true;
        }
        follow = followMouse;
        State("Working", text);
        from = at; to = new Point(x, y);
        double dx = to.X - from.X, dy = to.Y - from.Y, d = Math.Max(0.001, Math.Sqrt(dx * dx + dy * dy)), lift = Math.Min(d * 0.22, 110);
        double nx = -dy / d, ny = dx / d;
        if (ny > 0 || (ny == 0 && nx > 0)) { nx = -nx; ny = -ny; } // it always arcs up the screen
        bend = new Point((from.X + to.X) / 2 + nx * lift, (from.Y + to.Y) / 2 + ny * lift);
        begun = DateTime.Now; ms = Math.Max(1, duration); flying = true;
    }

    static double Ease(double u) { return u < 0.5 ? 4 * u * u * u : 1 - Math.Pow(-2 * u + 2, 3) / 2; }
    Point Along(double u) { double e = Ease(Math.Max(0, Math.Min(1, u))); return new Point((1 - e) * (1 - e) * from.X + 2 * (1 - e) * e * bend.X + e * e * to.X, (1 - e) * (1 - e) * from.Y + 2 * (1 - e) * e * bend.Y + e * e * to.Y); }

    // state: Thinking, Working, Waiting, Paused or Done
    public void State(string state, string text)
    {
        hold = state == "Waiting" || state == "Paused";
        body.SetResourceReference(Shape.FillProperty, hold ? "DropHold" : "DropCanopy");
        dot.SetResourceReference(Shape.FillProperty, hold ? "Hold" : state == "Done" ? "Good" : "Canopy");
        glow.Color = ((SolidColorBrush)w.FindResource(hold ? "Hold" : "Canopy")).Color;
        pause.Visibility = hold ? Visibility.Visible : Visibility.Collapsed;
        check.Visibility = state == "Done" ? Visibility.Visible : Visibility.Collapsed;
        label.Text = text;
        if (state == "Done" && on) leave.Start(); // stay a moment, then go
    }

    void Frame(object s, EventArgs e)
    {
        double t = (DateTime.Now - begun).TotalMilliseconds, u = Math.Min(1, t / ms), turn = 0, swell = 0;
        if (follow) { Pt p; if (GetCursorPos(out p)) at = new Point(p.X, p.Y); }
        else if (SystemParameters.ClientAreaAnimation)
        {
            at = Along(u);
            Point next = Along(u + 0.01);
            swell = Math.Sin(Math.PI * u);
            if (u < 1 && (next - at).Length > 0.01)
            {
                double angle = Math.Atan2(next.Y - at.Y, next.X - at.X) * 180 / Math.PI + 135; // the tip points up and left at rest
                while (angle > 180) angle -= 360; while (angle < -180) angle += 360;
                turn = Math.Max(-40, Math.Min(40, angle * swell));
            }
        }
        else at = to;
        tilt.Angle = turn; scale.ScaleX = scale.ScaleY = 1 + 0.12 * swell;
        for (int i = 0; i < Dots; i++)
        {
            double back = t - (i + 1) * 22, k = i / (Dots - 1.0), size = 7 - 6 * k;
            bool show = !follow && u < 1 && back > 0;
            trail[i].Visibility = show ? Visibility.Visible : Visibility.Collapsed;
            if (!show) continue;
            Point q = Along(back / ms);
            trail[i].Width = trail[i].Height = size; trail[i].Opacity = 0.45 * (1 - k);
            Canvas.SetLeft(trail[i], Cx + q.X - at.X - size / 2); Canvas.SetTop(trail[i], Cy + q.Y - at.Y - size / 2);
        }
        if (flying && u >= 1) { flying = false; if (!hold) Ripple(); }
        double d = VisualTreeHelper.GetDpi(w).DpiScaleX;
        Layout((SystemParameters.VirtualScreenLeft + SystemParameters.VirtualScreenWidth) - at.X / d, (SystemParameters.VirtualScreenTop + SystemParameters.VirtualScreenHeight) - at.Y / d, at.X / d - SystemParameters.VirtualScreenLeft);
        SetWindowPos(hwnd, new IntPtr(-1), (int)(at.X - Cx * d), (int)(at.Y - Cy * d), 0, 0, 0x0001 | 0x0010);
    }

    // The Drop at the tip (beside the real mouse when that is what moves), its pill centred below and kept on screen.
    void Layout(double right, double below, double left)
    {
        double ox = follow ? 15 : 0, oy = follow ? 13 : 0, half = pill.ActualWidth / 2;
        Canvas.SetLeft(drop, Cx - 3 + ox); Canvas.SetTop(drop, Cy - 3 + oy);
        double x = Math.Max(half - left + 4, Math.Min(13 + ox, right - half - 4));
        Canvas.SetLeft(pill, Cx + x - half); Canvas.SetTop(pill, below > 80 ? Cy + oy + 35 : Cy - 38);
    }

    void Ripple()
    {
        var t = new Duration(TimeSpan.FromMilliseconds(600));
        var z = new DoubleAnimation(0.4, 1.6, t);
        var r = new ScaleTransform(1, 1);
        ripple.RenderTransform = r;
        r.BeginAnimation(ScaleTransform.ScaleXProperty, z); r.BeginAnimation(ScaleTransform.ScaleYProperty, z);
        ripple.BeginAnimation(UIElement.OpacityProperty, new DoubleAnimation(0.7, 0, t));
    }
    public void Hide() { leave.Stop(); if (on) { CompositionTarget.Rendering -= Frame; w.Hide(); on = false; } }
}

class Shell : Application
{
    Window bar;
    Pointer pointer;
    TextBox task;
    TextBlock hint, note, about, step, result, askWhat, askWhy, askSecs, targetName;
    Shape dot, ring, outcome;
    Glass glass;
    Border edge;
    Canvas mark;
    Image targetIcon;
    ListBox apps;
    Button target, mic, go, stop, close, yes, no;
    UIElement idleRow, runRow, pickPanel, askPanel, resultPanel;
    readonly DispatcherTimer tick = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(200) };
    System.Windows.Forms.NotifyIcon tray;
    Worker run;
    Listener ear; // while you speak
    public const string Ask = "Ask Freefall to do something";
    AppItem picked;
    IntPtr hwnd, before; // the bar, and the window you were in before it
    DateTime askEnds, killAt, began;
    double askTotal = 55;
    int askId = -1;
    bool ended = true, stopping, moving, hotkey, dark;
    string lastLog = "", doing = "";
    Spot spot = new Spot { Screen = System.Windows.Forms.Screen.PrimaryScreen, Across = 0.5 }, home; // home: where to return after making room
    Point? press;
    static int showMe;

    class Spot { public System.Windows.Forms.Screen Screen; public double Across, Down; } // the bar's middle and top, as parts of the screen

    static readonly AppItem Whole = new AppItem { Exe = null, Name = "Whole screen", Title = "Uses your real mouse and keyboard" };

    T Get<T>(string n) where T : class { return (T)(object)bar.FindName(n); }
    static void Show(UIElement e, bool on) { e.Visibility = on ? Visibility.Visible : Visibility.Collapsed; }

    static Color Hex(string c) { return (Color)ColorConverter.ConvertFromString(c); }

    static void Look(ResourceDictionary r, bool dark) // Theme.swift and OnboardingStyle.swift
    {
        Action<string, string, string> set = delegate(string k, string night, string day) { var b = new SolidColorBrush(Hex(dark ? night : day)); b.Freeze(); r[k] = b; };
        set("Bg", "#F51D1F26", "#F7FFFFFF"); set("Pane", "#F51D1F26", "#F7FFFFFF"); set("Rim", "#29FFFFFF", "#2915171C"); set("Field", "#15171C", "#F2F3F5"); set("Line", "#29FFFFFF", "#2915171C"); set("Hover", "#1AF3F4F7", "#1215171C");
        set("Text", "#F3F4F7", "#15171C"); set("Muted", "#B4B9C4", "#50555F"); set("Action", "#C93C12", "#C93C12"); set("Pick", "#3A2620", "#FFF3EE");
        set("Canopy", "#FF7246", "#FF6233"); set("Soft", "#29FF7246", "#1FFF6233"); set("Hold", "#FFBB2E", "#F2A600"); set("Good", "#4FD39A", "#137A50"); set("Bad", "#FF8098", "#C2244A"); set("Cut", "#FF5577", "#E3365A");
        Action<string, string, string, string> drop = delegate(string k, string one, string two, string three)
        {
            var g = new LinearGradientBrush { StartPoint = new Point(0, 0), EndPoint = new Point(1, 1) };
            g.GradientStops.Add(new GradientStop(Hex(one), 0)); g.GradientStops.Add(new GradientStop(Hex(two), 0.5)); g.GradientStops.Add(new GradientStop(Hex(three), 1));
            g.Freeze(); r[k] = g;
        };
        if (dark) { drop("DropCanopy", "#FF9C73", "#FF7246", "#F0582B"); drop("DropHold", "#FFC654", "#FFBB2E", "#E8A010"); }
        else { drop("DropCanopy", "#FF8F61", "#FF6233", "#E34A1C"); drop("DropHold", "#F5B834", "#F2A600", "#D48A00"); }
    }

    public void Build()
    {
        try { dark = Equals(Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1), 0); } catch (Exception) { }
        Resources = (ResourceDictionary)XamlReader.Parse(Ui.Styles);
        Look(Resources, dark);
        bar = (Window)XamlReader.Parse(Ui.Bar);
        pointer = new Pointer();
        ShutdownMode = ShutdownMode.OnExplicitShutdown;
        try { bar.Icon = Whole.Icon = BitmapFrame.Create(new Uri(IconFile)); } catch (Exception) { }

        task = Get<TextBox>("Task"); hint = Get<TextBlock>("Hint"); note = Get<TextBlock>("Note"); apps = Get<ListBox>("Apps");
        target = Get<Button>("Target"); targetName = Get<TextBlock>("TargetName"); targetIcon = Get<Image>("TargetIcon");
        mic = Get<Button>("Mic"); go = Get<Button>("Go"); stop = Get<Button>("Stop"); close = Get<Button>("Close"); yes = Get<Button>("Yes"); no = Get<Button>("No");
        idleRow = Get<UIElement>("IdleRow"); runRow = Get<UIElement>("RunRow"); pickPanel = Get<UIElement>("PickPanel"); askPanel = Get<UIElement>("AskPanel"); resultPanel = Get<UIElement>("ResultPanel");
        about = Get<TextBlock>("About"); step = Get<TextBlock>("RunStep"); dot = Get<Shape>("Body"); mark = Get<Canvas>("Mark"); edge = Get<Border>("Edge"); ring = Get<Shape>("Ring"); outcome = Get<Shape>("ResultDot"); result = Get<TextBlock>("Result");
        askWhat = Get<TextBlock>("AskWhat"); askWhy = Get<TextBlock>("AskWhy"); askSecs = Get<TextBlock>("AskSecs");

        bar.SourceInitialized += delegate
        {
            hwnd = new WindowInteropHelper(bar).Handle;
            hotkey = Win32.RegisterHotKey(hwnd, 1, 0x1 | 0x2 | 0x4000, 0x46); // Ctrl+Alt+F
            HwndSource.FromHwnd(hwnd).AddHook(Messages);
            glass = Glass.Try(bar, Get<FrameworkElement>("Plate"), new[] { hwnd, new WindowInteropHelper(pointer.Window).EnsureHandle() }, new FrameworkElement[] { edge }, new FrameworkElement[] { target }, new[] { (FrameworkElement)pickPanel, (FrameworkElement)askPanel }, new[] { (FrameworkElement)resultPanel });
            if (glass != null) { glass.Colours(dark, ((SolidColorBrush)Resources["Canopy"]).Color); glass.Ready += delegate { Clear(); Glow(bar.IsActive); }; }
        };
        bar.SizeChanged += delegate { Place(); };
        bar.Closing += delegate(object s, System.ComponentModel.CancelEventArgs e) { e.Cancel = true; HideBar(); };
        bar.PreviewKeyDown += Keys;
        task.TextChanged += delegate { Show(hint, task.Text.Length == 0); Flow(task, task.Text); Show(resultPanel, false); Check(); };
        bar.Activated += delegate { Glow(true); };
        bar.Deactivated += delegate { Glow(false); };
        bar.MouseEnter += delegate { close.Opacity = 1; };
        bar.MouseLeave += delegate { close.Opacity = 0; };
        edge.PreviewMouseLeftButtonDown += delegate(object s, MouseButtonEventArgs e) { press = FromFreefall() || Within(e.OriginalSource, mic, go, stop) || (task.Text.Length > 0 && Within(e.OriginalSource, task)) ? (Point?)null : e.GetPosition(bar); };
        edge.PreviewMouseMove += delegate(object s, MouseEventArgs e)
        {
            if (press == null || e.LeftButton != MouseButtonState.Pressed || (e.GetPosition(bar) - press.Value).Length < 4) return;
            press = null; Mouse.Capture(null); Drag();
        };
        target.Click += delegate { Show(pickPanel, pickPanel.Visibility != Visibility.Visible); if (pickPanel.Visibility == Visibility.Visible) ListApps(); };
        apps.PreviewMouseLeftButtonUp += delegate { Choose(apps.SelectedItem as AppItem); };
        apps.KeyDown += delegate(object s, KeyEventArgs e) { if (e.Key == Key.Enter) { e.Handled = true; Choose(apps.SelectedItem as AppItem); } };
        mic.Click += delegate { Speak(); };
        go.Click += delegate { Begin(); };
        stop.Click += delegate { if (!FromFreefall() && (DateTime.Now - began).TotalSeconds > 0.6) StopRun(); }; // it takes the place of Start, so a double click must not stop
        close.Click += delegate { HideBar(); };
        yes.Click += delegate { Reply(true); };
        no.Click += delegate { Reply(false); };
        tick.Tick += delegate { Tick(); };
        Choose(Whole);
    }

    static string IconFile { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "FreefallLive.ico"); } }

    IntPtr Messages(IntPtr h, int msg, IntPtr w, IntPtr l, ref bool handled)
    {
        if (msg == showMe || (msg == 0x0312 && w.ToInt32() == 1)) { handled = true; if (msg != showMe && bar.IsActive && ended) HideBar(); else ShowBar(); }
        return IntPtr.Zero;
    }

    void Keys(object s, KeyEventArgs e)
    {
        if (!ended) return;
        if (e.Key == Key.Escape) { e.Handled = true; if (pickPanel.Visibility == Visibility.Visible) Show(pickPanel, false); else HideBar(); }
        else if (e.Key == Key.Enter && task.IsKeyboardFocused && Keyboard.Modifiers != ModifierKeys.Shift) { e.Handled = true; if (go.IsEnabled) Begin(); }
    }

    // ---- idle

    void ShowBar()
    {
        IntPtr front = Win32.GetForegroundWindow();
        if (ended && front != hwnd)
        {
            before = front;
            var here = AppItem.Open().Find(delegate(AppItem a) { return a.Window == front; });
            if (here != null && !bar.IsVisible) Choose(here); // start with the app you are in
        }
        bool micHere = Win32.waveInGetNumDevs() > 0;
        bool none = !Listener.Ready && Listener.VoiceTypingRemoved();
        mic.IsEnabled = micHere && !none;
        mic.ToolTip = !micHere ? "No microphone is connected" : none ? "Windows voice typing was removed from this PC. The README says how to add Whisper" : Listener.Ready ? "Speak instead of typing (stays on this PC)" : "Speak instead of typing (Windows voice typing)";
        if (ended) // on the screen you are using
        {
            if (home != null) { spot = home; home = null; }
            spot.Screen = System.Windows.Forms.Screen.FromPoint(System.Windows.Forms.Cursor.Position);
        }
        bar.Show();
        Place();
        if (ended) { bar.Activate(); task.Focus(); task.SelectAll(); }
    }

    void HideBar()
    {
        if (!ended) { StopRun(); return; }
        if (ear != null) ear.Cancel();
        Show(pickPanel, false); Show(resultPanel, false);
        bool active = bar.IsActive;
        bar.Hide();
        if (active && before != IntPtr.Zero) Win32.SetForegroundWindow(before);
    }

    void ListApps()
    {
        var open = AppItem.Open();
        open.Insert(0, Whole);
        apps.ItemsSource = open;
        apps.SelectedItem = open.Find(delegate(AppItem a) { return a.Exe == picked.Exe; });
    }

    void Choose(AppItem a)
    {
        if (a == null) return;
        picked = a;
        targetIcon.Source = a.Icon; Show(targetIcon, a.Icon != null);
        NoteFor(a);
        Show(pickPanel, false);
        Check();
        if (bar.IsVisible) task.Focus();
    }

    static bool AskOnce // the setting that freefall_live.py uses
    {
        get { try { return System.Text.RegularExpressions.Regex.IsMatch(File.ReadAllText(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "settings.json")), "\"ask_once_per_task\"\\s*:\\s*true"); } catch (Exception) { return false; } }
    }

    void NoteFor(AppItem a)
    {
        targetName.Text = a.Name; note.Text = "sent to OpenAI";
        target.ToolTip = about.Text = a.Exe == null
            ? "Takes over your mouse and keyboard and sends everything on your main screen to OpenAI. Close anything private first. " + (AskOnce ? "Start lets it finish the whole task by itself." : "It asks before risky steps.") + " Esc twice stops it."
            : "Sees only " + a.Name + " and sends it to OpenAI. Your mouse stays free. It works in the window that is open now. Esc twice stops it.";
    }

    void Tell(string t) { hint.Text = t; if (task.Text.Length > 0) { targetName.Text = t; note.Text = ""; } } // under the bar when the box has text in it

    void Check() { Show(go, go.IsEnabled = ended && task.Text.Trim().Length > 0); }

    static void Flow(FrameworkElement e, string text) // Arabic and Hebrew start on the right
    {
        char c = text.FirstOrDefault(char.IsLetter);
        e.FlowDirection = c >= '\u0590' && c <= '\u08FF' ? FlowDirection.RightToLeft : FlowDirection.LeftToRight;
    }

    void Speak() // Windows' own voice typing (Win+H) writes into the task box, or Whisper if it is set up
    {
        if (ear != null) { ear.Stop(); return; }
        task.Focus();
        if (resultPanel.Visibility == Visibility.Visible) task.SelectAll(); // a new task, not more of the last one
        if (Listener.Ready) { Listen(); return; }
        foreach (byte k in new byte[] { 0x5B, 0x48 }) Win32.keybd_event(k, 0, 0, UIntPtr.Zero);
        foreach (byte k in new byte[] { 0x48, 0x5B }) Win32.keybd_event(k, 0, 2, UIntPtr.Zero);
    }

    void Listen()
    {
        ear = new Listener();
        ear.Says += Tell;
        ear.Ended += delegate(string t, string problem)
        {
            ear = null; mic.ClearValue(Control.BackgroundProperty); mic.ClearValue(Control.BorderBrushProperty); System.Windows.Automation.AutomationProperties.SetName(mic, "Speak");
            NoteFor(picked); hint.Text = Ask;
            if (t.Length > 0) Insert(t); else if (problem.Length > 0) Tell(problem);
        };
        mic.SetResourceReference(Control.BackgroundProperty, "Soft"); mic.SetResourceReference(Control.BorderBrushProperty, "Canopy"); System.Windows.Automation.AutomationProperties.SetName(mic, "Stop listening");
        Tell("Starting the microphone");
        ear.Start();
    }

    void Insert(string t)
    {
        int at = task.SelectionStart; string head = task.Text.Substring(0, at), tail = task.Text.Substring(at + task.SelectionLength);
        if (head.Length > 0 && !char.IsWhiteSpace(head[head.Length - 1])) head += " ";
        if (head.Length + t.Length + tail.Length > task.MaxLength) return;
        task.Text = head + t + tail; task.CaretIndex = head.Length + t.Length;
    }

    double Scale() { var h = hwnd == IntPtr.Zero ? null : HwndSource.FromHwnd(hwnd); return h == null ? 1 : h.CompositionTarget.TransformToDevice.M11; }
    Rect Area() { var a = spot.Screen.WorkingArea; double k = Scale(); return new Rect(a.X / k, a.Y / k, a.Width / k, a.Height / k); }

    void Place()
    {
        if (moving) return;
        Rect a = Area(); double w = bar.ActualWidth, side = (w - edge.ActualWidth) / 2; // the window is wider than the bar you see
        bar.Left = Math.Max(a.Left - side, Math.Min(a.Left + a.Width * spot.Across - w / 2, a.Right - w + side));
        bar.Top = Math.Max(a.Top, Math.Min(a.Top + a.Height * spot.Down, a.Bottom - bar.ActualHeight));
    }

    void Drag() // to anywhere on any screen
    {
        moving = true;
        try { bar.DragMove(); } finally { moving = false; }
        double k = Scale();
        spot.Screen = System.Windows.Forms.Screen.FromPoint(new System.Drawing.Point((int)((bar.Left + bar.ActualWidth / 2) * k), (int)((bar.Top + 30) * k)));
        Rect a = Area();
        spot.Across = (bar.Left + bar.ActualWidth / 2 - a.Left) / a.Width; spot.Down = (bar.Top - a.Top) / a.Height;
        home = null; // you put it there
        Place();
    }

    // Freefall is about to work under the bar: to the other screen, or to the other end of this one.
    void Dodge(double x, double y)
    {
        Win32.Box b;
        if (moving || askId >= 0 || !Win32.GetWindowRect(hwnd, out b) || x < b.L - 20 || x > b.R + 20 || y < b.T - 20 || y > b.B + 20) return;
        if (home == null) home = spot;
        spot = Away(spot, System.Windows.Forms.Screen.AllScreens);
        Place();
    }
    static Spot Away(Spot from, System.Windows.Forms.Screen[] all)
    {
        var other = Array.Find(all, delegate(System.Windows.Forms.Screen o) { return !o.Equals(from.Screen); });
        return new Spot { Screen = other ?? from.Screen, Across = from.Across, Down = other != null ? from.Down : from.Down < 0.5 ? 1 : 0 };
    }

    static bool Within(object source, params UIElement[] any)
    {
        for (var d = source as DependencyObject; d != null; d = d is Visual ? VisualTreeHelper.GetParent(d) : LogicalTreeHelper.GetParent(d)) if (Array.IndexOf(any, d) >= 0) return true;
        return false;
    }

    void Glow(bool on) { if (glass != null) glass.Focus = on; if (!Glassy) edge.SetResourceReference(Border.BorderBrushProperty, on ? "Canopy" : "Rim"); }

    bool Glassy { get { return Get<UIElement>("Plate").Visibility == Visibility.Visible; } }
    void Clear() // the glass is there: take the solid surfaces away
    {
        Get<UIElement>("Plate").Visibility = Visibility.Visible; Get<UIElement>("Shadow").Visibility = Visibility.Hidden;
        bar.Resources["Pane"] = bar.Resources["Rim"] = Brushes.Transparent;
        edge.SetResourceReference(Border.BorderBrushProperty, "Rim");
        // Quiet text needs more contrast where anything can be behind it.
        bar.Resources["Muted"] = new SolidColorBrush(Hex(dark ? "#D9DDE6" : "#383C45")); bar.Resources["Hover"] = new SolidColorBrush(Hex(dark ? "#2EFFFFFF" : "#1F15171C")); bar.Resources["Pick"] = new SolidColorBrush(Hex(dark ? "#4DFF7246" : "#40FF6233"));
    }

    // ---- running

    void Begin()
    {
        string missing = !File.Exists(Worker.Python) ? Worker.Python : !File.Exists(Worker.Script) ? Worker.Script : null;
        lastLog = "";
        if (missing != null) { Finish(false, "Freefall isn't where this bar expects it. Looked for " + missing + "."); return; }
        if (ear != null) ear.Cancel();
        bool one = picked.Exe != null;
        ended = stopping = false; askId = -1; killAt = DateTime.MaxValue;
        Doing("Starting"); stop.IsEnabled = true; began = DateTime.Now; Dot("Canopy");
        Show(idleRow, false); Show(target, false); Show(pickPanel, false); Show(resultPanel, false); Show(askPanel, false); Show(runRow, true); Show(close, false);
        Win32.SetWindowDisplayAffinity(hwnd, 0x11); // leave the bar out of Freefall's screenshots
        // Back to where you were, so that nothing is typed into this bar.
        IntPtr back = one ? picked.Window : before;
        if (back != IntPtr.Zero) Win32.SetForegroundWindow(back);
        run = new Worker();
        run.Message += Handle;
        run.Exited += delegate { if (!ended) Finish(false, stopping ? "Stopped." : lastLog.Length > 0 ? lastLog : "Freefall ended without saying why."); };
        tick.Start();
        try { run.Start(task.Text.Trim(), picked, Dispatcher); }
        catch (Exception e) { Finish(false, "Freefall could not start: " + e.Message); }
    }

    // A full-screen window that was just clicked can cover the bar, and with it Stop and Yes.
    void Raise() { Win32.SetWindowPos(hwnd, new IntPtr(-1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010); }
    void Doing(string text) { step.Text = doing = text; Flow(step, text); }
    void Dot(string brush) // breathes while it works, amber while it waits
    {
        dot.SetResourceReference(Shape.FillProperty, "Drop" + brush);
        mark.BeginAnimation(UIElement.OpacityProperty, brush == "Canopy" && !ended && SystemParameters.ClientAreaAnimation ? new DoubleAnimation(1, 0.35, TimeSpan.FromMilliseconds(700)) { AutoReverse = true, RepeatBehavior = RepeatBehavior.Forever } : null);
    }
    void Countdown(double left, double total) // the ring empties; dashes are measured in line widths
    {
        askSecs.Text = Math.Ceiling(left * total).ToString();
        ring.StrokeDashArray = new DoubleCollection { Math.PI * (30 - 2.4) / 2.4 * left, 1000 };
    }
    static string Str(Dictionary<string, object> m, string k) { object v; return m.TryGetValue(k, out v) && v != null ? v.ToString() : ""; }

    void Handle(Dictionary<string, object> m)
    {
        if (ended) return;
        string text = Str(m, "text");
        switch (Str(m, "ev"))
        {
            case "log": if (text.Trim().Length > 0) lastLog = text.Trim(); break;
            case "status":
                step.Text = text.Length > 0 ? text : doing;
                Dot(text.Length > 0 ? "Hold" : "Canopy");
                if (text.Length > 0) pointer.State("Paused", "Paused");
                break;
            case "think": Raise(); Doing("Looking and thinking"); pointer.State("Thinking", "Thinking"); break;
            case "step": Raise(); Doing(text); break;
            case "say": pointer.State("Working", text); break;
            case "point":
                double x = Convert.ToDouble(m["x"]), y = Convert.ToDouble(m["y"]);
                Dodge(x, y);
                pointer.Go(x, y, Str(m, "label"), Equals(m["follow"], true), Convert.ToDouble(m["ms"]));
                break;
            case "ask":
                askId = Convert.ToInt32(m["id"]);
                askTotal = Convert.ToInt32(m["seconds"]);
                askEnds = DateTime.Now.AddSeconds(askTotal);
                askWhat.Text = Str(m, "what"); askWhy.Text = Str(m, "why"); yes.Content = Str(m, "yes"); no.Content = Str(m, "no");
                yes.IsEnabled = no.IsEnabled = true;
                step.Text = "Waiting for you"; Dot("Hold"); pointer.State("Waiting", "Waiting for you");
                Show(askPanel, true); Raise(); Tick();
                System.Media.SystemSounds.Asterisk.Play();
                break;
            case "unask": askId = -1; Show(askPanel, false); Dot("Canopy"); break;
            case "end": Finish(Equals(m["ok"], true), text); break;
        }
    }

    // Freefall's own clicks can never answer for you, or stop it.
    static bool FromFreefall() { return (uint)Win32.GetMessageExtraInfo().ToInt64() == 0x05C7D1FE; }

    void Reply(bool ok)
    {
        if (askId < 0 || FromFreefall()) return;
        int id = askId; askId = -1;
        yes.IsEnabled = no.IsEnabled = false;
        askWhy.Text = picked.Exe == null ? "Thanks. Let go of the mouse." : "Thanks.";
        bar.Activate();
        // On the whole screen Freefall pauses when the mouse moves, so hand over once it is still (3 s at most).
        DateTime limit = DateTime.Now.AddSeconds(picked.Exe == null ? 3 : 0);
        var wait = new DispatcherTimer { Interval = TimeSpan.FromMilliseconds(50) };
        wait.Tick += delegate
        {
            if (Win32.IdleSeconds() < 0.4 && DateTime.Now < limit) return;
            wait.Stop();
            Show(askPanel, false);
            if (run != null) run.Answer(id, ok);
        };
        wait.Start();
    }

    void StopRun()
    {
        if (run == null || ended || stopping) return;
        stopping = true; stop.IsEnabled = false; Doing("Stopping");
        killAt = DateTime.Now.AddSeconds(4);
        run.Stop();
    }

    void Tick()
    {
        if (askId >= 0) Countdown(Math.Max(0, (askEnds - DateTime.Now).TotalSeconds) / askTotal, askTotal);
        if (run != null && !ended && DateTime.Now > killAt) { killAt = DateTime.MaxValue; run.Kill(); }
    }

    void Finish(bool ok, string text)
    {
        ended = true;
        tick.Stop();
        if (run != null) { run.Kill(); run = null; }
        if (ok) pointer.State("Done", "Done"); else pointer.Hide();
        Win32.SetWindowDisplayAffinity(hwnd, 0);
        if (home != null) { spot = home; home = null; }
        if (ok) task.Text = ""; // ready for the next one; after a failure it stays, to try again
        result.Text = text; Flow(result, text); Dot("Canopy");
        outcome.SetResourceReference(Shape.FillProperty, ok ? "Good" : "Bad");
        Show(runRow, false); Show(askPanel, false); Show(idleRow, true); Show(close, true); Show(target, true); Show(resultPanel, true);
        Check();
        Place();
    }

    void Tray()
    {
        tray = new System.Windows.Forms.NotifyIcon { Text = "Freefall Live" + (hotkey ? " (Ctrl+Alt+F)" : ""), Visible = true };
        try { tray.Icon = new System.Drawing.Icon(IconFile); } catch (Exception) { tray.Icon = System.Drawing.SystemIcons.Application; }
        tray.MouseClick += delegate(object s, System.Windows.Forms.MouseEventArgs e) { if (e.Button == System.Windows.Forms.MouseButtons.Left) ShowBar(); };
        tray.ContextMenu = new System.Windows.Forms.ContextMenu();
        tray.ContextMenu.MenuItems.Add("Open", delegate { ShowBar(); });
        tray.ContextMenu.MenuItems.Add("Quit", delegate { if (run != null) run.Kill(); tray.Visible = false; Shutdown(); });
        close.ToolTip = hotkey ? "Hide. Ctrl+Alt+F opens it again." : "Hide. Click the icon near the clock to open it again.";
    }

    [STAThread]
    static int Main(string[] args)
    {
        showMe = Win32.RegisterWindowMessage("FreefallLiveShow");
        bool first;
        using (new Mutex(true, "FreefallLiveWindow", out first))
        {
            if (!first)
            {
                IntPtr h = Win32.FindWindow(null, "Freefall Live");
                if (h != IntPtr.Zero) { uint pid; Win32.GetWindowThreadProcessId(h, out pid); Win32.AllowSetForegroundWindow((int)pid); Win32.PostMessage(h, showMe, IntPtr.Zero, IntPtr.Zero); }
                return 0;
            }
            var app = new Shell();
            app.Build();
            app.Startup += delegate { app.ShowBar(); app.Tray(); };
            return app.Run();
        }
    }
}

static class Ui
{
    const string Ns = "xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation' xmlns:x='http://schemas.microsoft.com/winfx/2006/xaml' ";

    public const string Styles = "<ResourceDictionary " + Ns + @">
  <Style x:Key='Btn' TargetType='Button'>
    <Setter Property='Foreground' Value='White'/><Setter Property='Background' Value='{DynamicResource Action}'/>
    <Setter Property='BorderBrush' Value='Transparent'/><Setter Property='Padding' Value='16,8'/><Setter Property='FontWeight' Value='SemiBold'/>
    <Setter Property='FocusVisualStyle' Value='{x:Null}'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'>
      <Border x:Name='b' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='1.5' CornerRadius='17' Padding='{TemplateBinding Padding}'>
        <ContentPresenter HorizontalAlignment='Center' VerticalAlignment='Center'/></Border>
      <ControlTemplate.Triggers>
        <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='b' Property='Opacity' Value='0.88'/></Trigger>
        <Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='b' Property='BorderBrush' Value='{DynamicResource Text}'/></Trigger>
        <Trigger Property='IsEnabled' Value='False'><Setter TargetName='b' Property='Opacity' Value='0.4'/></Trigger>
      </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
  </Style>
  <Style x:Key='Plain' TargetType='Button' BasedOn='{StaticResource Btn}'>
    <Setter Property='Foreground' Value='{DynamicResource Text}'/><Setter Property='Background' Value='{DynamicResource Hover}'/><Setter Property='BorderBrush' Value='{DynamicResource Line}'/>
  </Style>
  <Style x:Key='Round' TargetType='Button'>
    <Setter Property='Foreground' Value='{DynamicResource Text}'/><Setter Property='Background' Value='Transparent'/><Setter Property='BorderBrush' Value='Transparent'/>
    <Setter Property='Padding' Value='0'/><Setter Property='Height' Value='34'/><Setter Property='MinWidth' Value='34'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='ToolTipService.ShowOnDisabled' Value='True'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'>
      <Border x:Name='b' Background='{TemplateBinding Background}' BorderBrush='{TemplateBinding BorderBrush}' BorderThickness='1.5' CornerRadius='17' Padding='{TemplateBinding Padding}'>
        <ContentPresenter x:Name='c' HorizontalAlignment='Center' VerticalAlignment='Center'/></Border>
      <ControlTemplate.Triggers>
        <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='b' Property='Background' Value='{DynamicResource Hover}'/></Trigger>
        <Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='b' Property='BorderBrush' Value='{DynamicResource Text}'/></Trigger>
        <Trigger Property='IsEnabled' Value='False'><Setter TargetName='c' Property='Opacity' Value='0.4'/></Trigger>
      </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
  </Style>
  <Style x:Key='Chip' TargetType='Button'>
    <Setter Property='Foreground' Value='{DynamicResource Text}'/><Setter Property='FontSize' Value='12.5'/><Setter Property='FocusVisualStyle' Value='{x:Null}'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='Button'>
      <Border x:Name='b' " + Pane + @" CornerRadius='14' Padding='11,5,11,6'><ContentPresenter/></Border>
      <ControlTemplate.Triggers>
        <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='b' Property='BorderBrush' Value='{DynamicResource Muted}'/></Trigger>
        <Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='b' Property='BorderBrush' Value='{DynamicResource Text}'/></Trigger>
      </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
  </Style>
  <Style TargetType='ListBoxItem'>
    <Setter Property='FocusVisualStyle' Value='{x:Null}'/><Setter Property='HorizontalContentAlignment' Value='Stretch'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ListBoxItem'>
      <Border x:Name='b' Background='Transparent' BorderBrush='Transparent' BorderThickness='1.5' CornerRadius='11' Padding='8,5'><ContentPresenter/></Border>
      <ControlTemplate.Triggers>
        <Trigger Property='IsMouseOver' Value='True'><Setter TargetName='b' Property='Background' Value='{DynamicResource Hover}'/></Trigger>
        <Trigger Property='IsSelected' Value='True'><Setter TargetName='b' Property='Background' Value='{DynamicResource Pick}'/></Trigger>
        <Trigger Property='IsKeyboardFocused' Value='True'><Setter TargetName='b' Property='BorderBrush' Value='{DynamicResource Text}'/></Trigger>
      </ControlTemplate.Triggers></ControlTemplate></Setter.Value></Setter>
  </Style>
  <Style TargetType='ScrollBar'>
    <Setter Property='Width' Value='8'/><Setter Property='MinWidth' Value='8'/>
    <Setter Property='Template'><Setter.Value><ControlTemplate TargetType='ScrollBar'>
      <Track x:Name='PART_Track' IsDirectionReversed='True'><Track.Thumb><Thumb><Thumb.Template><ControlTemplate TargetType='Thumb'>
        <Border Background='{DynamicResource Line}' CornerRadius='3' Margin='1,2'/></ControlTemplate></Thumb.Template></Thumb></Track.Thumb></Track>
    </ControlTemplate></Setter.Value></Setter>
  </Style>
</ResourceDictionary>";

    // The Drop: a circle (r 9, centre 16,16 in a 28 box) with a tangent point at (3,3), the hotspot.
    const string Drop = "M3,3 L18.43,7.34 A9,9 0 1 1 7.34,18.43 Z";
    const string Shine = "<Ellipse Canvas.Left='8' Canvas.Top='9.5' Width='9' Height='6' Fill='#59FFFFFF' RenderTransformOrigin='0.5,0.5'><Ellipse.RenderTransform><RotateTransform Angle='-45'/></Ellipse.RenderTransform></Ellipse>";
    const string Surface = "Background='{DynamicResource Bg}' BorderBrush='{DynamicResource Line}' BorderThickness='1'", Pane = "Background='{DynamicResource Pane}' BorderBrush='{DynamicResource Rim}' BorderThickness='1'";

    public const string Pointer = "<Window " + Ns + @"Title='Freefall cursor' Width='640' Height='360' WindowStyle='None' ResizeMode='NoResize' AllowsTransparency='True' Background='Transparent' Topmost='True'
    ShowInTaskbar='False' ShowActivated='False' IsHitTestVisible='False' Focusable='False' FontFamily='Segoe UI Variable Text, Segoe UI' FontSize='12.5'>
  <Canvas>
    <Ellipse x:Name='Ripple' Canvas.Left='307' Canvas.Top='167' Width='26' Height='26' Stroke='{DynamicResource Canopy}' StrokeThickness='2' Opacity='0' RenderTransformOrigin='0.5,0.5'/>
    <Canvas x:Name='Drop' Canvas.Left='317' Canvas.Top='177' Width='28' Height='28' RenderTransformOrigin='0.571,0.571'>
      <Canvas.Effect><DropShadowEffect BlurRadius='16' ShadowDepth='4' Direction='270' Opacity='0.55'/></Canvas.Effect>
      <Path x:Name='Body' Data='" + Drop + @"' Fill='{DynamicResource DropCanopy}'/>" + Shine + @"
      <Path Data='" + Drop + @"' Stroke='#F2FFFFFF' StrokeThickness='1.6' StrokeLineJoin='Miter'/>
      <Path x:Name='Pause' Visibility='Collapsed' Data='M14,12.8 L14,19.2 M18,12.8 L18,19.2' Stroke='White' StrokeThickness='2.2'/>
      <Path x:Name='Check' Visibility='Collapsed' Data='M12.5,16.4 L15.2,19 L19.6,13.4' Stroke='White' StrokeThickness='1.9' StrokeStartLineCap='Round' StrokeEndLineCap='Round'/>
    </Canvas>
    <Border x:Name='Pill' Canvas.Left='290' Canvas.Top='215' Height='28' CornerRadius='14' Padding='11,0,13,0' " + Surface + @">
      <StackPanel Orientation='Horizontal' VerticalAlignment='Center'><Ellipse x:Name='Dot' Width='7' Height='7' Margin='0,1,7,0' Fill='{DynamicResource Canopy}'/>
        <TextBlock x:Name='Label' Foreground='{DynamicResource Text}' FontWeight='SemiBold' MaxWidth='260' TextTrimming='CharacterEllipsis'/></StackPanel></Border>
  </Canvas>
</Window>";

    public const string Bar = "<Window " + Ns + @"Title='Freefall Live' Width='430' SizeToContent='Height' WindowStyle='None' ResizeMode='NoResize' AllowsTransparency='True' Background='Transparent' Topmost='True' ShowInTaskbar='True'
    Foreground='{DynamicResource Text}' FontFamily='Segoe UI Variable Text, Segoe UI' FontSize='14' UseLayoutRounding='True'>
  <Grid><Rectangle x:Name='Plate' Fill='White' Visibility='Hidden' IsHitTestVisible='False'/><StackPanel Margin='0,14,0,16'>
    <Grid Width='340'>
      <Border x:Name='Shadow' CornerRadius='21' Background='{DynamicResource Bg}' IsHitTestVisible='False'><Border.Effect><DropShadowEffect BlurRadius='14' ShadowDepth='3' Direction='270' Opacity='0.35'/></Border.Effect></Border>
      <Border x:Name='Edge' CornerRadius='21' Background='{DynamicResource Pane}' BorderBrush='{DynamicResource Rim}' BorderThickness='1.5' Padding='8,3.5,4,3.5'>
        <DockPanel>
          <Canvas x:Name='Mark' DockPanel.Dock='Left' Width='28' Height='28'><Path x:Name='Body' Data='" + Drop + @"' Fill='{DynamicResource DropCanopy}'/>" + Shine + @"<Path Data='" + Drop + @"' Stroke='#F2FFFFFF' StrokeThickness='1.4'/></Canvas>
          <Grid>
            <DockPanel x:Name='IdleRow'>
              <Button x:Name='Go' DockPanel.Dock='Right' Style='{StaticResource Btn}' AutomationProperties.Name='Start' ToolTip='Start (Enter)' Width='32' Height='32' Padding='0' Margin='2,0,0,0' VerticalAlignment='Bottom'>
                <Path Data='M6,13 L6,1.5 M1,6.5 L6,1.5 L11,6.5' Stroke='White' StrokeThickness='2' StrokeStartLineCap='Round' StrokeEndLineCap='Round' StrokeLineJoin='Round'/></Button>
              <Button x:Name='Mic' DockPanel.Dock='Right' Style='{StaticResource Round}' AutomationProperties.Name='Speak' Width='32' Height='32' MinWidth='0' VerticalAlignment='Bottom'>
                <Canvas Width='14' Height='18'><Rectangle Canvas.Left='4' Width='6' Height='11' RadiusX='3' RadiusY='3' Stroke='{DynamicResource Text}' StrokeThickness='1.5'/><Path Data='M1,8 C1,16 13,16 13,8 M7,14 L7,17.5' Stroke='{DynamicResource Text}' StrokeThickness='1.5'/></Canvas></Button>
              <Grid Margin='7,0,6,0'>
                <TextBox x:Name='Task' AutomationProperties.Name='Task' FontSize='14.5' MinHeight='32' MaxHeight='104' TextWrapping='Wrap' VerticalScrollBarVisibility='Auto' VerticalContentAlignment='Center' Padding='0,4' MaxLength='2000'
                  Background='Transparent' BorderThickness='0' Foreground='{DynamicResource Text}' CaretBrush='{DynamicResource Text}' FocusVisualStyle='{x:Null}'/>
                <TextBlock x:Name='Hint' TextWrapping='Wrap' Text='" + Shell.Ask + @"' FontSize='14.5' Foreground='{DynamicResource Muted}' Margin='3,0,0,0' VerticalAlignment='Center' IsHitTestVisible='False'/>
              </Grid>
            </DockPanel>
            <DockPanel x:Name='RunRow' Visibility='Collapsed' Background='Transparent'>
              <Button x:Name='Stop' DockPanel.Dock='Right' Style='{StaticResource Btn}' Background='{DynamicResource Text}' AutomationProperties.Name='Stop' ToolTip='Stop (or press Esc twice)' Width='32' Height='32' Padding='0' Focusable='False'>
                <Rectangle Width='11' Height='11' RadiusX='2.5' RadiusY='2.5' Fill='{DynamicResource Bg}'/></Button>
              <TextBlock x:Name='RunStep' FontSize='14.5' Margin='10,0,8,1' VerticalAlignment='Center' TextTrimming='CharacterEllipsis'/>
            </DockPanel>
          </Grid>
        </DockPanel>
      </Border>
      <Button x:Name='Close' Style='{StaticResource Round}' AutomationProperties.Name='Hide' Opacity='0' Background='{DynamicResource Bg}' BorderBrush='{DynamicResource Line}' Width='22' Height='22' MinWidth='0' HorizontalAlignment='Right' VerticalAlignment='Top' Margin='0,-9,-7,0'>
        <Path Data='M0,0 L7,7 M7,0 L0,7' Stroke='{DynamicResource Text}' StrokeThickness='1.5'/></Button>
    </Grid>
    <Button x:Name='Target' Style='{StaticResource Chip}' AutomationProperties.Name='Where Freefall may work' HorizontalAlignment='Center' Margin='0,7,0,0'>
      <StackPanel Orientation='Horizontal'><Image x:Name='TargetIcon' Width='15' Height='15' Margin='0,0,6,0'/><TextBlock x:Name='TargetName' MaxWidth='360' TextTrimming='CharacterEllipsis' FontWeight='SemiBold'/>
        <TextBlock x:Name='Note' Foreground='{DynamicResource Muted}' Margin='6,0,0,0'/><Path Data='M0,0 L3.5,3.5 L7,0' Stroke='{DynamicResource Muted}' StrokeThickness='1.5' Margin='7,2,0,0' VerticalAlignment='Center'/></StackPanel></Button>
    <Border x:Name='PickPanel' Visibility='Collapsed' Width='380' Margin='0,7,0,0' CornerRadius='14' Padding='4' " + Pane + @">
      <StackPanel>
        <ListBox x:Name='Apps' AutomationProperties.Name='Where Freefall may work' MaxHeight='250' Background='Transparent' BorderThickness='0' Padding='0' ScrollViewer.HorizontalScrollBarVisibility='Disabled'>
          <ListBox.ItemTemplate><DataTemplate>
            <DockPanel><Image Source='{Binding Icon}' Width='22' Height='22' Margin='0,0,10,0'/>
              <StackPanel><TextBlock Text='{Binding Name}' TextTrimming='CharacterEllipsis' Foreground='{DynamicResource Text}'/>
                <TextBlock Text='{Binding Title}' TextTrimming='CharacterEllipsis' FontSize='12' Foreground='{DynamicResource Muted}'/></StackPanel></DockPanel>
          </DataTemplate></ListBox.ItemTemplate>
        </ListBox>
        <TextBlock x:Name='About' TextWrapping='Wrap' FontSize='12.5' Foreground='{DynamicResource Muted}' Margin='10,7,10,7'/>
      </StackPanel></Border>
    <Border x:Name='AskPanel' Visibility='Collapsed' Width='390' Margin='0,7,0,0' CornerRadius='16' Padding='14,12' " + Pane + @">
      <StackPanel>
        <DockPanel>
          <Grid DockPanel.Dock='Left' Width='30' Height='30' Margin='0,2,12,0' VerticalAlignment='Top' ToolTip='No answer counts as no'>
            <Ellipse Stroke='{DynamicResource Line}' StrokeThickness='2.4'/>
            <Ellipse x:Name='Ring' Stroke='{DynamicResource Hold}' StrokeThickness='2.4' RenderTransformOrigin='0.5,0.5'><Ellipse.RenderTransform><RotateTransform Angle='-90'/></Ellipse.RenderTransform></Ellipse>
            <TextBlock x:Name='AskSecs' FontFamily='Cascadia Mono, Consolas' FontSize='12' FontWeight='SemiBold' HorizontalAlignment='Center' VerticalAlignment='Center'/></Grid>
          <StackPanel>
            <ScrollViewer MaxHeight='220' VerticalScrollBarVisibility='Auto'><TextBlock x:Name='AskWhat' TextWrapping='Wrap' FontWeight='SemiBold'/></ScrollViewer>
            <TextBlock x:Name='AskWhy' TextWrapping='Wrap' FontSize='13' Margin='0,4,0,0' Foreground='{DynamicResource Muted}'/>
          </StackPanel>
        </DockPanel>
        <DockPanel Margin='0,12,0,0'>
          <StackPanel DockPanel.Dock='Right' Orientation='Horizontal'><Button x:Name='No' Style='{StaticResource Plain}' MinWidth='76' Margin='0,0,8,0' Focusable='False'/><Button x:Name='Yes' Style='{StaticResource Btn}' MinWidth='100' Focusable='False'/></StackPanel>
          <TextBlock Text='No answer counts as no.' FontSize='12.5' Foreground='{DynamicResource Muted}' VerticalAlignment='Center'/>
        </DockPanel>
      </StackPanel></Border>
    <Border x:Name='ResultPanel' Visibility='Collapsed' MaxWidth='390' HorizontalAlignment='Center' Margin='0,7,0,0' CornerRadius='16' Padding='14,9' " + Pane + @">
      <ScrollViewer MaxHeight='260' VerticalScrollBarVisibility='Auto'><DockPanel><Ellipse x:Name='ResultDot' DockPanel.Dock='Left' Width='8' Height='8' Margin='0,6,9,0' VerticalAlignment='Top'/><TextBlock x:Name='Result' TextWrapping='Wrap'/></DockPanel></ScrollViewer></Border>
  </StackPanel></Grid>
</Window>";
}
