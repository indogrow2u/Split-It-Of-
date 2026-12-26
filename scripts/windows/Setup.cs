using System;
using System.ComponentModel;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Security.Cryptography;
using System.Security.Principal;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("SIO Video Assistant Setup")]
[assembly: AssemblyProduct("SIO Video Assistant")]
[assembly: AssemblyVersion("0.2.0.0")]

internal static class Setup
{
    const string PanelDir = @"Blackmagic Design\DaVinci Resolve\Support\Workflow Integration Plugins";
    const string PanelSource = "app/integrations/davinci/workflow-panel/";
    static readonly string[] PanelFiles = { "open-ai-assistant-setup.ps1", "SIO Video Assistant.py" };

    static ZipArchive Payload()
    {
        return new ZipArchive(Assembly.GetExecutingAssembly().GetManifestResourceStream("sio.zip"), ZipArchiveMode.Read);
    }

    static bool Panel(bool write)
    {
        string root = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), PanelDir);
        if (write)
        {
            if (!new WindowsPrincipal(WindowsIdentity.GetCurrent()).IsInRole(WindowsBuiltInRole.Administrator))
                throw new InvalidOperationException("Administrator permission is required to add the Resolve panel.");
            Directory.CreateDirectory(root);
            for (DirectoryInfo dir = new DirectoryInfo(root); dir != null; dir = dir.Parent)
                if ((dir.Attributes & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("The Resolve folder is redirected. Check the installation location.");
        }
        using (var zip = Payload())
        using (var sha = SHA256.Create())
        foreach (var name in PanelFiles)
        {
            var entry = zip.GetEntry(PanelSource + name);
            string path = Path.Combine(root, name);
            if (write)
            {
                // Read only fixed, embedded panel resources in the elevated process.
                string stage = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
                try {
                    entry.ExtractToFile(stage);
                    if (File.Exists(path)) File.Replace(stage, path, null);
                    else File.Move(stage, path);
                } finally { if (File.Exists(stage)) File.Delete(stage); }
            }
            if (!File.Exists(path)) return false;
            using (var actual = File.OpenRead(path))
            using (var expected = entry.Open())
                if (Convert.ToBase64String(sha.ComputeHash(actual)) != Convert.ToBase64String(sha.ComputeHash(expected)))
                    return false;
        }
        return true;
    }

    public static void Run(bool check, Action<int,string> progress)
    {
        progress(1, "Checking the setup files");
        string temp = Path.Combine(Path.GetTempPath(), "SIO-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(temp);
        try {
            using (var zip = Payload()) zip.ExtractToDirectory(temp);
            var ps = Path.Combine(Environment.SystemDirectory, @"WindowsPowerShell\v1.0\powershell.exe");
            var args = "-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File \"" +
                Path.Combine(temp, "setup.ps1") + "\" " + (check ? "-CheckOnly" : "-FromLauncher");
            var info = new ProcessStartInfo(ps, args) {
                UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = temp,
                RedirectStandardOutput = true, RedirectStandardError = true
            };
            // PowerShell 7 and IDE launchers may export incompatible module paths.
            info.EnvironmentVariables["PSModulePath"] = Path.Combine(Path.GetDirectoryName(ps), "Modules");
            string error = null;
            using (var proc = new Process { StartInfo = info })
            {
                proc.OutputDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    var line = e.Data;
                    if (line == null) return;
                    if (line.StartsWith("ERROR ")) error = line.Substring(6);
                    if (line.StartsWith("STEP ") && line.Length > 7 && line[5] >= '2' && line[5] <= '5')
                        progress(line[5] - '0', line.Substring(7));
                };
                proc.ErrorDataReceived += delegate(object sender, DataReceivedEventArgs e) {
                    if (error == null && !String.IsNullOrWhiteSpace(e.Data)) error = e.Data;
                };
                proc.Start();
                proc.BeginOutputReadLine();
                proc.BeginErrorReadLine();
                proc.WaitForExit();
                if (proc.ExitCode != 0)
                    throw new IOException(error ?? "Setup could not finish. Check disk space and internet access.");
            }
            if (check) return;
            progress(6, "Adding SIO to DaVinci Resolve");
            if (!Panel(false))
            {
                var elevate = new ProcessStartInfo(Application.ExecutablePath, "--install-panel") {
                    UseShellExecute = true, Verb = "runas", WorkingDirectory = Environment.SystemDirectory
                };
                using (var child = Process.Start(elevate)) {
                    child.WaitForExit();
                    if (child.ExitCode != 0 || !Panel(false))
                        throw new IOException("Windows could not install the panel. Close Resolve and retry.");
                }
            }
        } finally {
            // Only the private extraction directory created for this run.
            try { Directory.Delete(temp, true); } catch (IOException) {} catch (UnauthorizedAccessException) {}
        }
    }

    [STAThread]
    static int Main(string[] args)
    {
        try {
            if (args.Length == 1 && args[0] == "--install-panel") return Panel(true) ? 0 : 1;
            if (args.Length == 1 && args[0] == "--check") { Run(true, delegate {}); return 0; }
            if (args.Length != 0) return 2;
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var mutex = new Mutex(false, @"Local\SIOVideoAssistantSetup")) {
                bool acquired;
                try { acquired = mutex.WaitOne(0); } catch (AbandonedMutexException) { acquired = true; }
                if (!acquired) { MessageBox.Show("SIO setup is already open."); return 1; }
                Application.Run(new SetupWindow());
                mutex.ReleaseMutex();
            }
            return 0;
        } catch (Exception ex) {
            if (args.Length == 0) MessageBox.Show(ex.Message, "SIO Video Assistant");
            return 1;
        }
    }
}

internal sealed class SetupWindow : Form
{
    readonly Label title = new Label(), detail = new Label(), phase = new Label();
    readonly Button action = new Button();
    readonly ProgressBar bar = new ProgressBar();
    bool running, complete;

    public SetupWindow()
    {
        Text = "SIO Video Assistant Setup";
        AutoScaleDimensions = new SizeF(96F,96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(570, 382);
        FormBorderStyle = FormBorderStyle.FixedDialog;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Color.FromArgb(26, 30, 37);
        ForeColor = Color.White;
        Font = new Font("Segoe UI", 10);
        title.SetBounds(29, 26, 516, 48);
        title.Font = new Font("Segoe UI", 19, FontStyle.Bold);
        title.Text = "Install SIO Video Assistant";
        detail.SetBounds(32, 87, 503, 146);
        detail.ForeColor = Color.FromArgb(219,226,235);
        detail.Text = "Save your project and close DaVinci Resolve Studio first.\r\n\r\n" +
            "Install downloads missing components including Node.js, Ollama, FFmpeg and the Qwen vision model. Allow several GB of disk space and internet access.\r\n\r\n" +
            "Windows may ask for permission to add the panel to Resolve.";
        phase.SetBounds(32,239,505,30);
        phase.ForeColor = Color.FromArgb(96,222,200);
        phase.Text = "Windows x64    /    DaVinci Resolve Studio 21";
        bar.SetBounds(32,274,505,7);
        bar.Visible = false;
        action.SetBounds(394,306,143,43);
        action.Text = "Install";
        action.BackColor = phase.ForeColor;
        action.ForeColor = BackColor;
        action.FlatStyle = FlatStyle.Flat;
        action.FlatAppearance.BorderSize = 0;
        action.Font = new Font("Segoe UI", 10, FontStyle.Bold);
        action.Click += BeginSetup;
        AcceptButton = action;
        Controls.AddRange(new Control[] { title, detail, phase, bar, action });
        FormClosing += delegate(object sender, FormClosingEventArgs e) {
            if (running && e.CloseReason == CloseReason.UserClosing) e.Cancel = true;
        };
    }

    void BeginSetup(object sender, EventArgs e)
    {
        if (complete) { Close(); return; }
        if (running) return;
        running = true;
        action.Enabled = false;
        action.Text = "Installing";
        title.Text = "Setting up SIO";
        detail.Text = "Setup reuses compatible components already on this computer.\r\n\r\nOllama and the vision model are large downloads. This can take several minutes depending on your connection.";
        bar.Visible = true;
        bar.Style = ProgressBarStyle.Marquee;
        var job = new BackgroundWorker();
        job.DoWork += delegate {
            Setup.Run(false, delegate(int stage, string msg) {
                BeginInvoke((MethodInvoker)delegate { phase.Text = stage + " / 6     " + msg; });
            });
        };
        job.RunWorkerCompleted += delegate(object s, RunWorkerCompletedEventArgs result) {
            running = false;
            action.Enabled = true;
            complete = result.Error == null;
            bar.Style = ProgressBarStyle.Continuous;
            bar.Value = complete ? 100 : 0;
            action.Text = complete ? "Finish" : "Retry";
            title.Text = complete ? "SIO is installed" : "Setup paused";
            if (complete) {
                detail.Text = "Open DaVinci Resolve Studio and choose Workspace > Workflow Integrations > SIO Video Assistant.\r\n\r\nClick Integrate and choose your signed-in assistant. A supported assistant command-line app is required for written summaries and edit plans.";
                phase.Text = "6 / 6     Installation verified";
            } else {
                detail.Text = result.Error.Message;
            }
        };
        job.RunWorkerAsync();
    }
}
