using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using NAudio.Wave;
using System.Threading.Channels;

namespace Freefall;

// Each request owns its brain and Rust client. No existing listener can receive
// a request without proving knowledge of this launch's random token.
sealed class Session : IDisposable
{
    readonly Channel<string> outgoing = Channel.CreateBounded<string>(128);
    readonly CancellationTokenSource stop = new();
    Process? brain, host;
    WaveInEvent? mic;
    readonly object audioLock = new();
    MemoryStream? heldAudio;
    WaveOutEvent? player;
    BufferedWaveProvider? pcm;
    public bool Recording => mic != null;
    public bool Stopping { get; private set; }
    static readonly WaveFormat Format = new(24000, 16, 1);
    public static string Python
    {
        get
        {
            const string relative = @"brain\python\python.exe";
            string local = Path.Combine(AppContext.BaseDirectory, relative);
            return File.Exists(local) ? local : Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Freefall", relative);
        }
    }
    static string Host => Path.Combine(AppContext.BaseDirectory, "freefall-desktop-host.exe");

    public void Send(object value)
    {
        if (!outgoing.Writer.TryWrite(JsonSerializer.Serialize(value))) stop.Cancel();
    }

    public void Record(Action<string> fail, bool buffer = false)
    {
        if (Recording) return;
        if (buffer) heldAudio = new();
        var input = new WaveInEvent { WaveFormat = Format, BufferMilliseconds = 80 };
        input.DataAvailable += (_, e) =>
        {
            lock (audioLock)
            {
                if (input != mic || e.BytesRecorded == 0) return;
                if (heldAudio == null) Send(new { pcm = Convert.ToHexString(e.Buffer, 0, e.BytesRecorded) });
                else if (heldAudio.Length < 60 * Format.AverageBytesPerSecond)
                    heldAudio.Write(e.Buffer, 0, e.BytesRecorded);
            }
        };
        input.RecordingStopped += (_, e) =>
        {
            if (e.Exception != null) Application.Current?.Dispatcher.InvokeAsync(() => { if (input == mic) fail(e.Exception.Message); });
        };
        mic = input;
        input.StartRecording();
    }
    public void FinishHold() => CloseMic();
    public void SendHeldAudio()
    {
        if (heldAudio == null || heldAudio.Length == 0) throw new IOException("No audio recorded. Hold the shortcut while speaking.");
        var bytes = heldAudio.GetBuffer();
        for (int i = 0; i < heldAudio.Length; i += 24000)
            Send(new { pcm = Convert.ToHexString(bytes, i, Math.Min(24000, (int)heldAudio.Length - i)) });
        Send(new { end = true });
        heldAudio.Dispose();
        heldAudio = null;
    }
    public void EndVoice()
    {
        CloseMic();
        Send(new { end = true });
    }
    void CloseMic()
    {
        var input = mic;
        lock (audioLock) mic = null;
        input?.StopRecording();
        input?.Dispose();
    }
    public void Play(JsonElement bytes)
    {
        if (player == null)
        {
            pcm = new(Format) { BufferDuration = TimeSpan.FromSeconds(30), DiscardOnBufferOverflow = true };
            player = new WaveOutEvent();
            player.Init(pcm);
            player.Play();
        }
        var buffer = bytes.EnumerateArray().Select(x => x.GetByte()).ToArray();
        pcm!.AddSamples(buffer, 0, buffer.Length);
    }
    public void Silence() => pcm?.ClearBuffer();

    internal static ProcessStartInfo StartInfo(string path, params string[] args)
    {
        var info = new ProcessStartInfo(path)
        {
            UseShellExecute = false,
            CreateNoWindow = true,
            RedirectStandardInput = true,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardInputEncoding = new UTF8Encoding(false),
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = AppContext.BaseDirectory
        };
        foreach (var arg in args) info.ArgumentList.Add(arg);
        foreach (var key in info.Environment.Keys.ToArray())
            if (key.StartsWith("FREEFALL_", StringComparison.OrdinalIgnoreCase) || key.EndsWith("_API_KEY", StringComparison.OrdinalIgnoreCase))
                info.Environment.Remove(key);
        return info;
    }

    public async Task Run(Preferences p, bool voice, bool live, Action<string, JsonElement> receive)
    {
        if (!File.Exists(Python)) throw new IOException("Install the Freefall Windows MSI first. The bundled Python brain was not found.");
        if (!File.Exists(Host)) throw new IOException("Keep freefall-desktop-host.exe next to Freefall.exe.");
        var token = stop.Token;
        if (p.Vendor == "chatgpt")
        {
            var state = await ChatGPTPlan.Check(p, false, token);
            if (state != "chatgpt") throw new IOException(ChatGPTPlan.Message(state) + " Open Settings → Models.");
        }
        stop.CancelAfter(TimeSpan.FromSeconds(65));
        using var probe = new TcpListener(IPAddress.Loopback, 0);
        probe.Start();
        int port = ((IPEndPoint)probe.LocalEndpoint).Port;
        probe.Stop();
        string url = $"ws://127.0.0.1:{port}/v1/session";
        string secret = Convert.ToHexString(RandomNumberGenerator.GetBytes(32)).ToLowerInvariant();
        string config = Path.Combine(AppContext.BaseDirectory, "desktop.toml");
        if (!File.Exists(config)) throw new IOException("Missing desktop.toml. Extract the complete package.");
        var start = StartInfo(Python, "-I", "-B", "-m", "freefall.cli", "serve", "--config", config, "--host", "127.0.0.1",
            "--port", port.ToString(), "--provider", p.Model, "--decider", "local", "--only-named-hosted",
            "--stt", voice ? p.Speech : "off");
        start.Environment["FREEFALL_OWNER_TOKEN"] = secret;
        start.Environment["FREEFALL_EXIT_WITH_APP"] = "1";
        start.Environment["FREEFALL_GROUNDER"] = "";
        start.Environment["FREEFALL_LOG_SESSIONS"] = "false";
        if (p.Vendor == "chatgpt") ChatGPTPlan.Configure(start, p);
        foreach (var key in new[] { p.Agent.Key, live ? "GEMINI_API_KEY" : "", voice && p.Speech.StartsWith("openai:") ? "OPENAI_API_KEY" : "" })
            if (key.Length > 0) start.Environment[key] = p.Keys.GetValueOrDefault(key) ?? Environment.GetEnvironmentVariable(key);
        brain = Process.Start(start) ?? throw new IOException("Could not start the brain.");
        brain.BeginOutputReadLine();
        var brainError = brain.StandardError.ReadToEndAsync();
        while (true)
        {
            token.ThrowIfCancellationRequested();
            if (brain.HasExited) throw new IOException("Brain startup failed. " + SafeError(await brainError, p));
            using var check = new TcpClient();
            try { await check.ConnectAsync(IPAddress.Loopback, port, token); break; }
            catch (SocketException) { await Task.Delay(100, token); }
        }
        var client = StartInfo(Host, "--brain", url, "--mode", p.Mode.ToLowerInvariant());
        client.Environment["FREEFALL_OWNER_TOKEN"] = secret;
        client.Environment["FREEFALL_OWNER_BRAIN"] = url;
        if (p.Demo) client.ArgumentList.Add("--fake");
        else if (p.Target != "")
        {
            client.ArgumentList.Add("--private");
            client.ArgumentList.Add(p.Target);
        }
        host = Process.Start(client) ?? throw new IOException("Could not start Windows capture.");
        var clientError = host.StandardError.ReadToEndAsync();
        var writer = WriteAsync(host, token);
        try
        {
            while (await host.StandardOutput.ReadLineAsync(token) is string line)
            {
                using var doc = JsonDocument.Parse(line);
                var kind = doc.RootElement.GetProperty("type").GetString()!;
                var data = doc.RootElement.GetProperty("data");
                if (kind == "ready")
                {
                    if (data.GetProperty("provider").GetString() != p.Model)
                        throw new IOException("The brain selected another planner. Check Models and try again.");
                    stop.CancelAfter(live ? Timeout.InfiniteTimeSpan : TimeSpan.FromMinutes(5));
                }
                if (!Stopping) receive(kind, data);
            }
            await host.WaitForExitAsync(token);
            if (!Stopping && host.ExitCode != 0) throw new IOException(SafeError(await clientError, p));
        }
        finally
        {
            outgoing.Writer.TryComplete();
            try { await writer; } catch (IOException) { }
        }
    }

    public static string Redact(string text, Preferences p)
    {
        foreach (var key in Agent.All.Select(a => a.Key).Where(k => k != ""))
        {
            var value = p.Keys.GetValueOrDefault(key) ?? Environment.GetEnvironmentVariable(key);
            if (!string.IsNullOrEmpty(value)) text = text.Replace(value, "[redacted]");
        }
        return text;
    }
    static string SafeError(string text, Preferences p)
    {
        text = Redact(text, p);
        return text.Split('\n').FirstOrDefault(x => x.StartsWith("Error:", StringComparison.OrdinalIgnoreCase))?.Trim()
            ?? text.Trim().Split('\n').Last().Trim();
    }
    async Task WriteAsync(Process process, CancellationToken token)
    {
        try
        {
            await foreach (var line in outgoing.Reader.ReadAllAsync(token).ConfigureAwait(false))
                await process.StandardInput.WriteLineAsync(line.AsMemory(), token).ConfigureAwait(false);
        }
        catch (IOException) { stop.Cancel(); }
    }
    public void Stop()
    {
        Stopping = true;
        CloseMic();
        Silence();
        Send(new { stop = true });
        stop.CancelAfter(500);
    }
    public void Dispose()
    {
        stop.Cancel();
        outgoing.Writer.TryComplete();
        CloseMic();
        heldAudio?.Dispose();
        player?.Dispose();
        foreach (var process in new[] { host, brain })
        {
            if (process == null) continue;
            try
            {
                try { process.StandardInput.Close(); } catch (IOException) { }
                if (!process.WaitForExit(200)) process.Kill(true);
            }
            catch (InvalidOperationException) { }
            process.Dispose();
        }
        stop.Dispose();
    }
}
