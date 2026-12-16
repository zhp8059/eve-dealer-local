using System.Diagnostics;
using System.Globalization;
using System.Windows;
using System.Windows.Threading;

namespace Dealer;

internal static class Checks
{
    public static int Run(string[] args)
    {
        static void Require(bool ok, string test)
        {
            if (!ok) throw new InvalidOperationException(test);
        }
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        var app = Application.Current;
        app.Dispatcher.InvokeAsync(async () => {
            try
            {
                using var rsa=System.Security.Cryptography.RSA.Create(2048);
                var key=new Microsoft.IdentityModel.Tokens.RsaSecurityKey(rsa){KeyId="local-test"};
                var jwt=new Microsoft.IdentityModel.JsonWebTokens.JsonWebTokenHandler().CreateToken(
                    new Microsoft.IdentityModel.Tokens.SecurityTokenDescriptor{
                        Issuer="https://login.eveonline.com/",Audiences={"test","EVE Online"},
                        Claims=new Dictionary<string,object>{{"sub","CHARACTER:EVE:42"},{"name","Test"},{"scp",new[]{"scope-a","scope-b"}}},
                        SigningCredentials=new(key,Microsoft.IdentityModel.Tokens.SecurityAlgorithms.RsaSha256)
                    });
                var identity=await Login.Verify(jwt,"test",[key]);
                Require(identity.Id==42 && identity.Scopes.Length==2,"identity");
                bool rejected=false;
                try{await Login.Verify(jwt,"other",[key]);}catch(InvalidOperationException){rejected=true;}
                Require(rejected,"audience");
                var item = new Item(34,"三钛合金","Tritanium","矿物",1);
                var p = new Limits(100,5,0,0,0);
                var deal = Trade.Match(item,[new(10,2),new(12,6)],[new(18,8,6),new(15,8)],p,0);
                Require(deal is { Qty:5, Cost:56, Net:19 }, "minimum rollback");
                Require(Trade.Match(item,[new(10,5,4)],[new(15,3)],p,0)==null,"ask minimum");
                Require(Trade.Match(item,[new(10,4)],[new(20,4)],new(24,10,10,10,1),0)?.Net==8.4m,"fees");
                Require(item.Matches("TRIT") && item.Matches("34") && item.Matches("三钛"),"search");
                if(args.Length>2)
                {
                    var svc=new Sync(_=>{},CancellationToken.None);
                    var types=svc.Parse(args[2]);
                    Require(types.Any(i=>i.Id==34 && i.Name.Contains("三钛")),"SDE");
                    Console.WriteLine($"types={types.Length}");
                    string file=System.IO.Path.GetTempFileName();
                    try
                    {
                        using(var db=new Microsoft.Data.Sqlite.SqliteConnection(new Microsoft.Data.Sqlite.SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString()))
                        {
                            db.Open();
                            using var cmd=db.CreateCommand();
                            cmd.CommandText="""
                                CREATE TABLE characters(character_id,name,corporation_name,scopes);
                                INSERT INTO characters VALUES(1,'A','X','["esi-assets.read_assets.v1"]'),(2,'B','X','bad');
                                CREATE TABLE assets(scope);
                                INSERT INTO assets VALUES('char:1'),('corp:1'),('char:11');
                                CREATE TABLE blueprints(scope);
                                INSERT INTO blueprints VALUES('char:2'),('char:2');
                                """;
                            cmd.ExecuteNonQuery();
                        }
                        var chars=Character.Read(file);
                        Require(chars.Count==2 && chars[0].Assets==1 && chars[0].Blueprints==0 &&
                            chars[1].Assets==0 && chars[1].Blueprints==2,"character isolation");
                        Require(chars[0].Describe().Contains("已记录    个人资产") &&
                            chars[0].Describe().Contains("缺少    个人蓝图") && chars[1].Describe().Contains("未知"),"scope labels");
                        long now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                        svc.Save(file,1,now,1,new(){[1]=new(34,false,1,5,1)});
                        svc.Save(file,2,now,1,new(){[2]=new(34,true,5,5,1)});
                        try{new Sync(_=>{},new CancellationToken(true)).Save(file,2,now,1,new(){[2]=new(34,true,9,5,1)});}
                        catch(OperationCanceledException){}
                        Require(Data.Scan(file,[item],1,2,p,false,default).Deals.Single().Net==20,"snapshot rollback");
                    }
                    finally{System.IO.File.Delete(file);}
                }
                var w = new Shell { Width=850, Height=540, ShowInTaskbar=false, Opacity=0 };
                w.Show();
                await w.LoadData(null);
                Require(w.Table.Items.Count>50000 && Icons.Get(1002)!=null,"catalog/icons");
                Require(w.Overview.IsVisible && w.Total.Text!="","overview");
                w.Density.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                Require(w.Table.RowHeight==30,"density");
                w.Table.Items.SortDescriptions.Add(new("Id",System.ComponentModel.ListSortDirection.Descending));
                w.Query.Text="Tritanium";
                await Task.Delay(180);
                Require(w.Table.Items.Count>0 && w.Table.Items.Count<500,"filter");
                Require(w.Table.Items.Cast<Item>().Select(i=>i.Id).SequenceEqual(w.Table.Items.Cast<Item>().Select(i=>i.Id).OrderDescending()),"numeric sort");
                w.Query.Clear();
                if (args.Length>1)
                {
                    await w.LoadData(args[1]);
                    w.Market.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    await w.Compute();
                    if (w.Status.Text.Contains("已过期")) Require(w.Table.Items.Count==0,"old quotes");
                    w.History.IsChecked=true;
                    var watch = Stopwatch.StartNew();
                    await w.Compute();
                    Console.WriteLine($"scan-ms={watch.ElapsedMilliseconds} {w.Status.Text} rows={w.Table.Items.Count}");
                    Require(w.Table.Items.Count>0,"no results");
                    foreach (Deal d in w.Table.Items)
                        Console.WriteLine(FormattableString.Invariant($"{d.Item.Id},{d.Qty},{d.Cost},{d.Net}"));
                    w.Cash.Text="0";
                    Require(w.Table.Items.Count==0,"stale results");
                    w.Library.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(w.Table.Items.Count>50000,"return to items");
                }
                Console.WriteLine("PASS");
                app.Shutdown(0);
            }
            catch (Exception ex) { Console.WriteLine(ex); app.Shutdown(1); }
        });
        return app.Run();
    }
}


