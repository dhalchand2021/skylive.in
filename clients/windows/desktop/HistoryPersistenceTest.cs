namespace Freefall;

// Exercise the same DPAPI and JSON path as the panel, with only synthetic data.
static class HistoryPersistenceTest
{
    public static void Run()
    {
        var directory = Directory.CreateTempSubdirectory("Freefall-Test-");
        string path = Path.Combine(directory.FullName, "profile.dat");
        var p = new Preferences();
        void Finish(string title) => p.History.Insert(0, new Entry { Title = title, Reply = "Answer " + title });
        void Check(string action, params string[] expected)
        {
            p.SaveTo(path);
            var loaded = Preferences.LoadFrom(path);
            if (loaded.Remember != p.Remember || !loaded.History.Select(e => e.Title).SequenceEqual(expected))
                throw new InvalidOperationException($"Unexpected saved history after {action}: {string.Join(", ", loaded.History.Select(e => e.Title))}");
        }
        try
        {
            Finish("A");
            Check("finishing A with saving off");
            p.Remember = true;
            Check("enabling saving");
            Finish("B");
            Check("finishing B", "B");
            p.Remember = false;
            Check("disabling saving");
            Finish("C");
            Check("finishing C");
            p.Remember = true;
            Check("re-enabling saving");
            if (!p.History.Select(e => e.Title).SequenceEqual(["C", "B", "A"]))
                throw new InvalidOperationException("Toggling history changed the in-memory list");
            Finish("D");
            Check("finishing D", "D");
            p = Preferences.LoadFrom(path);
            Finish("E");
            Check("reloading and finishing E", "E", "D");
            p.History.Clear();
            Check("clearing history");
        }
        finally
        {
            File.Delete(path);
            File.Delete(path + ".new");
            directory.Delete();
        }
    }
}
