using System.IO;
using System.Net.Http;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Data.Sqlite;
using Microsoft.Win32;

namespace Dealer;

internal record AssetRow(long item_id,int type_id,long quantity,long location_id,string location_flag);
internal record PersonalAssets(long character_id,string name,long fetched_at,AssetRow[] assets)
{
    internal const string Scope="esi-assets.read_assets.v1";

    internal static async Task<PersonalAssets> Download(LoginIdentity who,string token,long? expected,HttpClient http,
        Action<string> report,CancellationToken cancel)
    {
        if(who.Id<=0 || (expected!=null && who.Id!=expected))throw new InvalidDataException("授权角色与所选角色不符。");
        if(!who.Scopes.Contains(Scope))throw new InvalidDataException("未返回个人资产读取权限。");
        var started=DateTimeOffset.UtcNow;
        DateTimeOffset? modified=null,expires=null;
        List<AssetRow> rows=[];
        int pages=1;
        for(int page=1;page<=pages;page++)
        {
            cancel.ThrowIfCancellationRequested();
            if(who.Expiry<=DateTime.UtcNow)throw new InvalidDataException("授权已到期，请重新登录。");
            report($"已验证 {who} · 正在下载第 {page} 页"+(page==1?"":$" / {pages}"));
            using var request=new HttpRequestMessage(HttpMethod.Get,$"https://esi.evetech.net/characters/{who.Id}/assets?page={page}");
            Sync.Identify(request);
            request.Headers.Authorization=new("Bearer",token);
            using var response=await http.SendAsync(request,cancel).ConfigureAwait(false);
            cancel.ThrowIfCancellationRequested();
            if((int)response.StatusCode==429)
            {
                var retry=response.Headers.RetryAfter;
                var delay=retry?.Delta ?? (retry?.Date-DateTimeOffset.UtcNow);
                throw new InvalidDataException(delay>TimeSpan.Zero?$"资产请求受限，请在 {Math.Ceiling(delay.Value.TotalSeconds)} 秒后重试。":"资产请求受限，请稍后重试。");
            }
            if((int)response.StatusCode!=200)throw new InvalidDataException($"第 {page} 页请求失败（HTTP {(int)response.StatusCode}），本批已放弃。");
            if(!response.Headers.TryGetValues("X-Pages",out var counts) || counts.ToArray() is not [var raw] ||
               !int.TryParse(raw,out int total) || total<1 || (page>1 && total!=pages))
                throw new InvalidDataException("资产页数缺失或变化，请重新同步。");
            pages=total;
            var headers=response.Content.Headers;
            if(page==1)
            {
                modified=headers.LastModified;
                expires=headers.Expires;
            }
            if(pages>1 && (modified!=headers.LastModified || expires<=DateTimeOffset.UtcNow ||
                (modified==null && (expires==null || expires!=headers.Expires))))
                throw new InvalidDataException("分页缓存已变化或无法确认批次，请稍后重新同步。");
            var part=JsonSerializer.Deserialize<AssetRow[]>(await response.Content.ReadAsByteArrayAsync(cancel).ConfigureAwait(false));
            if(part==null || (pages>1 && part.Length==0))throw new InvalidDataException("资产分页不完整。");
            rows.AddRange(part);
        }
        cancel.ThrowIfCancellationRequested();
        var data=Validate(new(who.Id,who.Name,(modified??started).ToUnixTimeSeconds(),rows.ToArray()));
        data.Rows([]);
        return data;
    }

    internal static PersonalAssets Parse(Stream stream)=>Validate(JsonSerializer.Deserialize<PersonalAssets>(stream));

    static PersonalAssets Validate(PersonalAssets? data)
    {
        if(data==null || data.character_id<=0 || string.IsNullOrWhiteSpace(data.name) ||
           data.fetched_at<=0 || data.fetched_at>DateTimeOffset.UtcNow.ToUnixTimeSeconds() || data.assets==null)
            throw new InvalidDataException("角色、采集时间或资产列表无效。");
        HashSet<long> seen=[];
        foreach(var row in data.assets)
            if(row==null || row.item_id<=0 || row.type_id<=0 || row.quantity<=0 || row.location_id<=0 ||
               string.IsNullOrWhiteSpace(row.location_flag) || !seen.Add(row.item_id))
                throw new InvalidDataException("资产字段无效或实例 ID 重复。");
        return data;
    }

    internal static List<PersonalAssets> Read(string file)
    {
        if(!File.Exists(file))return [];
        using var db=Data.Open(file);
        return Read(db,null);
    }

    static List<PersonalAssets> Read(SqliteConnection db,SqliteTransaction? transaction)
    {
        using var cmd=db.CreateCommand();
        cmd.Transaction=transaction;
        cmd.CommandText="SELECT pilot,payload,stamp FROM personal_assets ORDER BY stamp DESC,pilot";
        using var r=cmd.ExecuteReader();
        List<PersonalAssets> result=[];
        while(r.Read())
        {
            using var stream=r.GetStream(1);
            var data=Parse(stream);
            if(data.character_id!=r.GetInt64(0) || data.fetched_at!=r.GetInt64(2))
                throw new InvalidDataException("角色归属或快照时间不一致。");
            result.Add(data);
        }
        return result;
    }

    internal List<PersonalAssets> Save(string file,CancellationToken cancel=default,DateTime? expiry=null)
    {
        void CheckActive()
        {
            cancel.ThrowIfCancellationRequested();
            if(expiry<=DateTime.UtcNow)throw new InvalidDataException("授权已到期，请重新登录。");
        }
        CheckActive();
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString());
        db.Open();
        using var transaction=db.BeginTransaction();
        using var cmd=db.CreateCommand();
        cmd.Transaction=transaction;
        cmd.CommandText="CREATE TABLE IF NOT EXISTS personal_assets(pilot INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,payload BLOB NOT NULL)";
        cmd.ExecuteNonQuery();
        cmd.CommandText="""
            INSERT INTO personal_assets VALUES($pilot,$stamp,$payload)
            ON CONFLICT(pilot) DO UPDATE SET stamp=excluded.stamp,payload=excluded.payload
            WHERE excluded.stamp>personal_assets.stamp
            """;
        cmd.Parameters.AddWithValue("$pilot",character_id);
        cmd.Parameters.AddWithValue("$stamp",fetched_at);
        cmd.Parameters.AddWithValue("$payload",JsonSerializer.SerializeToUtf8Bytes(this));
        if(cmd.ExecuteNonQuery()!=1)throw new InvalidDataException("已有同一时间或更新的快照，已保留原记录。");
        var saved=Read(db,transaction);
        var check=saved.Single(x=>x.character_id==character_id);
        if(check.fetched_at!=fetched_at || check.name!=name || !check.assets.SequenceEqual(assets))
            throw new InvalidDataException("资产回读不一致，未保存。");
        CheckActive();
        transaction.Commit();
        return saved;
    }

    internal List<Holding> Rows(Item[] catalog)
    {
        var names=catalog.ToDictionary(x=>x.Id,x=>x.Name);
        string Label(int id)=>names.GetValueOrDefault(id,$"类型 #{id}");
        var index=assets.ToDictionary(x=>x.item_id);
        List<Holding> rows=[];
        foreach(var row in assets)
        {
            var site=row.location_id;
            Stack<string> path=new();
            path.Push(row.location_flag);
            HashSet<long> seen=[];
            while(index.TryGetValue(site,out var parent))
            {
                if(!seen.Add(site) || seen.Count>64)throw new InvalidDataException("资产容器循环或层级过深。");
                path.Push($"{Label(parent.type_id)} #{site} · {parent.location_flag}");
                site=parent.location_id;
            }
            path.Push($"地点 #{site}");
            rows.Add(new("char:"+character_id,row.item_id,row.type_id,Label(row.type_id),name,"资产",row.quantity,
                null,null,null,string.Join(" / ",path),"—",fetched_at){Site=site});
        }
        return rows;
    }

    public override string ToString()=>$"{name} · {character_id} · {assets.Length:N0} 条 · {DateTimeOffset.FromUnixTimeSeconds(fetched_at).LocalDateTime:g}";
}

public partial class Shell
{
    async void PersonalInventory(object sender,RoutedEventArgs e)
    {
        string file=Path.Combine(Sync.Root,"personal.db");
        var panel=new StackPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="独立个人资产",Width=590,Height=500,
            Content=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
            Background=Background,Foreground=Foreground,WindowStartupLocation=WindowStartupLocation.CenterOwner};
        var list=new ComboBox();
        var open=new Button{Content="查看选中角色",IsEnabled=false};
        var import=new Button{Content="导入完整资产快照 JSON"};
        var hint=new TextBlock{Text="在线同步仅申请个人资产读取权限。请填写应用 Client ID，登记下方回调。同步中换角会取消下载。",TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,15,0,6)};
        var callback=new TextBox{Text=Login.Callback,IsReadOnly=true};
        var client=new TextBox{Padding=new Thickness(6),ToolTip="32 位 Client ID，无需密钥"};
        System.Windows.Automation.AutomationProperties.SetName(client,"应用 Client ID");
        const string start="登录 EVE 并同步个人资产";
        var online=new Button{Content=start};
        var note=new TextBlock{Text="每个角色仅保留最新快照。个人库未加密，请自行备份。",TextWrapping=TextWrapping.Wrap};
        foreach(var control in new UIElement[]{list,open,import,hint,callback,client,online,note})panel.Children.Add(control);
        CancellationTokenSource? pending=null;
        win.Closed+=(_,_)=>pending?.Cancel();
        list.SelectionChanged+=(_,_)=>{
            pending?.Cancel();
            open.IsEnabled=pending==null && list.SelectedItem is PersonalAssets;
        };
        void Refresh(List<PersonalAssets> all,long? id=null)
        {
            list.ItemsSource=all.Cast<object>().Append("添加角色 · 使用本次登录身份").ToList();
            list.SelectedIndex=id==null?0:all.FindIndex(x=>x.character_id==id);
        }
        async Task Confirm(PersonalAssets data,CancellationToken cancel=default,DateTime? expiry=null)
        {
            cancel.ThrowIfCancellationRequested();
            if(!win.IsVisible)return;
            var warning=data.assets.Length==0?"空快照将清空此角色已有的所有资产记录。":"仅替换此角色较早的完整快照。";
            if(MessageBox.Show(win,$"{data}\n{warning}\n个人库未加密，是否保存？","确认角色与数量",
                MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes)
            {note.Text="已放弃本次快照。";return;}
            cancel.ThrowIfCancellationRequested();
            panel.IsEnabled=false;
            var saved=await Task.Run(()=>{
                Directory.CreateDirectory(Sync.Root);
                return data.Save(file,cancel,expiry);
            });
            if(!win.IsVisible)return;
            pending=null;
            Refresh(saved,data.character_id);
            note.Text="快照已保存，可查看当前角色。";
        }
        online.Click+=async (_,_)=>{
            if(pending!=null){pending.Cancel();return;}
            using var timeout=pending=new(TimeSpan.FromMinutes(3));
            var selected=list.SelectedItem;
            var expected=(selected as PersonalAssets)?.character_id;
            var clientId=client.Text.Trim();
            online.Content="取消同步";
            open.IsEnabled=import.IsEnabled=client.IsEnabled=false;
            note.Text="等待浏览器授权，登录与下载限时 3 分钟。";
            try
            {
                IProgress<string> progress=new Progress<string>(text=>{
                    if(pending==timeout && !timeout.IsCancellationRequested)note.Text=text;
                });
                var (data,expiry)=await Task.Run(()=>Login.FetchAssets(clientId,expected,progress.Report,timeout.Token));
                timeout.Token.ThrowIfCancellationRequested();
                if(selected!=list.SelectedItem || pending!=timeout)return;
                await Confirm(data,timeout.Token,expiry);
            }
            catch(OperationCanceledException){note.Text="同步已取消或超时，未保存。";}
            catch(InvalidDataException ex){note.Text=ex.Message;}
            catch(ArgumentException){note.Text="请检查 Client ID，应为 32 位十六进制。";}
            catch(System.Net.HttpListenerException){note.Text="本机回调失败，请检查 8420 端口及监听权限。";}
            catch(HttpRequestException){note.Text="服务请求失败，请检查网络与应用登记。";}
            catch(Exception){note.Text="未完成授权、下载或保存，请检查身份、响应及本地存储。";}
            finally
            {
                pending=null;
                online.Content=start;
                panel.IsEnabled=import.IsEnabled=client.IsEnabled=true;
                open.IsEnabled=list.SelectedItem is PersonalAssets;
            }
        };
        void Display(PersonalAssets data,List<Holding> rows)
        {
            var view=HoldingsWindow(rows,personal:new Character(data.character_id,data.name,"",rows.Count,0,null));
            view.Owner=win;
            view.ShowDialog();
        }
        open.Click+=async (_,_)=>{
            if(list.SelectedItem is not PersonalAssets data)return;
            panel.IsEnabled=false;
            try
            {
                var rows=await Task.Run(()=>data.Rows(items));
                if(win.IsVisible)Display(data,rows);
            }
            catch(Exception){note.Text="无法读取该角色的资产快照。";}
            finally{panel.IsEnabled=true;}
        };
        import.Click+=async (_,_)=>{
            var dialog=new OpenFileDialog{Filter="资产快照|*.json"};
            if(dialog.ShowDialog(win)!=true)return;
            panel.IsEnabled=false;
            try
            {
                var data=await Task.Run(()=>{
                    using var input=File.OpenRead(dialog.FileName);
                    var snapshot=PersonalAssets.Parse(input);
                    snapshot.Rows(items);
                    return snapshot;
                });
                await Confirm(data);
            }
            catch(InvalidDataException ex){note.Text=ex.Message;}
            catch(Exception){note.Text="导入或回读失败，请检查文件格式和本地存储。";}
            finally{panel.IsEnabled=true;}
        };
        try
        {
            Refresh(await Task.Run(()=>PersonalAssets.Read(file)));
            if(IsVisible)win.ShowDialog();
        }
        catch(Exception){MessageBox.Show(this,"独立资产库读取失败，未修改原库。");}
    }
}
