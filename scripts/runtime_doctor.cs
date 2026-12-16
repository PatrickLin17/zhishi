using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Net;
using System.Net.Sockets;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Threading;

[DataContract] public class RuntimeFile {
    [DataMember] public string path;
    [DataMember] public string sha256;
}
[DataContract] public class RuntimeManifest {
    [DataMember] public int format;
    [DataMember] public List<RuntimeFile> files;
}
[DataContract] public class Check {
    [DataMember] public string name;
    [DataMember] public bool ok;
    [DataMember] public string detail;
}
[DataContract] public class Report {
    [DataMember] public string checked_at = DateTime.Now.ToString("o");
    [DataMember] public string app_root;
    [DataMember] public string state_root;
    [DataMember] public bool ok;
    [DataMember] public List<Check> checks = new List<Check>();
}
[DataContract] public class Health {
    [DataMember] public bool ok;
}

public class RuntimeDoctor {
    static Report report = new Report();
    static bool failed;

    static void Record(string name, bool ok, string detail) {
        report.checks.Add(new Check { name = name, ok = ok, detail = detail });
        if (!ok) failed = true;
        Console.WriteLine((ok ? "[OK] " : "[FAIL] ") + name + "：" + detail);
    }

    static T ReadJson<T>(Stream stream) {
        return (T)new DataContractJsonSerializer(typeof(T)).ReadObject(stream);
    }

    static string Hash(string file) {
        using (var algorithm = SHA256.Create())
        using (var stream = File.OpenRead(file)) {
            return BitConverter.ToString(algorithm.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
        }
    }

    static bool Writable(string directory) {
        try {
            Directory.CreateDirectory(directory);
            string probe = Path.Combine(directory, Guid.NewGuid().ToString("N") + ".write-check");
            using (File.Create(probe)) { }
            File.Delete(probe);
            Record("目录可写", true, directory);
            return true;
        } catch (Exception error) {
            Record("目录可写", false, directory + "；" + error.Message + "。请检查权限、磁盘空间和目录配置。");
            return false;
        }
    }

    static void VerifyFiles(string appRoot) {
        string file = Path.Combine(appRoot, "runtime-manifest.json");
        if (!File.Exists(file)) throw new Exception("缺少运行文件清单。请完整解压 Releases 成品包，不要运行 Source code ZIP。");
        RuntimeManifest manifest;
        using (var stream = File.OpenRead(file)) { manifest = ReadJson<RuntimeManifest>(stream); }
        if (manifest.format != 3 || manifest.files == null || manifest.files.Count == 0) throw new Exception("运行文件清单格式无效，请重新下载成品包。");
        var bad = new List<string>();
        int longest = 0;
        foreach (var item in manifest.files) {
            string target = Path.GetFullPath(Path.Combine(appRoot, item.path));
            if (!target.StartsWith(appRoot.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new Exception("清单包含越界路径，请重新下载官方成品包。");
            longest = Math.Max(longest, target.Length);
            try {
                if (!File.Exists(target) || !String.Equals(Hash(target), item.sha256, StringComparison.OrdinalIgnoreCase)) bad.Add(item.path);
            } catch (Exception error) { bad.Add(item.path + " (" + error.Message + ")"); }
        }
        Record("运行文件完整性", bad.Count == 0, bad.Count == 0 ? "全部文件校验通过；无需安装本机 Python、Node.js 或 npm。" : "缺失或变化：" + String.Join("、", bad.GetRange(0, Math.Min(10, bad.Count))) + "。请重新完整解压，并检查安全软件隔离记录。");
        if (longest >= 260) Console.WriteLine("提示：路径嵌套较深。部分 Windows 解压工具有长路径限制，如文件缺失，请解压到较短目录。");
    }

    static void VerifyBackend(string appRoot, string stateRoot) {
        string test = Path.Combine(stateRoot, "tmp", "diagnostics-" + Guid.NewGuid().ToString("N"));
        Directory.CreateDirectory(test);
        int port;
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        try { port = ((IPEndPoint)listener.LocalEndpoint).Port; } finally { listener.Stop(); }
        string token = Guid.NewGuid().ToString("N");
        var info = new ProcessStartInfo {
            FileName = Path.Combine(appRoot, "resources", "app", "backend", "local-scheduler-api.exe"),
            WorkingDirectory = test,
            Arguments = "--host 127.0.0.1 --port " + port + " --token " + token + " --db \"" + Path.Combine(test, "check.db") + "\"",
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardError = true, RedirectStandardOutput = true
        };
        info.EnvironmentVariables.Remove("PYTHONHOME");
        info.EnvironmentVariables.Remove("PYTHONPATH");
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["LOCAL_SCHEDULER_HOME"] = test;
        info.EnvironmentVariables["LOCAL_SCHEDULER_DB"] = Path.Combine(test, "check.db");
        using (var process = new Process { StartInfo = info }) {
            bool started = false;
            try {
                process.Start();
                started = true;
                var stderr = process.StandardError.ReadToEndAsync();
                var stdout = process.StandardOutput.ReadToEndAsync();
                bool ready = false;
                var deadline = DateTime.UtcNow.AddSeconds(60);
                while (DateTime.UtcNow < deadline && !process.HasExited) {
                    try {
                        var request = (HttpWebRequest)WebRequest.Create("http://127.0.0.1:" + port + "/health");
                        request.Proxy = null;
                        request.Timeout = 1500;
                        request.ReadWriteTimeout = 1500;
                        request.Headers["x-scheduler-token"] = token;
                        using (var response = request.GetResponse())
                        using (var stream = response.GetResponseStream()) { ready = ReadJson<Health>(stream).ok; }
                        if (ready) break;
                    } catch (WebException) { Thread.Sleep(250); }
                }
                string detail = ready ? "独立后台启动及本机通信通过；仅使用新建临时库。" : process.HasExited ? "后台提前退出，退出码 " + process.ExitCode + "；" + stderr.Result : "60 秒内后台未就绪。请检查公司程序执行策略、本机通信限制及安全软件记录。";
                Record("独立后台启动", ready, detail);
            } finally {
                if (started && !process.HasExited) { process.Kill(); process.WaitForExit(); }
            }
        }
    }

    public static int Main(string[] args) {
        Console.OutputEncoding = new UTF8Encoding(false);
        bool pause = Array.IndexOf(args, "--no-pause") < 0;
        string appRoot = AppDomain.CurrentDomain.BaseDirectory.TrimEnd(Path.DirectorySeparatorChar);
        string home = Environment.GetEnvironmentVariable("LOCAL_SCHEDULER_HOME");
        if (String.IsNullOrEmpty(home)) home = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LocalScheduler");
        home = Path.GetFullPath(home);
        string reportDirectory = Path.Combine(home, "logs");
        try { Directory.CreateDirectory(reportDirectory); } catch {
            reportDirectory = Path.Combine(Path.GetTempPath(), "LocalScheduler-diagnostics");
            Directory.CreateDirectory(reportDirectory);
        }
        string reportPath = Path.Combine(reportDirectory, "environment-check-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".json");
        report.app_root = appRoot;
        report.state_root = home;
        Console.WriteLine("本地客服排班 - 运行环境检查（无需 Python / Node.js / PowerShell 脚本）");
        try {
            Record("Windows", Environment.OSVersion.Platform == PlatformID.Win32NT && Environment.OSVersion.Version.Major >= 10 && Environment.Is64BitOperatingSystem, "运行包面向 Windows 10/11 x64；系统：" + Environment.OSVersion.VersionString);
            VerifyFiles(appRoot);
            Writable(home);
            Writable(Path.Combine(home, "data"));
            Writable(Path.Combine(home, "tmp"));
            Writable(reportDirectory);
            string customDb = Environment.GetEnvironmentVariable("LOCAL_SCHEDULER_DB");
            if (!String.IsNullOrEmpty(customDb)) Writable(Path.GetDirectoryName(Path.GetFullPath(customDb)));
            if (!String.IsNullOrEmpty(Environment.GetEnvironmentVariable("ELECTRON_RUN_AS_NODE"))) Record("桌面运行模式", false, "检测到 ELECTRON_RUN_AS_NODE 环境设置，会使桌面组件进入命令行模式。请在启动终端取消该设置后重试。");
            if (!failed) VerifyBackend(appRoot, home);
        } catch (Exception error) { Record("检查中断", false, error.Message); }
        report.ok = !failed;
        using (var stream = File.Create(reportPath)) { new DataContractJsonSerializer(typeof(Report)).WriteObject(stream, report); }
        Console.WriteLine("诊断报告：" + reportPath);
        Console.WriteLine("需要协助时请提供此报告和 electron-main.log。报告含本机路径，分享前请检查。");
        if (pause && !Console.IsInputRedirected) { Console.WriteLine("按任意键关闭"); Console.ReadKey(true); }
        return failed ? 1 : 0;
    }
}
