// Zostavenie cez tools/build_release.py so vstavaným archívom a ikonou.
using System;
using System.Drawing;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Windows.Forms;

[assembly: AssemblyTitle("PlatesMania Tool")]
[assembly: AssemblyProduct("PlatesMania Tool")]
[assembly: AssemblyVersion("@VERSION@.0")]
[assembly: AssemblyFileVersion("@VERSION@.0")]

sealed class Launcher : Form {
    const string Product = "PlatesMania Tool";
    const string Digest = "@DIGEST@";
    const string Home = "http://127.0.0.1:8765/";
    static string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Programs", "PlatesManiaTool");
    static string Exe { get { return Path.Combine(root, Product + ".exe"); } }
    static string Marker { get { return Path.Combine(root, "installed.version"); } }
    static string Python { get { return Path.Combine(root, @".venv\Scripts\python.exe"); } }
    static string PythonW { get { return Path.Combine(root, @".venv\Scripts\pythonw.exe"); } }
    static bool verifying;
    bool working;
    readonly Button install = new Button();
    readonly Label message = new Label();
    readonly ProgressBar bar = new ProgressBar();
    readonly CheckBox desktop = new CheckBox();

    [STAThread]
    static int Main(string[] args) {
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        verifying = args.Length == 2 && args[0] == "--verify-install";
        try {
            if (verifying) {
                Console.SetOut(new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false)) { AutoFlush = true });
                root = Path.GetFullPath(args[1]);
                if (Directory.Exists(root) || File.Exists(root)) throw new IOException("Overenie vyžaduje nový priečinok.");
                using (var app = new Launcher()) app.Install(false);
                return 0;
            }
            using (var single = new Mutex(false, @"Local\PlatesManiaToolSetup")) {
                try { if (!single.WaitOne(0)) throw new Exception("Inštalácia alebo spustenie už prebieha."); }
                catch (AbandonedMutexException) { }
                bool installed = File.Exists(Marker) && File.Exists(PythonW) && File.Exists(Exe) &&
                    File.Exists(Path.Combine(root, @"app\main.py")) && File.ReadAllText(Marker) == Digest;
                if (installed) Launch();
                else Application.Run(new Launcher());
            }
            return 0;
        } catch (Exception ex) {
            if (verifying) Console.Error.WriteLine(ex.ToString());
            else MessageBox.Show(ex.Message, Product, MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    Launcher() {
        Text = Product + "   ·   @VERSION@";
        Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        StartPosition = FormStartPosition.CenterScreen;
        MaximizeBox = false;
        BackColor = Color.White;
        ForeColor = Color.FromArgb(25,35,56);
        Font = new Font("Segoe UI", 10F);
        AutoScaleMode = AutoScaleMode.Dpi;
        AutoScaleDimensions = new SizeF(96,96);
        ClientSize = new Size(540,335);
        var title = new Label { Text = Product, Font = new Font("Segoe UI", 20F, FontStyle.Bold),
            Location = new Point(26,20), Size = new Size(490,48) };
        var note = new Label { Text = "Nainštaluje sa pre váš účet vo Windowse. Prvé spustenie potrebuje internet a niekoľko GB voľného miesta. Modely áut sú určené na nekomerčné použitie.",
            Location = new Point(29,78), Size = new Size(485,72) };
        message.SetBounds(29,159,485,48);
        message.ForeColor = Color.FromArgb(63,80,112);
        message.Text = "Po inštalácii sa aplikácia otvorí v predvolenom prehliadači.";
        bar.SetBounds(32,214,476,10);
        desktop.Text = "Vytvoriť ikonu na ploche";
        desktop.Checked = true;
        desktop.SetBounds(30,257,220,40);
        install.Text = "Nainštalovať a spustiť";
        install.BackColor = Color.FromArgb(32,91,231);
        install.ForeColor = Color.White;
        install.FlatStyle = FlatStyle.Flat;
        install.FlatAppearance.BorderSize = 0;
        install.SetBounds(288,255,220,44);
        install.Click += StartInstall;
        Controls.AddRange(new Control[]{title,note,message,bar,desktop,install});
        FormClosing += (s,e) => { if (working && e.CloseReason == CloseReason.UserClosing) { e.Cancel = true; WindowState = FormWindowState.Minimized; } };
    }

    async void StartInstall(object sender, EventArgs e) {
        if (working) return;
        working = true;
        install.Enabled = desktop.Enabled = false;
        install.Text = "Inštalujem…";
        bool shortcut = desktop.Checked;
        try {
            await Task.Run(() => Install(shortcut));
            working = false;
            Close();
        } catch (Exception ex) {
            working = false;
            WindowState = FormWindowState.Normal;
            install.Enabled = desktop.Enabled = true;
            install.Text = "Skúsiť znova";
            MessageBox.Show(this, ex.Message, Product, MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }

    void Progress(int percent, string text) {
        if (verifying) { Console.WriteLine("STEP|" + percent + "|" + text); return; }
        BeginInvoke((Action)(() => { bar.Value = Math.Max(0, Math.Min(100, percent)); message.Text = text; }));
    }

    static ProcessStartInfo Command(string file, string args) {
        var p = new ProcessStartInfo(file, args) {
            WorkingDirectory = root, UseShellExecute = false, CreateNoWindow = true
        };
        foreach (string key in new string[]{"PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV", "PLATESMANIA_CONFIG",
            "UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "UV_PYTHON_INSTALL_DIR"}) p.EnvironmentVariables.Remove(key);
        p.EnvironmentVariables["PYTHONUTF8"] = "1";
        p.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
        p.EnvironmentVariables["PLAYWRIGHT_SKIP_BROWSER_GC"] = "1";
        return p;
    }

    void RunStep(string file, string args, string error) {
        var options = Command(file, args);
        options.RedirectStandardError = options.RedirectStandardOutput = true;
        options.StandardOutputEncoding = options.StandardErrorEncoding = Encoding.UTF8;
        string problem = "";
        using (var p = new Process()) {
            p.StartInfo = options;
            p.OutputDataReceived += (s,e) => {
                if (e.Data == null || !e.Data.StartsWith("STEP|")) return;
                var parts = e.Data.Split(new char[]{'|'},3);
                int n;
                if (parts.Length==3 && Int32.TryParse(parts[1],out n)) Progress(n, parts[2]);
            };
            p.ErrorDataReceived += (s,e) => {
                if (!String.IsNullOrWhiteSpace(e.Data)) problem = e.Data.Substring(0, Math.Min(350, e.Data.Length));
            };
            p.Start();
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            if (p.ExitCode != 0) throw new Exception(error + "\nSkontrolujte pripojenie a miesto na disku.\n" + problem);
        }
    }

    static void Unpack() {
        Directory.CreateDirectory(root);
        using (var stream = Assembly.GetExecutingAssembly().GetManifestResourceStream("App"))
        using (var sha = SHA256.Create()) {
            string hash = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
            if (hash != Digest) throw new InvalidDataException("Poškodený inštalátor. Stiahnite ho znova.");
            stream.Position = 0;
            using (var zip = new ZipArchive(stream, ZipArchiveMode.Read)) {
                foreach (var entry in zip.Entries) {
                    var dest = Path.GetFullPath(Path.Combine(root, entry.FullName));
                    if (!dest.StartsWith(root + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase))
                        throw new InvalidDataException("Neplatná cesta v archíve.");
                    Directory.CreateDirectory(Path.GetDirectoryName(dest));
                    entry.ExtractToFile(dest, true);
                }
            }
        }
        if (!String.Equals(Application.ExecutablePath, Exe, StringComparison.OrdinalIgnoreCase))
            File.Copy(Application.ExecutablePath, Exe, true);
    }

    static void Shortcut(string folder) {
        if (String.IsNullOrWhiteSpace(folder) || !Directory.Exists(folder)) return;
        var shell = Activator.CreateInstance(Type.GetTypeFromProgID("WScript.Shell"));
        var file = Path.Combine(folder, Product + ".lnk");
        var link = shell.GetType().InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[]{file});
        link.GetType().InvokeMember("TargetPath", BindingFlags.SetProperty, null, link, new object[]{Exe});
        link.GetType().InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, link, new object[]{root});
        link.GetType().InvokeMember("Save", BindingFlags.InvokeMethod, null, link, null);
        if (!File.Exists(file)) throw new IOException("Odkaz na aplikáciu sa nevytvoril.");
    }

    void Install(bool shortcut) {
        if (!verifying && File.Exists(Marker) && Available())
            throw new Exception("Pred aktualizáciou ukončite aplikáciu v časti Nastavenia.");
        Progress(6, "Pripravujem súbory aplikácie…");
        Unpack();
        Progress(16, "Vyberám grafickú kartu alebo procesor…");
        string ps = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
        RunStep(ps, @"-NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File tools\setup_runtime.ps1",
                "Nepodarilo sa pripraviť prostredie.");
        RunStep(Python, @"-X utf8 -B tools\setup_windows.py", "Nepodarilo sa pripraviť modely alebo prehliadač.");
        if (!File.Exists(PythonW)) throw new FileNotFoundException("Chýba spúšťač prostredia.");
        Progress(97, "Pripravujem spustenie…");
        Shortcut(verifying ? root : Environment.GetFolderPath(Environment.SpecialFolder.Programs));
        if (shortcut && !verifying) Shortcut(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory));
        File.WriteAllText(Marker, Digest);
        if (!verifying) Launch();
        Progress(100, "Hotovo");
    }

    static bool Available() {
        try {
            var req = (HttpWebRequest)WebRequest.Create(Home + "api/status");
            req.Timeout = 900;
            req.Proxy = null;
            req.AllowAutoRedirect = false;
            using (var r = req.GetResponse())
            using (var reader = new StreamReader(r.GetResponseStream())) {
                string text = reader.ReadToEnd();
                return text.Contains("\"upload\"") && text.Contains("\"stats\"") && text.Contains("\"busy\"");
            }
        } catch (WebException) { return false; }
    }

    static void Launch() {
        if (!Available()) {
            using (var server = Process.Start(Command(PythonW, "-X utf8 -B -m app.main --no-browser"))) {
                for (int i=0; i<160 && !Available() && !server.HasExited; i++) Thread.Sleep(250);
                if (!Available()) throw new Exception("Aplikáciu sa nepodarilo spustiť. Skontrolujte, či je voľný port 8765.");
            }
        }
        Process.Start(new ProcessStartInfo(Home) { UseShellExecute = true });
    }
}
