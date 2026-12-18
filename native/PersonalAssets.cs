global using PersonalAssets=Dealer.PersonalSnapshot<Dealer.AssetRow>;
global using PersonalBlueprints=Dealer.PersonalSnapshot<Dealer.BlueprintRow>;
using System.IO;
using System.Text.Json.Serialization;
using System.Net.Http;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using Microsoft.Data.Sqlite;
using Microsoft.Win32;

namespace Dealer;

internal abstract record PersonalRow;
internal record AssetRow(long item_id,int type_id,long quantity,long location_id,string location_flag):PersonalRow;
internal sealed record BlueprintRow(long item_id,int type_id,long quantity,long location_id,string location_flag,
    [property:JsonRequired] int material_efficiency,[property:JsonRequired] int time_efficiency,[property:JsonRequired] int runs)
    :AssetRow(item_id,type_id,quantity,location_id,location_flag);

internal record PersonalSnapshot<T>(long character_id,string name,long fetched_at,T[] assets) where T:PersonalRow
{
    internal static bool Blueprints=>typeof(T)==typeof(BlueprintRow);
    internal static bool Jobs=>typeof(T)==typeof(JobRow);
    internal static string Scope=>Jobs?"esi-industry.read_character_jobs.v1":Blueprints?"esi-characters.read_blueprints.v1":"esi-assets.read_assets.v1";
    internal static string Label=>Jobs?"工业任务":Blueprints?"蓝图":"资产";
    static string Resource=>Jobs?"industry/jobs":Blueprints?"blueprints":"assets";
    static string Table=>Jobs?"personal_jobs":"personal_"+Resource;

    internal static async Task<PersonalSnapshot<T>> Download(LoginIdentity who,string token,long? expected,HttpClient http,
        Action<string> report,CancellationToken cancel)
    {
        if(who.Id<=0 || (expected!=null && who.Id!=expected))throw new InvalidDataException("授权角色与所选角色不符。");
        if(!who.Scopes.Contains(Scope))throw new InvalidDataException($"未授予个人{Label}读取权限，请核对申请项后重新登录。");
        var started=DateTimeOffset.UtcNow;
        DateTimeOffset? modified=null,expires=null;
        List<T> rows=[];
        int pages=1;
        for(int page=1;page<=pages;page++)
        {
            Login.CheckActive(who.Expiry,cancel);
            report(Jobs?$"已验证 {who} · 正在下载个人工业任务":$"已验证 {who} · 正在下载第 {page} 页"+(page==1?"":$" / {pages}"));
            string query=Jobs?"include_completed=true":$"page={page}";
            using var request=new HttpRequestMessage(HttpMethod.Get,$"https://esi.evetech.net/characters/{who.Id}/{Resource}?{query}");
            Sync.Identify(request);
            request.Headers.Authorization=new("Bearer",token);
            using var response=await http.SendAsync(request,cancel).ConfigureAwait(false);
            Login.CheckActive(who.Expiry,cancel);
            if((int)response.StatusCode==401)
                throw new InvalidDataException("登录凭证已失效（HTTP 401），请重新登录。原快照已保留。");
            if((int)response.StatusCode==403)
                throw new InvalidDataException($"无权读取个人{Label}（HTTP 403），请核对角色和 EVE 端授权。原快照已保留。");
            if((int)response.StatusCode==429)
            {
                var retry=response.Headers.RetryAfter;
                var delay=retry?.Delta ?? (retry?.Date-DateTimeOffset.UtcNow);
                throw new InvalidDataException(delay>TimeSpan.Zero?$"{Label}请求受限，请在 {Math.Ceiling(delay.Value.TotalSeconds)} 秒后重试。":$"{Label}请求受限，请稍后重试。");
            }
            if((int)response.StatusCode!=200)throw new InvalidDataException($"第 {page} 页请求失败（HTTP {(int)response.StatusCode}），本批已放弃。");
            if(Jobs)
            {
                if(response.Headers.TryGetValues("X-Pages",out var extra) && extra.ToArray() is not ["1"])
                    throw new InvalidDataException("任务响应意外分页，已放弃本批。");
            }
            else
            {
                if(!response.Headers.TryGetValues("X-Pages",out var counts) || counts.ToArray() is not [var raw] ||
                   !int.TryParse(raw,out int total) || total<1 || (page>1 && total!=pages))
                    throw new InvalidDataException($"{Label}页数缺失或变化，请重新同步。");
                pages=total;
            }
            var headers=response.Content.Headers;
            if(page==1)
            {
                modified=headers.LastModified;
                expires=headers.Expires;
            }
            if(pages>1 && (modified!=headers.LastModified || expires<=DateTimeOffset.UtcNow ||
                (modified==null && (expires==null || expires!=headers.Expires))))
                throw new InvalidDataException("分页缓存已变化或无法确认批次，请稍后重新同步。");
            var part=JsonSerializer.Deserialize<T[]>(await response.Content.ReadAsByteArrayAsync(cancel).ConfigureAwait(false));
            if(part==null || (pages>1 && part.Length==0))throw new InvalidDataException($"{Label}分页不完整。");
            rows.AddRange(part);
        }
        cancel.ThrowIfCancellationRequested();
        var data=Validate(new(who.Id,who.Name,(modified??started).ToUnixTimeSeconds(),rows.ToArray()));
        if(typeof(T)==typeof(AssetRow))data.Rows([]);
        Login.CheckActive(who.Expiry,cancel);
        return data;
    }

    internal static PersonalSnapshot<T> Parse(Stream stream)=>Validate(JsonSerializer.Deserialize<PersonalSnapshot<T>>(stream));

    static PersonalSnapshot<T> Validate(PersonalSnapshot<T>? data)
    {
        if(data==null || data.character_id<=0 || string.IsNullOrWhiteSpace(data.name) ||
           data.fetched_at<=0 || data.fetched_at>DateTimeOffset.UtcNow.ToUnixTimeSeconds() || data.assets==null)
            throw new InvalidDataException($"角色、采集时间或{Label}列表无效。");
        HashSet<long> seen=[];
        foreach(var entry in data.assets)
        {
            if(entry is JobRow job)
            {
                job.Validate(data.character_id);
                if(!seen.Add(job.job_id))throw new InvalidDataException("任务 ID 重复。");
                continue;
            }
            if(entry is not AssetRow row || row.item_id<=0 || row.type_id<=0 || row.location_id<=0 ||
               string.IsNullOrWhiteSpace(row.location_flag) || !seen.Add(row.item_id))
                throw new InvalidDataException($"{Label}字段无效或实例 ID 重复。");
            if(row is BlueprintRow bp)
            {
                if(bp.quantity is 0 or < -2 || bp.material_efficiency<0 || bp.time_efficiency<0 ||
                   bp.runs < -1 || (bp.quantity != -2 && bp.runs != -1))
                    throw new InvalidDataException("蓝图数量、效率或剩余流程无效。");
            }
            else if(row.quantity<=0)throw new InvalidDataException("资产数量无效。");
        }
        return data;
    }

    internal static List<PersonalSnapshot<T>> Read(string file,long? pilot=null)
    {
        if(!File.Exists(file))return [];
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="SELECT 1 FROM sqlite_master WHERE type='table' AND name=$table";
        cmd.Parameters.AddWithValue("$table",Table);
        return cmd.ExecuteScalar()==null?[]:Read(db,null,pilot);
    }

    static List<PersonalSnapshot<T>> Read(SqliteConnection db,SqliteTransaction? transaction,long? pilot=null)
    {
        using var cmd=db.CreateCommand();
        cmd.Transaction=transaction;
        cmd.CommandText=$"SELECT pilot,payload,stamp FROM {Table}"+(pilot==null?" ORDER BY stamp DESC,pilot":" WHERE pilot=$pilot");
        if(pilot.HasValue)cmd.Parameters.AddWithValue("$pilot",pilot.Value);
        using var r=cmd.ExecuteReader();
        List<PersonalSnapshot<T>> result=[];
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

    internal List<PersonalSnapshot<T>> Save(string file,CancellationToken cancel=default,DateTime? expiry=null)
    {
        Login.CheckActive(expiry,cancel);
        using var db=new SqliteConnection(new SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString());
        db.Open();
        using var transaction=db.BeginTransaction();
        using var cmd=db.CreateCommand();
        cmd.Transaction=transaction;
        cmd.CommandText=$"CREATE TABLE IF NOT EXISTS {Table}(pilot INTEGER PRIMARY KEY,stamp INTEGER NOT NULL,payload BLOB NOT NULL)";
        cmd.ExecuteNonQuery();
        cmd.CommandText=$"""
            INSERT INTO {Table} VALUES($pilot,$stamp,$payload)
            ON CONFLICT(pilot) DO UPDATE SET stamp=excluded.stamp,payload=excluded.payload
            WHERE excluded.stamp>{Table}.stamp
            """;
        cmd.Parameters.AddWithValue("$pilot",character_id);
        cmd.Parameters.AddWithValue("$stamp",fetched_at);
        cmd.Parameters.AddWithValue("$payload",JsonSerializer.SerializeToUtf8Bytes(this));
        if(cmd.ExecuteNonQuery()!=1)throw new InvalidDataException("已有同一时间或更新的快照，已保留原记录。");
        var saved=Read(db,transaction);
        var check=saved.Single(x=>x.character_id==character_id);
        if(check.fetched_at!=fetched_at || check.name!=name || !check.assets.SequenceEqual(assets))
            throw new InvalidDataException($"{Label}回读不一致，未保存。");
        Login.CheckActive(expiry,cancel);
        transaction.Commit();
        return saved;
    }

    internal List<Holding> Rows(Item[] catalog,PersonalAssets? inventory=null,PersonalJobs? jobs=null)
    {
        var names=catalog.ToDictionary(x=>x.Id,x=>x.Name);
        string Label(int id)=>names.GetValueOrDefault(id,$"类型 #{id}");
        if(inventory!=null && inventory.character_id!=character_id)throw new InvalidDataException("容器归属不一致。");
        if(assets is not AssetRow[] records)throw new InvalidOperationException("任务无法作为库存查看。");
        if(jobs!=null && jobs.character_id!=character_id)throw new InvalidDataException("任务归属不一致。");
        bool expired=jobs!=null && JobRow.Stale(jobs.fetched_at,DateTimeOffset.UtcNow.ToUnixTimeSeconds());
        var occupied=jobs==null || expired?null:JobRow.Occupied(jobs);
        string State(BlueprintRow bp)=>occupied?.GetValueOrDefault((bp.item_id,bp.type_id),"快照未见占用")
            ??(expired?"任务已过期 · 未知":"任务未同步");
        AssetRow[] containers=Blueprints?inventory?.assets??[]:records;
        var index=containers.ToDictionary(x=>x.item_id);
        List<Holding> rows=[];
        foreach(var row in records)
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
            var bp=row as BlueprintRow;
            string kind=bp==null?"资产":bp.quantity==-2?"拷贝 BPC":"原图 BPO";
            rows.Add(new("char:"+character_id,row.item_id,row.type_id,Label(row.type_id),name,kind,
                row.quantity<0?1:row.quantity,bp?.material_efficiency,bp?.time_efficiency,bp?.runs>=0?bp.runs:null,
                string.Join(" / ",path),bp==null?"—":State(bp),fetched_at){Site=site});
        }
        return rows;
    }

    public override string ToString()=>$"{name} · {character_id} · {assets.Length:N0} 条 · {DateTimeOffset.FromUnixTimeSeconds(fetched_at).LocalDateTime:g}";
}

public partial class Shell
{
    void PersonalInventory(object sender,RoutedEventArgs e)=>ShowPersonalInventory<AssetRow>();
    void PersonalPrints(object sender,RoutedEventArgs e)=>ShowPersonalInventory<BlueprintRow>();
    void PersonalIndustry(object sender,RoutedEventArgs e)=>ShowPersonalInventory<JobRow>();

    async void ShowPersonalInventory<T>() where T:PersonalRow
    {
        string file=Path.Combine(Sync.Root,"personal.db");
        try
        {
            var all=await Task.Run(()=>PersonalSnapshot<T>.Read(file));
            if(IsVisible)BuildPersonalInventory(file,all,Login.FetchInventory<T>).ShowDialog();
        }
        catch(Exception){MessageBox.Show(this,$"独立{PersonalSnapshot<T>.Label}库读取失败，未修改原库。");}
    }

    internal Window BuildPersonalInventory<T>(string file,List<PersonalSnapshot<T>> initial,
        Func<string,long?,Action<string>,CancellationToken,Task<(PersonalSnapshot<T> Data,DateTime Expiry)>> fetch)
        where T:PersonalRow
    {
        bool prints=PersonalSnapshot<T>.Blueprints;
        string label=PersonalSnapshot<T>.Label;
        var panel=new StackPanel{Margin=new Thickness(18)};
        var win=new Window{Owner=this,Title="独立个人"+label,Width=590,Height=500,
            Content=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto},
            Background=Background,Foreground=Foreground,WindowStartupLocation=WindowStartupLocation.CenterOwner};
        var list=new ComboBox();
        var open=new Button{Content="查看选中角色",IsEnabled=false};
        var import=new Button{Content="导入完整资产快照 JSON"};
        bool allowImport=typeof(T)==typeof(AssetRow);
        if(!allowImport)import.Visibility=Visibility.Collapsed;
        var hint=new TextBlock{Text=$"在线同步仅申请个人{label}读取权限。请填写应用 Client ID，登记下方回调。同步中换角会取消下载。",TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,15,0,6)};
        var callback=new TextBox{Text=Login.Callback,IsReadOnly=true};
        var client=new TextBox{Padding=new Thickness(6),ToolTip="32 位 Client ID，无需密钥"};
        System.Windows.Automation.AutomationProperties.SetName(client,"应用 Client ID");
        string start="登录 EVE 并同步个人"+label;
        var online=new Button{Content=start};
        var note=new TextBlock{Text="每个角色仅保留最新快照。个人库未加密，请自行备份。",TextWrapping=TextWrapping.Wrap};
        foreach(var control in new UIElement[]{list,open,import,hint,callback,client,online,note})panel.Children.Add(control);
        CancellationTokenSource? pending=null;
        win.Closed+=(_,_)=>pending?.Cancel();
        list.SelectionChanged+=(_,_)=>{
            pending?.Cancel();
            open.IsEnabled=pending==null && list.SelectedItem is PersonalSnapshot<T>;
        };
        void Refresh(List<PersonalSnapshot<T>> all,long? id=null)
        {
            list.ItemsSource=all.Cast<object>().Append("添加角色 · 使用本次登录身份").ToList();
            list.SelectedIndex=id==null?0:all.FindIndex(x=>x.character_id==id);
        }
        async Task Confirm(PersonalSnapshot<T> data,CancellationToken cancel=default,DateTime? expiry=null)
        {
            Login.CheckActive(expiry,cancel);
            if(!win.IsVisible)return;
            var warning=data.assets.Length==0?$"空快照将清空此角色已有的所有{label}记录。":$"仅替换此角色较早的{label}快照。";
            if(MessageBox.Show(win,$"{data}\n{warning}\n个人库未加密，是否保存？","确认角色与数量",
                MessageBoxButton.YesNo,MessageBoxImage.Warning,MessageBoxResult.No)!=MessageBoxResult.Yes)
            {note.Text="已放弃本次快照。";return;}
            Login.CheckActive(expiry,cancel);
            panel.IsEnabled=false;
            var saved=await Task.Run(()=>{
                Directory.CreateDirectory(Path.GetDirectoryName(file)!);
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
            var expected=(selected as PersonalSnapshot<T>)?.character_id;
            var clientId=client.Text.Trim();
            online.Content="取消同步";
            open.IsEnabled=import.IsEnabled=client.IsEnabled=false;
            note.Text="等待浏览器授权，登录与下载限时 3 分钟。";
            try
            {
                IProgress<string> progress=new Progress<string>(text=>{
                    if(pending==timeout && !timeout.IsCancellationRequested)note.Text=text;
                });
                var (data,expiry)=await Task.Run(()=>fetch(clientId,expected,progress.Report,timeout.Token));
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
                open.IsEnabled=list.SelectedItem is PersonalSnapshot<T>;
            }
        };
        void Display(PersonalSnapshot<T> data,List<Holding> rows,PersonalJobs? jobs)
        {
            var pilot=new Character(data.character_id,data.name,"",prints?0:rows.Count,prints?rows.Count:0,null);
            var view=HoldingsWindow(rows,personal:pilot,blueprints:prints);
            if(prints)view.Title=$"{data.name} · {data.character_id} · 个人蓝图只读快照"+
                (jobs==null?"":$" · 任务快照 {DateTimeOffset.FromUnixTimeSeconds(jobs.fetched_at).LocalDateTime:g}");
            view.Owner=win;
            view.ShowDialog();
        }
        open.Click+=async (_,_)=>{
            if(list.SelectedItem is not PersonalSnapshot<T> data)return;
            panel.IsEnabled=false;
            try
            {
                if(data is PersonalJobs tasks)
                {
                    var jobs=await Task.Run(()=>JobRow.Display(tasks,items));
                    var pilot=new Character(data.character_id,data.name,"",0,0,null);
                    if(win.IsVisible)JobsWindow(win,pilot,jobs,data.fetched_at).ShowDialog();
                    return;
                }
                var (rows,linked)=await Task.Run(()=>{
                    var inventory=prints?PersonalAssets.Read(file,data.character_id).SingleOrDefault():null;
                    var jobs=prints?PersonalJobs.Read(file,data.character_id).SingleOrDefault():null;
                    return (data.Rows(items,inventory,jobs),jobs);
                });
                if(win.IsVisible)Display(data,rows,linked);
            }
            catch(Exception){note.Text=$"无法读取该角色的{label}快照。";}
            finally{panel.IsEnabled=true;}
        };
        if(allowImport)import.Click+=async (_,_)=>{
            var dialog=new OpenFileDialog{Filter="资产快照|*.json"};
            if(dialog.ShowDialog(win)!=true)return;
            panel.IsEnabled=false;
            try
            {
                var data=await Task.Run(()=>{
                    using var input=File.OpenRead(dialog.FileName);
                    var snapshot=PersonalSnapshot<T>.Parse(input);
                    snapshot.Rows(items);
                    return snapshot;
                });
                await Confirm(data);
            }
            catch(InvalidDataException ex){note.Text=ex.Message;}
            catch(Exception){note.Text="导入或回读失败，请检查文件格式和本地存储。";}
            finally{panel.IsEnabled=true;}
        };
        Refresh(initial);
        return win;
    }
}
