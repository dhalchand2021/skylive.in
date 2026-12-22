// The liquid glass of the bar: what is behind it, softly blurred, bent at the edges,
// with light on the rim. Windows has no such material, so this reads the screen behind
// the bar with the Magnification API, which can leave the bar itself out, and draws the
// glass with a pixel shader. Nothing of that picture is kept or sent.
// Where that is not possible, or "Transparency effects" is off, the bar stays solid.
using System;
using System.Collections.Generic;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Interop;
using System.Windows.Media;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using System.Windows.Media.Media3D;
using System.Windows.Threading;

class GlassEffect : ShaderEffect
{
    // Lengths are WPF units. A shape is its middle (xy) and half its size (zw).
    const string Hlsl = @"
sampler2D sharp : register(s1); sampler2D soft : register(s2);
float4 size : register(c0);  // of the window; z: screen pixels per unit
float4 view : register(c1);  // from a place in the window to one in the picture: * xy + zw
float4 look : register(c2);  // x: 1 dark, 0 light; y: how much of the focus colour
float4 focus : register(c3);
float4 a : register(c4); float4 b : register(c5); float4 c : register(c6); float4 d : register(c7);

float box(float2 p, float4 s)
{
    float r = min(s.w, 20); float2 q = abs(p - s.xy) - s.zw + r;
    return length(max(q, 0)) + min(max(q.x, q.y), 0) - r;
}
float join(float x, float y) { float h = max(9 - abs(x - y), 0) / 9; return min(x, y) - h * h * 2.25; } // like two drops
float map(float2 p) { return join(join(box(p, a), box(p, b)), join(box(p, c), box(p, d))); }

float4 main(float2 uv : TEXCOORD) : COLOR
{
    float2 p = uv * size.xy;
    float e = map(p); // distance to the edge, negative inside
    float2 n = normalize(float2(map(p + float2(0.5, 0)) - map(p - float2(0.5, 0)), map(p + float2(0, 0.5)) - map(p - float2(0, 0.5))) + 1e-5);

    float t = saturate(1 + e / 13); float bend = 1 - sqrt(1 - t * t * 0.96); // the rim is a rounded slope
    float2 q = p - n * bend * 24;
    float2 at = q * view.xy + view.zw, spread = n * bend * 2.2 * view.xy;
    float3 clear = float3(tex2D(sharp, at + spread).r, tex2D(sharp, at).g, tex2D(sharp, at - spread).b);
    float3 col = lerp(tex2D(soft, at).rgb, clear, smoothstep(0.05, 0.8, t) * 0.7);

    float light = dot(col, float3(0.3, 0.59, 0.11));
    col = saturate(light + (col - light) * 1.9);
    float card = saturate((min(p.y > c.y - c.w - 3 ? c.w : 0, 60) + min(p.y > d.y - d.w - 3 ? d.w : 0, 60) - 14) / 40) * 0.32; // calmer behind more text
    float3 night = 0.06 + col * 0.66 / (1 + 1.1 * light), day = 1 - (1 - col) * 0.42 / (1.35 - 0.35 * light);
    col = lerp(lerp(day, float3(0.97, 0.97, 0.98), card), lerp(night, float3(0.09, 0.095, 0.12), card), look.x);

    float up = dot(n, float2(-0.45, -0.893)), shine = pow(abs(up), 2.5); // light from the top left, and its echo
    float main = look.y * saturate(1.5 - abs(box(p, a) - e)); // the focus colour is for the bar itself
    float rim = smoothstep(-1.5, -0.6, e), slope = smoothstep(-11, 0, e);
    col += slope * slope * (up > 0 ? 0.24 : 0.09) * shine * lerp(0.6, 1, look.x);
    float3 lit = lerp(1, focus.rgb, main * (1 - 0.35 * shine));
    col = lerp(col, lit, rim * lerp(0.22 + 0.7 * shine, 0.95, main * 0.75));

    float inside = saturate(0.5 - e * size.z);
    float dark = 0.27 * exp(-max(map(p - float2(0, 3)), 0) / 5.5), halo = main * 0.2 * exp(-max(e, 0) / 3.5), fade = saturate((14 - e) / 7);
    float3 around = focus.rgb * halo * fade; float cover = (dark + halo - dark * halo) * fade;
    return float4(lerp(around, col, inside), lerp(cover, 1, inside));
}";

    [DllImport("d3dcompiler_47.dll")]
    static extern int D3DCompile(byte[] src, IntPtr n, string name, IntPtr defines, IntPtr include, string entry, string target, uint f1, uint f2, out IBlob code, out IBlob errors);
    [ComImport, Guid("8BA5FB08-5195-40e2-AC58-0D989C3A0102"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IBlob { [PreserveSig] IntPtr Data(); [PreserveSig] IntPtr Size(); }
    static byte[] Bytes(IBlob x) { var y = new byte[(int)x.Size()]; Marshal.Copy(x.Data(), y, 0, y.Length); return y; }

    static DependencyProperty Four(string name, int register) { return DependencyProperty.Register(name, typeof(Point4D), typeof(GlassEffect), new UIPropertyMetadata(new Point4D(-999, -999, 0, 0), PixelShaderConstantCallback(register))); }
    public static readonly DependencyProperty SizeP = Four("Size", 0), ViewP = Four("View", 1), LookP = Four("Look", 2), FocusP = Four("Focus", 3);
    public static readonly DependencyProperty[] Shapes = { Four("A", 4), Four("B", 5), Four("C", 6), Four("D", 7) };
    public static readonly DependencyProperty SharpP = RegisterPixelShaderSamplerProperty("Sharp", typeof(GlassEffect), 1, SamplingMode.Bilinear), SoftP = RegisterPixelShaderSamplerProperty("Soft", typeof(GlassEffect), 2, SamplingMode.Bilinear);

    public GlassEffect()
    {
        byte[] src = Encoding.ASCII.GetBytes(Hlsl); IBlob code, errors;
        if (D3DCompile(src, (IntPtr)src.Length, null, IntPtr.Zero, IntPtr.Zero, "main", "ps_3_0", 0, 0, out code, out errors) < 0)
            throw new InvalidOperationException(errors == null ? "no shader" : Encoding.ASCII.GetString(Bytes(errors)));
        var shader = new PixelShader(); shader.SetStreamSource(new MemoryStream(Bytes(code)));
        PixelShader = shader;
        foreach (var p in new[] { SizeP, ViewP, LookP, FocusP, Shapes[0], Shapes[1], Shapes[2], Shapes[3], SharpP, SoftP }) UpdateShaderValue(p);
    }
}

// Reads the screen behind one window, on its own thread, about 30 times a second while asked to.
class Behind
{
    [StructLayout(LayoutKind.Sequential)] struct Header { public uint W, H; public Guid Format; public uint Stride, Offset; public UIntPtr Size; }
    delegate bool Scaled(IntPtr h, IntPtr src, Header sh, IntPtr dst, Header dh, Win32.Box un, Win32.Box clip, IntPtr dirty);
    [DllImport("Magnification.dll")] static extern bool MagInitialize();
    [DllImport("Magnification.dll")] static extern bool MagSetWindowSource(IntPtr h, Win32.Box r);
    [DllImport("Magnification.dll")] static extern bool MagSetWindowFilterList(IntPtr h, uint mode, int n, IntPtr[] w);
    [DllImport("Magnification.dll")] static extern bool MagSetImageScalingCallback(IntPtr h, Scaled f);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern IntPtr CreateWindowEx(int ex, string c, string t, int st, int x, int y, int w, int h, IntPtr p, IntPtr m, IntPtr i, IntPtr l);
    [DllImport("user32.dll")] static extern bool SetLayeredWindowAttributes(IntPtr h, uint k, byte a, uint f);

    public class Picture { public Win32.Box At; public int W, H; public byte[] Sharp, Soft; }
    public event Action<Picture> New; // on the thread that made this
    public volatile bool On;
    readonly Dispatcher ui = Dispatcher.CurrentDispatcher;
    readonly IntPtr window; readonly IntPtr[] leaveOut;
    class Reader { public IntPtr Window; public int W, H; }
    readonly List<Reader> readers = new List<Reader>(); // of fixed sizes: Windows' magnifier crashes when it is resized
    readonly double scale; Scaled keep; byte[] now, last; Win32.Box lastAt; int w, h;
    volatile bool shown = true; readonly double width;
    const int More = 40; // around the bar, so that a moved one still has its picture

    public Behind(IntPtr window, double width, double scale, params IntPtr[] leaveOut)
    {
        this.window = window; this.width = width; this.scale = scale; this.leaveOut = leaveOut;
        var t = new Thread(Run) { IsBackground = true }; t.SetApartmentState(ApartmentState.STA); t.Start();
    }

    void Run()
    {
        if (!MagInitialize()) return;
        keep = Got; int W = (int)(width * scale) + 2 * More & ~1;
        foreach (int tall in new[] { 170, 400, 760 })
        {
            int H = (int)(tall * scale) + 2 * More & ~1;
            IntPtr host = CreateWindowEx(0x80000 | 0x20 | 0x80 | 0x08000000, "Static", "", unchecked((int)0x80000000), 0, 0, W, H, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero); // never shown
            SetLayeredWindowAttributes(host, 0, 255, 2);
            IntPtr m = CreateWindowEx(0, "Magnifier", "", 0x40000000 | 0x10000000, 0, 0, W, H, host, IntPtr.Zero, IntPtr.Zero, IntPtr.Zero);
            if (m == IntPtr.Zero || !MagSetImageScalingCallback(m, keep) || !MagSetWindowFilterList(m, 0, leaveOut.Length, leaveOut)) return;
            readers.Add(new Reader { Window = m, W = W, H = H });
        }
        var tick = new DispatcherTimer(DispatcherPriority.Normal) { Interval = TimeSpan.FromMilliseconds(33) };
        tick.Tick += delegate { if (On && shown) Look(); };
        tick.Start();
        Dispatcher.Run();
    }

    void Look()
    {
        Win32.Box r;
        if (!Win32.GetWindowRect(window, out r)) return;
        var all = System.Windows.Forms.SystemInformation.VirtualScreen; int need = r.B - r.T + More;
        Reader by = readers.Find(delegate(Reader x) { return x.H >= need; }) ?? readers[readers.Count - 1];
        r.L = Math.Max(all.Left, Math.Min(r.L - More, all.Right - by.W)); r.T = Math.Max(all.Top, Math.Min(r.T - More, all.Bottom - by.H)); r.R = r.L + by.W; r.B = r.T + by.H;
        now = null;
        if (!MagSetWindowSource(by.Window, r) || now == null || w != by.W || h != by.H) return;
        if (last != null && last.Length == now.Length && r.Equals(lastAt) && Same(now, last)) return;
        last = now; lastAt = r;
        var p = new Picture { At = r, W = w, H = h, Sharp = now, Soft = Blur(now, w, h) };
        shown = false;
        ui.BeginInvoke(DispatcherPriority.Render, new Action(delegate { try { New(p); } finally { shown = true; } }));
    }

    [DllImport("msvcrt.dll", CallingConvention = CallingConvention.Cdecl)] static extern int memcmp(byte[] a, byte[] b, UIntPtr n);
    static bool Same(byte[] a, byte[] b) { return memcmp(a, b, (UIntPtr)a.Length) == 0; }

    bool Got(IntPtr m, IntPtr src, Header s, IntPtr dst, Header d, Win32.Box un, Win32.Box clip, IntPtr dirty)
    {
        w = (int)s.W; h = (int)s.H; var b = new byte[w * h * 4];
        for (int y = 0; y < h; y++) Marshal.Copy(src + (int)(s.Offset + y * s.Stride), b, y * w * 4, w * 4);
        now = b;
        return true;
    }

    // Half the size, then two box blurs each way: close to a Gaussian, and quick.
    public static byte[] Blur(byte[] src, int w, int h)
    {
        int W = w / 2, H = h / 2; var a = new byte[W * H * 4]; var t = new byte[a.Length];
        for (int y = 0; y < H; y++) for (int x = 0; x < W; x++)
        {
            int i = (y * 2 * w + x * 2) * 4, o = (y * W + x) * 4;
            for (int k = 0; k < 3; k++) a[o + k] = (byte)((src[i + k] + src[i + 4 + k] + src[i + w * 4 + k] + src[i + w * 4 + 4 + k]) >> 2);
        }
        for (int pass = 0; pass < 2; pass++) { Sweep(a, t, W, H, 4, W * 4); Sweep(t, a, H, W, W * 4, 4); }
        return a;
    }
    static void Sweep(byte[] a, byte[] o, int n, int lines, int step, int next)
    {
        const int R = 5;
        for (int l = 0; l < lines; l++) for (int k = 0; k < 3; k++)
        {
            int at = l * next + k, sum = a[at] * (R + 1);
            for (int i = 0; i < R; i++) sum += a[at + Math.Min(i, n - 1) * step];
            for (int i = 0; i < n; i++)
            {
                sum += a[at + Math.Min(i + R, n - 1) * step] - (i == 0 ? a[at] : a[at + Math.Max(i - R - 1, 0) * step]);
                o[at + i * step] = (byte)(sum / (2 * R + 1));
            }
        }
    }
}

// Lies behind the bar's panels and draws their glass. Panels that open grow out of the one above.
class Glass
{
    readonly GlassEffect e; readonly Behind behind; readonly Window window; readonly FrameworkElement plate; readonly FrameworkElement[][] panes;
    readonly Rect[] from = new Rect[4], to = new Rect[4]; readonly DateTime[] since = new DateTime[4];
    WriteableBitmap sharp, soft; Win32.Box at; double active; bool wanted, moving;

    // Null: not here. panes: up to four places, each with the panels that can be there.
    public static Glass Try(Window window, FrameworkElement plate, IntPtr[] leaveOut, params FrameworkElement[][] panes)
    {
        try
        {
            if (SystemParameters.HighContrast || SystemParameters.IsRemoteSession || !RenderCapability.IsPixelShaderVersionSupported(3, 0)) return null;
            if (!Equals(Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "EnableTransparency", 1), 1)) return null;
            return new Glass(window, plate, leaveOut, panes);
        }
        catch (Exception) { return null; }
    }

    public event Action Ready; // the first picture is there

    Glass(Window window, FrameworkElement plate, IntPtr[] leaveOut, FrameworkElement[][] panes)
    {
        this.window = window; this.plate = plate; this.panes = panes;
        e = new GlassEffect();
        IntPtr h = new WindowInteropHelper(window).Handle;
        behind = new Behind(h, window.Width, HwndSource.FromHwnd(h).CompositionTarget.TransformToDevice.M11, leaveOut) { On = window.IsVisible };
        behind.New += Show;
        window.LayoutUpdated += delegate { if (sharp != null) Shape(); };
        window.LocationChanged += delegate { View(); };
        window.IsVisibleChanged += delegate { behind.On = window.IsVisible; };
    }

    public void Colours(bool dark, Color focus)
    {
        e.SetValue(GlassEffect.FocusP, new Point4D(focus.R / 255.0, focus.G / 255.0, focus.B / 255.0, 1));
        night = dark ? 1 : 0; e.SetValue(GlassEffect.LookP, new Point4D(night, active, 0, 0));
    }
    double night = 1;
    public bool Focus { set { wanted = value; Move(); } }

    void Show(Behind.Picture p)
    {
        bool first = sharp == null;
        if (first || sharp.PixelWidth != p.W || sharp.PixelHeight != p.H)
        {
            sharp = new WriteableBitmap(p.W, p.H, 96, 96, PixelFormats.Bgr32, null); soft = new WriteableBitmap(p.W / 2, p.H / 2, 96, 96, PixelFormats.Bgr32, null);
            e.SetValue(GlassEffect.SharpP, new ImageBrush(sharp)); e.SetValue(GlassEffect.SoftP, new ImageBrush(soft));
        }
        sharp.WritePixels(new Int32Rect(0, 0, p.W, p.H), p.Sharp, p.W * 4, 0);
        soft.WritePixels(new Int32Rect(0, 0, p.W / 2, p.H / 2), p.Soft, p.W / 2 * 4, 0);
        at = p.At;
        if (first) { plate.Effect = e; if (Ready != null) Ready(); Shape(); }
        View();
    }

    void View()
    {
        Win32.Box w; var s = PresentationSource.FromVisual(window);
        if (sharp == null || s == null || !Win32.GetWindowRect(new WindowInteropHelper(window).Handle, out w)) return;
        double k = s.CompositionTarget.TransformToDevice.M11, W = sharp.PixelWidth, H = sharp.PixelHeight;
        e.SetValue(GlassEffect.ViewP, new Point4D(k / W, k / H, (w.L - at.L) / W, (w.T - at.T) / H));
        e.SetValue(GlassEffect.SizeP, new Point4D(plate.ActualWidth, plate.ActualHeight, k, 0));
    }

    static bool Calm { get { return !SystemParameters.ClientAreaAnimation; } }

    void Shape()
    {
        for (int i = 0; i < 4; i++)
        {
            var pane = Array.Find(panes[i], delegate(FrameworkElement x) { return x.IsVisible && x.ActualWidth > 0; });
            Rect r = pane == null ? Rect.Empty : new Rect(pane.TranslatePoint(new Point(), plate), pane.RenderSize);
            if (r == to[i]) continue;
            bool opens = to[i].IsEmpty || to[i].Width == 0;
            Rect above = i > 0 ? to[0] : r;
            from[i] = opens && !r.IsEmpty && !above.IsEmpty && i > 0 ? new Rect(above.X + above.Width / 2 - r.Width / 4, above.Bottom - 26, r.Width / 2, 22) : opens ? r : Now(i);
            if (opens && pane != null && i > 0 && !Calm)
            {
                var show = new System.Windows.Media.Animation.DoubleAnimationUsingKeyFrames { FillBehavior = System.Windows.Media.Animation.FillBehavior.Stop }; // once its glass is there
                foreach (var k in new[] { new Point(0, 0), new Point(110, 0), new Point(280, 1) }) show.KeyFrames.Add(new System.Windows.Media.Animation.LinearDoubleKeyFrame(k.Y, TimeSpan.FromMilliseconds(k.X)));
                pane.BeginAnimation(UIElement.OpacityProperty, show);
            }
            to[i] = r; since[i] = DateTime.Now;
        }
        View(); Move();
    }

    Rect Now(int i) // a soft spring: quick, a little too far, back
    {
        if (to[i].IsEmpty || from[i].IsEmpty || from[i].Width == 0) return to[i];
        double t = Calm ? 9 : (DateTime.Now - since[i]).TotalSeconds, k = 1 - Math.Exp(-13 * t) * Math.Cos(11 * t);
        if (t > 0.6) return to[i];
        Func<double, double, double> mix = delegate(double x, double y) { return x + (y - x) * k; };
        return new Rect(mix(from[i].X, to[i].X), mix(from[i].Y, to[i].Y), Math.Max(1, mix(from[i].Width, to[i].Width)), Math.Max(1, mix(from[i].Height, to[i].Height)));
    }

    void Move() { if (!moving) { moving = true; CompositionTarget.Rendering += Frame; } }
    void Frame(object s, EventArgs a)
    {
        bool still = true;
        for (int i = 0; i < 4; i++)
        {
            Rect r = Now(i); if (r != to[i]) still = false;
            e.SetValue(GlassEffect.Shapes[i], r.IsEmpty || r.Width == 0 ? new Point4D(-999, -999, 0, 0) : new Point4D(r.X + r.Width / 2, r.Y + r.Height / 2, r.Width / 2, r.Height / 2));
        }
        double goal = wanted ? 1 : 0; active = Calm || Math.Abs(goal - active) < 0.02 ? goal : active + (goal - active) * 0.2; if (active != goal) still = false;
        e.SetValue(GlassEffect.LookP, new Point4D(night, active, 0, 0));
        if (still) { CompositionTarget.Rendering -= Frame; moving = false; }
    }
}
