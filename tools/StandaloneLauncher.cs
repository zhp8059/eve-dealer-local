using System;
using System.IO;
using System.IO.Compression;
using System.Diagnostics;
using System.Reflection;
using System.Windows.Forms;
class EVE {
 [STAThread] static int Main(string[] args) {
  bool test=Array.IndexOf(args,"--self-test")>=0;
  try {
   var a=Assembly.GetExecutingAssembly();
   string root=Path.GetDirectoryName(a.Location);
   string cache=Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),"EVE-Dealer",a.ManifestModule.ModuleVersionId.ToString());
   if(!Directory.Exists(cache)){
    string temp=cache+"-"+Guid.NewGuid();
    Directory.CreateDirectory(temp);
    using(var stream=a.GetManifestResourceStream("bundle"))
    using(var zip=new ZipArchive(stream,ZipArchiveMode.Read))zip.ExtractToDirectory(temp);
    try {Directory.Move(temp,cache);} catch(IOException){if(!Directory.Exists(cache))throw;}
   }
   var info=new ProcessStartInfo(Path.Combine(cache,"runtime","pythonw.exe"),"-I boot.py"+(test?" --self-test":""));
   info.WorkingDirectory=cache;
   info.UseShellExecute=false;
   info.EnvironmentVariables["DEALER_ROOT"]=root;
   info.EnvironmentVariables["TCL_LIBRARY"]="runtime/tcl/tcl8.6";
   info.EnvironmentVariables["TK_LIBRARY"]="runtime/tcl/tk8.6";
   using(var p=Process.Start(info)){p.WaitForExit();return p.ExitCode;}
  }catch(Exception ex){if(!test)MessageBox.Show(ex.Message,"EVE");return 1;}
 }
}
