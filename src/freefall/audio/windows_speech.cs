using System;
using System.Globalization;
using System.IO;
using System.Speech.Recognition;
using System.Text;
using System.Threading;

internal static class WindowsDictation {
    private static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        try {
            var culture = new CultureInfo(args.Length == 0 ? "en-US" : args[0]);
            using (var audio = new MemoryStream()) {
                using (var input = Console.OpenStandardInput()) {
                    var buffer = new byte[8192];
                    int count;
                    while ((count = input.Read(buffer, 0, buffer.Length)) > 0) {
                        if (audio.Length + count > 8000000) return 2;
                        audio.Write(buffer, 0, count);
                    }
                }
                audio.Position = 0;
                using (var engine = new SpeechRecognitionEngine(culture)) {
                    engine.LoadGrammar(new DictationGrammar());
                    engine.SetInputToWaveStream(audio);
                    var text = new StringBuilder();
                    bool failed = false;
                    using (var finished = new ManualResetEvent(false)) {
                        engine.SpeechRecognized += delegate(object sender, SpeechRecognizedEventArgs e) {
                            if (e.Result.Confidence >= 0.35f) {
                                lock (text) {
                                    if (text.Length > 0) text.Append(' ');
                                    text.Append(e.Result.Text);
                                }
                            }
                        };
                        engine.RecognizeCompleted += delegate(object sender, RecognizeCompletedEventArgs e) {
                            failed = e.Error != null || e.Cancelled;
                            finished.Set();
                        };
                        engine.RecognizeAsync(RecognizeMode.Multiple);
                        if (!finished.WaitOne(TimeSpan.FromSeconds(25))) {
                            engine.RecognizeAsyncCancel();
                            return 2;
                        }
                        if (failed) return 2;
                    }
                    Console.WriteLine(text.ToString());
                }
            }
            return 0;
        } catch (Exception) {
            // Never echo audio, transcript or machine paths in failures.
            Console.Error.WriteLine("Windows offline dictation unavailable.");
            return 2;
        }
    }
}
