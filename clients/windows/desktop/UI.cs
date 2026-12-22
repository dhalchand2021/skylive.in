using System.Windows.Automation;
using System.Windows.Controls.Primitives;
using System.Windows.Media.Effects;
using System.Windows.Media.Imaging;
using Microsoft.Win32;

namespace Freefall;

static class UI
{
    public static bool Dark { get; private set; }
    public static void Palette(string theme)
    {
        Dark = theme == "Dark" || (theme == "System" &&
            Registry.GetValue(@"HKEY_CURRENT_USER\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize", "AppsUseLightTheme", 1) is 0);
        string[] names = ["surface", "card", "track", "ink", "sub", "muted", "line", "action", "accent", "orange", "ok", "danger", "warm"];
        string[] colors = Dark
            ? ["17191F", "22252D", "30333C", "F3F4F7", "B4B9C4", "989FAD", "3A3E48", "C93C12", "FF9A78", "FF7448", "4FD39A", "FF8895", "3A2620"]
            : ["FFFFFF", "F6F7F9", "EFF0F3", "15171C", "50555F", "717784", "D5D8DE", "C93C12", "B33A10", "FF5B2E", "137A50", "BB2649", "FFF3EE"];
        for (int i = 0; i < names.Length; i++) Application.Current.Resources[names[i]] = Hex(colors[i]);
    }
    public static SolidColorBrush Hex(string hex) => new((Color)ColorConverter.ConvertFromString("#" + hex));
    public static Brush B(string key) => key switch
    {
        "none" => Brushes.Transparent,
        "white" => Brushes.White,
        _ => (Brush)Application.Current.Resources[key]
    };
    public static T Space<T>(this T c, double l = 0, double t = 0, double r = 0, double b = 0) where T : FrameworkElement
    {
        c.Margin = new Thickness(l, t, r, b);
        return c;
    }
    public static T Named<T>(this T c, string name) where T : FrameworkElement
    {
        AutomationProperties.SetName(c, name);
        c.ToolTip = name;
        return c;
    }
    public static TextBlock Txt(string value, double size = 14, string color = "ink", bool bold = false) => new()
    {
        Text = value,
        FontSize = size,
        Foreground = B(color),
        TextWrapping = TextWrapping.Wrap,
        FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
        VerticalAlignment = VerticalAlignment.Center
    };
    public static TextBlock Icon(string glyph, double size = 16, string color = "ink")
    {
        var text = Txt(glyph, size, color);
        text.FontFamily = new FontFamily("Segoe Fluent Icons, Segoe MDL2 Assets");
        text.HorizontalAlignment = HorizontalAlignment.Center;
        return text;
    }
    public static Border Box(UIElement? child, string bg = "card", double pad = 12, double radius = 10, string stroke = "none") => new()
    {
        Child = child,
        Background = B(bg),
        Padding = new Thickness(pad),
        CornerRadius = new CornerRadius(radius),
        BorderBrush = B(stroke),
        BorderThickness = new Thickness(stroke == "none" ? 0 : 1)
    };
    static StackPanel Stack(Orientation direction, UIElement[] items)
    {
        var panel = new StackPanel { Orientation = direction };
        foreach (var c in items) panel.Children.Add(c);
        return panel;
    }
    public static StackPanel Col(params UIElement[] items) => Stack(Orientation.Vertical, items);
    public static StackPanel Row(params UIElement[] items) => Stack(Orientation.Horizontal, items);
    public static DockPanel Pair(UIElement left, FrameworkElement right)
    {
        var dock = new DockPanel();
        right.VerticalAlignment = VerticalAlignment.Center;
        DockPanel.SetDock(right, Dock.Right);
        dock.Children.Add(right);
        dock.Children.Add(left);
        return dock;
    }
    public static UniformGrid Equal(int columns, params UIElement[] items)
    {
        var grid = new UniformGrid { Columns = columns };
        foreach (var item in items) grid.Children.Add(item);
        return grid;
    }
    public static Button Btn(object label, Action click, string bg = "none", string color = "ink", double size = 14)
    {
        var button = new Button { Content = label, Foreground = B(color), Background = B(bg), FontSize = size, FontWeight = FontWeights.SemiBold };
        button.Click += (_, _) => click();
        return button;
    }
    public static Button ActionButton(string label, Action click)
    {
        var button = Btn(label, click, "action", "white", 15);
        button.Padding = new Thickness(19, 10, 19, 10);
        return button;
    }
    public static Button Link(string label, Action click)
    {
        var b = Btn(label, click, "none", "accent", 13);
        b.Padding = new Thickness(5, 4, 5, 4);
        return b;
    }
    public static Button Symbol(string glyph, string name, Action click, double size = 16) =>
        Btn(Icon(glyph, size, "sub"), click).Named(name);
    public static Border Rule() => Box(null, "line", 0, 0).Size(double.NaN, 1);
    public static T Size<T>(this T item, double w, double h = double.NaN) where T : FrameworkElement
    {
        item.Width = w; item.Height = h; return item;
    }
    public static ScrollViewer Scroll(UIElement c) => new() { Content = c, VerticalScrollBarVisibility = ScrollBarVisibility.Auto, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
    public static CheckBox Switch(string label, bool value, Action<bool> change)
    {
        var box = new CheckBox { IsChecked = value, VerticalAlignment = VerticalAlignment.Center }.Named(label);
        box.Click += (_, _) => change(box.IsChecked == true);
        return box;
    }
    public static FrameworkElement Toggle(string name, string detail, bool value, Action<bool> change) =>
        Pair(Col(Txt(name, 14, "ink", true), Txt(detail, 13, "sub").Space(t: 3, r: 12)), Switch(name, value, change)).Space(t: 6, b: 6);
    public static TextBox Field(string value, string label) => new TextBox
    {
        Text = value,
        FontSize = 14,
        Padding = new Thickness(9, 7, 9, 7),
        BorderThickness = new Thickness(1),
        Background = B("surface"),
        BorderBrush = B("line"),
        Foreground = B("ink"),
        CaretBrush = B("ink"),
        VerticalContentAlignment = VerticalAlignment.Center
    }.Named(label);
    public static FrameworkElement Tabs(string[] labels, string selected, Action<string> change, Func<string, bool>? enabled = null)
    {
        var grid = Equal(labels.Length);
        foreach (var name in labels)
        {
            var b = Btn(name, () => change(name), name == selected ? "surface" : "none", name == selected ? "ink" : "sub", 13);
            b.FontWeight = name == selected ? FontWeights.SemiBold : FontWeights.Normal;
            b.Padding = new Thickness(2, 6, 2, 6);
            if (enabled != null) b.IsEnabled = enabled(name);
            if (!b.IsEnabled && name == "Drive") { b.ToolTip = "Drive is gated in the Windows preview."; ToolTipService.SetShowOnDisabled(b, true); }
            if (name == selected) b.Effect = new DropShadowEffect { BlurRadius = 4, ShadowDepth = 1, Opacity = .14 };
            grid.Children.Add(b);
        }
        return Box(grid, "track", 3, 10);
    }
    public static FrameworkElement DropMark(double size)
    {
        var canvas = new Canvas { Width = 64, Height = 64 };
        canvas.Children.Add(new System.Windows.Shapes.Path
        {
            Data = Geometry.Parse("M 4,4 C 19,9 42,12 50,18 C 76,38 47,73 25,55 C 15,48 10,22 4,4 Z"),
            Fill = new LinearGradientBrush(Color.FromRgb(255, 148, 91), Color.FromRgb(251, 68, 21), 65),
            Stroke = Brushes.White,
            StrokeThickness = 2.6
        });
        canvas.Children.Add(new System.Windows.Shapes.Path { Data = Geometry.Parse("M21 28 C19 22 33 14 36 21 C38 27 24 36 21 28"), Fill = Hex("FFA98B") });
        return new Viewbox { Child = canvas, Width = size, Height = size, VerticalAlignment = VerticalAlignment.Center };
    }
    public static FrameworkElement Hero(string caption)
    {
        var grid = new Grid { Height = 115, Background = new LinearGradientBrush(Dark ? Hex("1E2747").Color : Hex("95B9ED").Color, Dark ? Hex("5A3542").Color : Hex("FAB38D").Color, 90) };
        var art = Row(DropMark(68), Txt(caption, 20, "ink", true).Space(l: 14));
        art.HorizontalAlignment = HorizontalAlignment.Center;
        grid.Children.Add(art);
        return grid;
    }
    public static void Shot(FrameworkElement c, string name)
    {
        c.UpdateLayout();
        var bmp = new RenderTargetBitmap((int)Math.Ceiling(c.ActualWidth), (int)Math.Ceiling(c.ActualHeight), 96, 96, PixelFormats.Pbgra32);
        bmp.Render(c);
        var png = new PngBitmapEncoder();
        png.Frames.Add(BitmapFrame.Create(bmp));
        using var stream = File.Create(Path.Combine(App.SmokeDirectory, name + ".png"));
        png.Save(stream);
    }
}

class Sheet : Window
{
    protected readonly DockPanel Body = new();
    public Sheet(string title, double width, double height)
    {
        Title = title; Width = width; Height = Math.Min(height, SystemParameters.WorkArea.Height - 18);
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        WindowStyle = WindowStyle.None;
        ResizeMode = ResizeMode.NoResize;
        AllowsTransparency = true; Background = Brushes.Transparent;
        FontFamily = new FontFamily("Segoe UI Variable Text, Segoe UI");
        FontSize = 14;
        TextOptions.SetTextFormattingMode(this, TextFormattingMode.Display);
        Content = Box(Body, "surface", 0, 16, "line");
        PreviewKeyDown += (_, e) => { if (e.Key == Key.Escape && this is not PanelWindow && this is not Setup) Close(); };
    }
    protected void Docked(FrameworkElement element, Dock side)
    {
        DockPanel.SetDock(element, side);
        Body.Children.Add(element);
    }
    protected T Drag<T>(T el) where T : FrameworkElement
    {
        el.MouseLeftButtonDown += (_, e) => { if (e.ButtonState == MouseButtonState.Pressed) DragMove(); };
        return el;
    }
    protected void Header(string title)
    {
        var bar = Pair(Row(DropMark(22), Txt(title, 15, "ink", true).Space(l: 8)), Symbol("\uE8BB", "Close", Close, 13));
        bar.Background = Brushes.Transparent;
        Docked(Drag(bar).Space(16, 9, 8, 9), Dock.Top);
        Docked(Rule(), Dock.Top);
    }
}
