using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;

class DshAgentLauncher
{
    static string QuoteArg(string s)
    {
        if (s == null) s = "";
        if (s.Length == 0) return "\"\"";
        StringBuilder sb = new StringBuilder();
        sb.Append('"');
        int backslashes = 0;
        foreach (char c in s)
        {
            if (c == '\\')
            {
                backslashes++;
                continue;
            }
            if (c == '"')
            {
                sb.Append('\\', backslashes * 2 + 1);
                sb.Append('"');
                backslashes = 0;
                continue;
            }
            if (backslashes > 0)
            {
                sb.Append('\\', backslashes);
                backslashes = 0;
            }
            sb.Append(c);
        }
        if (backslashes > 0) sb.Append('\\', backslashes * 2);
        sb.Append('"');
        return sb.ToString();
    }

    static string ResolvePython(string here)
    {
        string envPython = Environment.GetEnvironmentVariable("HB_PYTHON");
        if (!string.IsNullOrEmpty(envPython) && File.Exists(envPython)) return envPython;

        string configPath = Path.Combine(here, "python_path.txt");
        if (File.Exists(configPath))
        {
            try
            {
                string configured = File.ReadAllText(configPath).Trim();
                if (configured.Length > 0 && File.Exists(configured)) return configured;
            }
            catch { }
        }

        string local = Environment.GetEnvironmentVariable("LOCALAPPDATA") ?? "";
        var candidates = new List<string>();
        if (local.Length > 0)
        {
            candidates.Add(Path.Combine(local, @"Programs\Python\Python312\python.exe"));
            candidates.Add(Path.Combine(local, @"Programs\Python\Python313\python.exe"));
            candidates.Add(Path.Combine(local, @"Programs\Python\Python311\python.exe"));
            candidates.Add(Path.Combine(local, @"Programs\Python\Python310\python.exe"));
        }
        candidates.Add(@"C:\Python312\python.exe");
        candidates.Add(@"C:\Python311\python.exe");
        candidates.Add(@"C:\Users\lcl\AppData\Local\Programs\Python\Python312\python.exe");
        foreach (string path in candidates)
        {
            if (File.Exists(path)) return path;
        }
        // Last resort: rely on PATH resolution.
        return "python.exe";
    }

    static int Main(string[] args)
    {
        string here = AppDomain.CurrentDomain.BaseDirectory;
        string python = ResolvePython(here);
        string script = Path.Combine(here, "agent.py");
        StringBuilder cmd = new StringBuilder();
        cmd.Append(QuoteArg(script));
        foreach (string a in args)
        {
            cmd.Append(' ');
            cmd.Append(QuoteArg(a));
        }
        ProcessStartInfo psi = new ProcessStartInfo();
        psi.FileName = python;
        psi.Arguments = cmd.ToString();
        psi.UseShellExecute = false;
        psi.WorkingDirectory = Environment.CurrentDirectory;
        Process p = Process.Start(psi);
        p.WaitForExit();
        return p.ExitCode;
    }
}