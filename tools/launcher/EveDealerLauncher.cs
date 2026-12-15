// EVE终极商人助手 · 便携版启动器
//
// 这个 EXE 只是便携包的外壳：它找到同目录的 runtime\pythonw.exe，
// 以 EXE 所在目录为工作目录启动 `-m desktop.main`。
// 真正的程序、Python 运行时和数据都保留在文件夹里，方便升级和备份。

using System;
using System.Diagnostics;
using System.IO;
using System.Text;
using System.Windows.Forms;

namespace EveDealerLauncher
{
    internal static class Program
    {
        [STAThread]
        private static int Main(string[] args)
        {
            string baseDir = AppDomain.CurrentDomain.BaseDirectory;
            bool selfTest = false;
            foreach (string arg in args)
            {
                if (string.Equals(arg, "--self-test", StringComparison.OrdinalIgnoreCase))
                    selfTest = true;
            }

            string python = Path.Combine(baseDir, "runtime", selfTest ? "python.exe" : "pythonw.exe");
            string entry = Path.Combine(baseDir, "desktop", "main.py");
            if (!File.Exists(python))
            {
                MessageBox.Show(
                    "没有找到便携运行时：\n" + python +
                    "\n\n请确认 runtime 文件夹与启动器在同一个目录，且没有被安全软件隔离。",
                    "EVE终极商人助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }
            if (!File.Exists(entry))
            {
                MessageBox.Show(
                    "没有找到程序入口：\n" + entry +
                    "\n\n请重新解压完整便携包，不要单独移动这个 EXE。",
                    "EVE终极商人助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 1;
            }

            try
            {
                ProcessStartInfo info = new ProcessStartInfo();
                info.FileName = python;
                info.WorkingDirectory = baseDir;
                info.UseShellExecute = false;
                info.CreateNoWindow = !selfTest;
                info.Arguments = "-m desktop.main " + JoinArguments(args);
                info.EnvironmentVariables["PYTHONUTF8"] = "1";
                info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
                info.EnvironmentVariables["PYTHONNOUSERSITE"] = "1";
                Process process = Process.Start(info);
                if (selfTest && process != null)
                {
                    process.WaitForExit();
                    return process.ExitCode;
                }
                return 0;
            }
            catch (Exception ex)
            {
                MessageBox.Show(
                    "启动失败：\n" + ex.Message +
                    "\n\n可以尝试直接运行：runtime\\pythonw.exe -m desktop.main",
                    "EVE终极商人助手", MessageBoxButtons.OK, MessageBoxIcon.Error);
                return 2;
            }
        }

        private static string JoinArguments(string[] args)
        {
            if (args == null || args.Length == 0)
                return "";
            string[] quoted = new string[args.Length];
            for (int i = 0; i < args.Length; i++)
                quoted[i] = Quote(args[i]);
            return string.Join(" ", quoted);
        }

        private static string Quote(string value)
        {
            if (string.IsNullOrEmpty(value))
                return "\"\"";
            if (value.IndexOfAny(new char[] { ' ', '\t', '"' }) < 0)
                return value;
            StringBuilder sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            foreach (char c in value)
            {
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    sb.Append('\\', backslashes);
                    sb.Append(c);
                    backslashes = 0;
                }
            }
            sb.Append('\\', backslashes * 2);
            sb.Append('"');
            return sb.ToString();
        }
    }
}
