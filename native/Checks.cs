using System.Net.Http;
using System.IO;
using Controls=System.Windows.Controls;
using System.Diagnostics;
using System.Globalization;
using System.Windows;
using System.Windows.Threading;

namespace Dealer;

internal static class Checks
{
    static void CheckMarginal(Item item,Limits limits)
    {
        Deal? Quote(Item x,Limits p,long after)=>Trade.Match(x,[new(1,1),new(3,2),new(5,2)],[new(10,5)],p,0,after);
        var start=Quote(item,limits,0)!;
        var other=Quote(item with {Id=35},limits,0)!;
        var one=Trade.Marginal([start],limits,Quote,default).Single();
        if(one is not {Qty:5,Cost:17,Net:33})throw new InvalidOperationException("marginal append");
        var tie=Trade.Marginal([other,start],limits with {Cargo=1},Quote,default).Single();
        if(tie.Item.Id!=item.Id)throw new InvalidOperationException("marginal tie");
        if(Quote(item,limits with {MinNet=20},0)?.Qty!=3)throw new InvalidOperationException("minimum batch profit");
        var rollback=Trade.Match(item,[new(10,2),new(12,6)],[new(18,8,6),new(15,8)],limits,0,0);
        if(rollback is not {Qty:2,Net:10})throw new InvalidOperationException("marginal bid rollback");
        foreach(int cash in new[]{1,2,5,10,17,32,34})
        foreach(int cargo in new[]{1,3,6,10})
        {
            var rows=Trade.Marginal([other,start],limits with {Cash=cash,Cargo=cargo},Quote,default);
            if(rows.Sum(x=>x.Cost)>cash || rows.Sum(x=>x.Space)>cargo || rows.DistinctBy(x=>x.Item.Id).Count()!=rows.Count)
                throw new InvalidOperationException("marginal shared limits");
        }
        var asks=Enumerable.Range(1,1000).Select(i=>new Order(i,1)).ToList();
        List<Order> bids=[new(1001,1000)];
        var deep=limits with {Cash=500500,Cargo=1000};
        Deal? Next(Item x,Limits p,long after)=>Trade.Match(x,asks,bids,p,0,after);
        var clock=Stopwatch.StartNew();
        var loaded=Trade.Marginal([Next(item,deep,0)!],deep,Next,default).Single();
        if(loaded!=Trade.Match(item,asks,bids,deep,0))throw new InvalidOperationException("depth equivalence");
        Console.WriteLine($"marginal-1000-ms={clock.ElapsedMilliseconds}");
        try{Trade.Match(item,asks,bids,deep,0,0,new CancellationToken(true));}
        catch(OperationCanceledException){return;}
        throw new InvalidOperationException("depth cancellation");
    }

    sealed class InventoryPages(Func<int,HttpResponseMessage> respond,string resource):HttpMessageHandler
    {
        int page;
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request,CancellationToken cancel)
        {
            cancel.ThrowIfCancellationRequested();
            page++;
            var path=resource=="industry/jobs"?resource+"?include_completed=true":resource+"?page="+page;
            if(request.RequestUri?.AbsoluteUri!=$"https://esi.evetech.net/characters/1/{path}" ||
               request.Headers.Authorization?.ToString()!="Bearer simulated" ||
               request.Headers.GetValues("X-Compatibility-Date").Single()!="2026-08-18")
                throw new InvalidOperationException("asset request");
            return Task.FromResult(respond(page));
        }
    }

    static async Task CheckAssetSync(string db,LoginIdentity who)
    {
        var pilot=who with {Id=1,Name="A"};
        var before=File.ReadAllBytes(db);
        static HttpResponseMessage Page(int count,long id=11,long site=77,long qty=1)
        {
            var message=new HttpResponseMessage{Content=new StringContent(id==0?"[]":
                $$"""[{"item_id":{{id}},"type_id":34,"quantity":{{qty}},"location_id":{{site}},"location_flag":"Cargo"}]""")};
            message.Content.Headers.LastModified=DateTimeOffset.FromUnixTimeSeconds(200);
            if(count>0)message.Headers.Add("X-Pages",count.ToString());
            return message;
        }
        async Task<PersonalAssets> Fetch(Func<int,HttpResponseMessage> reply,LoginIdentity? identity=null,
            CancellationToken stop=default)
        {
            using var client=new HttpClient(new InventoryPages(reply,"assets"));
            return await PersonalAssets.Download(identity??pilot,"simulated",1,client,_=>{},stop);
        }
        async Task Reject(Func<int,HttpResponseMessage> reply,LoginIdentity? identity=null,CancellationToken stop=default)
        {
            try
            {
                var data=await Fetch(reply,identity,stop);
                data.Save(db,stop);
            }
            catch(Exception ex) when(ex is InvalidDataException or OperationCanceledException or System.Text.Json.JsonException)
            {
                if(ex.Message.Contains("simulated") || !File.ReadAllBytes(db).SequenceEqual(before))
                    throw new InvalidOperationException("failed asset sync changed data or exposed token");
                return;
            }
            throw new InvalidOperationException("accepted partial assets");
        }
        await Reject(p=>p==1?Page(2):new(System.Net.HttpStatusCode.ServiceUnavailable));
        await Reject(p=>Page(0));
        await Reject(p=>Page(p==1?2:3,p));
        await Reject(p=>Page(2));
        await Reject(p=>Page(2,p==1?11:0));
        await Reject(p=>Page(1,11,11));
        await Reject(p=>Page(1,qty:0));
        await Reject(p=>new(System.Net.HttpStatusCode.TooManyRequests){Headers={{"Retry-After","10"}}});
        await Reject(p=>new(System.Net.HttpStatusCode.Unauthorized));
        await Reject(p=>p==1?Page(2):new(System.Net.HttpStatusCode.Forbidden));
        await Reject(p=>new(System.Net.HttpStatusCode.PartialContent));
        await Reject(p=>{var page=Page(2,p);page.Content.Headers.LastModified=null;return page;});
        await Reject(p=>new(System.Net.HttpStatusCode.Redirect));
        await Reject(p=>new(){Content=new StringContent("[") ,Headers={{"X-Pages","1"}}});
        await Reject(p=>{
            var response=Page(2,p);
            if(p==2)response.Content.Headers.LastModified=DateTimeOffset.FromUnixTimeSeconds(201);
            return response;
        });
        HttpResponseMessage NoRequest(int p)=>throw new InvalidOperationException("unauthorized asset request");
        await Reject(NoRequest,pilot with {Scopes=[]});
        await Reject(NoRequest,pilot with {Id=2});
        await Reject(NoRequest,pilot with {Expiry=DateTime.UtcNow.AddSeconds(-1)});
        using var cancel=new CancellationTokenSource();
        await Reject(p=>{cancel.Cancel();return Page(2);},stop:cancel.Token);
        var single=await Fetch(_=>Page(1));
        if(single.assets.Single().item_id!=11 || single.fetched_at!=200)throw new InvalidOperationException("single page time");
        var empty=await Fetch(_=>Page(1,0));
        if(empty.assets.Length!=0)throw new InvalidOperationException("explicit empty assets");
        var complete=await Fetch(p=>p==1?Page(2):Page(2,12,11));
        try{complete.Save(db,cancel.Token);throw new InvalidOperationException("late sync");}
        catch(OperationCanceledException){}
        try{complete.Save(db,expiry:DateTime.UtcNow.AddSeconds(-1));throw new InvalidOperationException("expired sync");}
        catch(InvalidDataException){}
        if(!File.ReadAllBytes(db).SequenceEqual(before))throw new InvalidOperationException("late sync changed db");
        using(var fixture=new Microsoft.Data.Sqlite.SqliteConnection($"Data Source={db};Pooling=False"))
        {
            fixture.Open();
            using var command=fixture.CreateCommand();
            command.CommandText="CREATE TRIGGER bad_stamp AFTER UPDATE OF payload ON personal_assets BEGIN UPDATE personal_assets SET stamp=999 WHERE pilot=1; END";
            command.ExecuteNonQuery();
            try{complete.Save(db);throw new InvalidOperationException("bad readback committed");}
            catch(InvalidDataException){}
            if(PersonalAssets.Read(db).Single(x=>x.character_id==1).fetched_at!=100)
                throw new InvalidOperationException("failed asset rollback");
            command.CommandText="DROP TRIGGER bad_stamp";
            command.ExecuteNonQuery();
        }
        var saved=complete.Save(db);
        if(saved.Count!=2 || saved[0].character_id!=1 || saved[0].assets.Length!=2 ||
           saved[0].Rows([])[1].Site!=77 || saved[1].character_id!=2 || saved[1].assets.Single().quantity!=4)
            throw new InvalidOperationException("asset sync isolation");
    }

    static async Task CheckBlueprintSync(string db,LoginIdentity who,Shell shell)
    {
        var pilot=who with {Id=1,Name="A",Scopes=["esi-characters.read_blueprints.v1"]};
        BlueprintRow original=new(30,34,-1,11,"Hangar",10,20,-1);
        var copy=original with {item_id=31,quantity=-2,runs=0,material_efficiency=0,time_efficiency=0};
        var stack=original with {item_id=32,quantity=3};
        var unknown=copy with {item_id=33,runs=-1};
        var old=new PersonalBlueprints(1,"A",101,[original]);
        var other=new PersonalBlueprints(2,"B",102,[copy with {item_id=30,runs=7}]);
        var only=Path.GetTempFileName();
        try
        {
            if(PersonalBlueprints.Read(db).Count!=0)throw new InvalidOperationException("assets-only db");
            old.Save(only);
            if(PersonalAssets.Read(only).Count!=0 || PersonalBlueprints.Read(only).Single().Rows([]).Single().Site!=11)
                throw new InvalidOperationException("blueprint-only db");
        }
        finally{File.Delete(only);}
        old.Save(db);
        other.Save(db);
        var before=File.ReadAllBytes(db);
        static HttpResponseMessage Page(int count,params BlueprintRow[] data)
        {
            var message=new HttpResponseMessage{Content=new StringContent(System.Text.Json.JsonSerializer.Serialize(data))};
            message.Content.Headers.LastModified=DateTimeOffset.FromUnixTimeSeconds(300);
            message.Headers.Add("X-Pages",count.ToString());
            return message;
        }
        async Task<PersonalBlueprints> Fetch(Func<int,HttpResponseMessage> reply,LoginIdentity? identity=null)
        {
            using var client=new HttpClient(new InventoryPages(reply,"blueprints"));
            return await PersonalBlueprints.Download(identity??pilot,"simulated",1,client,_=>{},default);
        }
        async Task Reject(Func<int,HttpResponseMessage> reply,LoginIdentity? identity=null)
        {
            try{(await Fetch(reply,identity)).Save(db);}
            catch(Exception ex) when(ex is InvalidDataException or System.Text.Json.JsonException)
            {
                if(!File.ReadAllBytes(db).SequenceEqual(before))throw new InvalidOperationException("partial blueprint write");
                return;
            }
            throw new InvalidOperationException("accepted bad blueprints");
        }
        await Reject(p=>p==1?Page(2,original):new(System.Net.HttpStatusCode.ServiceUnavailable));
        await Reject(p=>Page(2,copy));
        await Reject(p=>Page(1,original with {quantity=-3}));
        await Reject(p=>Page(1,copy with {runs=-2}));
        await Reject(p=>Page(1,original with {runs=0}));
        await Reject(p=>Page(1,original with {time_efficiency=-1}));
        await Reject(p=>new(){Headers={{"X-Pages","1"}},Content=new StringContent(
            """[{"item_id":30,"type_id":34,"quantity":-2,"location_id":11,"location_flag":"Hangar","material_efficiency":1,"time_efficiency":2}]""")});
        await Reject(p=>throw new InvalidOperationException("wrong permission sent"),pilot with {Scopes=[PersonalAssets.Scope]});
        var complete=await Fetch(p=>p==1?Page(2,original,copy):Page(2,stack,unknown));
        complete.Save(db);
        try{old.Save(db);throw new InvalidOperationException("stale blueprints");}
        catch(InvalidDataException){}
        var all=PersonalBlueprints.Read(db);
        var assets=PersonalAssets.Read(db);
        var rows=all[0].Rows([],PersonalAssets.Read(db,1).Single());
        if(PersonalAssets.Read(db,99).Count!=0)throw new InvalidOperationException("missing pilot locations");
        if(all.Count!=2 || all[0].character_id!=1 || rows.Count!=4 ||
           rows[0] is not {Kind:"原图 BPO",Me:10,Te:20,Remaining:"无限",Qty:1,Site:77,Job:"任务未同步"} ||
           rows[1] is not {Kind:"拷贝 BPC",Me:0,Te:0,Remaining:"0",Runs:0} ||
           rows[2] is not {Kind:"原图 BPO",Qty:3} || rows[3].Remaining!="未知" ||
           all[1].Rows([],assets.Single(x=>x.character_id==2)).Single() is not {Scope:"char:2",Id:30,Runs:7,Site:88})
            throw new InvalidOperationException("independent blueprint rows");
        try{all[0].Rows([],assets.Single(x=>x.character_id==2));throw new InvalidOperationException("cross pilot locations");}
        catch(InvalidDataException){}
        var view=shell.HoldingsWindow(rows,personal:new Character(1,"A","",0,4,null),blueprints:true);
        var grid=((Controls.DockPanel)view.Content).Children.OfType<Controls.DataGrid>().Single();
        if(grid.Items.Count!=4 || grid.Items[1] is not Holding {Remaining:"0"})throw new InvalidOperationException("blueprint view");
        view.Close();
        var empty=await Fetch(_=>Page(1));
        var saved=(empty with {fetched_at=301}).Save(db);
        if(saved[0].assets.Length!=0 || saved[1].assets.Single().runs!=7 ||
           !System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(assets).SequenceEqual(
             System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(PersonalAssets.Read(db))))
            throw new InvalidOperationException("blueprint clear isolation");
    }

    static async Task CheckJobSync(string db,LoginIdentity who,Shell shell)
    {
        var pilot=who with {Id=1,Name="A",Scopes=["esi-industry.read_character_jobs.v1"]};
        long now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
        string[] states=["active","paused","ready","delivered","cancelled","reverted"];
        var end=DateTimeOffset.FromUnixTimeSeconds(now+900);
        var entries=states.Select((status,i)=>new JobRow(400+i,1,1,30+i,34,5,status,end)).ToArray();
        var prints=new PersonalBlueprints(1,"A",400,entries.Select(j=>
            new BlueprintRow(j.blueprint_id,34,-1,11,"Hangar",10,20,-1)).ToArray());
        prints.Save(db);
        if(PersonalJobs.Read(db).Count!=0 || prints.Rows([])[0].Job!="任务未同步")
            throw new InvalidOperationException("no task table");
        new PersonalJobs(1,"A",100,[]).Save(db);
        var other=new PersonalJobs(2,"B",now-1,[entries[0] with {installer_id=2,status="delivered"}]);
        other.Save(db);
        var before=File.ReadAllBytes(db);
        var originalAssets=System.Text.Json.JsonSerializer.Serialize(PersonalAssets.Read(db));
        var originalPrints=System.Text.Json.JsonSerializer.Serialize(PersonalBlueprints.Read(db));
        HttpResponseMessage Reply(params JobRow[] values)
        {
            var res=new HttpResponseMessage{Content=new StringContent(System.Text.Json.JsonSerializer.Serialize(values))};
            res.Content.Headers.LastModified=DateTimeOffset.FromUnixTimeSeconds(now-10);
            return res;
        }
        async Task<PersonalJobs> Fetch(Func<int,HttpResponseMessage> respond,LoginIdentity? identity=null,CancellationToken token=default)
        {
            using var http=new HttpClient(new InventoryPages(respond,"industry/jobs"));
            return await PersonalJobs.Download(identity??pilot,"simulated",1,http,_=>{},token);
        }
        async Task Reject(Func<int,HttpResponseMessage> respond,LoginIdentity? identity=null,CancellationToken token=default)
        {
            try{(await Fetch(respond,identity,token)).Save(db,token);}
            catch(Exception ex) when(ex is InvalidDataException or OperationCanceledException or System.Text.Json.JsonException)
            {
                if(!File.ReadAllBytes(db).SequenceEqual(before))throw new InvalidOperationException("failed jobs changed database");
                return;
            }
            throw new InvalidOperationException("invalid job batch accepted");
        }
        HttpResponseMessage NoRequest(int page)=>throw new InvalidOperationException("unauthorized task request");
        await Reject(NoRequest,pilot with {Scopes=[PersonalBlueprints.Scope]});
        await Reject(NoRequest,pilot with {Id=2});
        await Reject(NoRequest,token:new CancellationToken(true));
        await Reject(_=>new(System.Net.HttpStatusCode.Forbidden));
        await Reject(_=>{var res=Reply(entries);res.Headers.Add("X-Pages","2");return res;});
        await Reject(_=>Reply(entries[0],entries[0]));
        await Reject(_=>Reply(entries[0] with {status="unsupported"}));
        await Reject(_=>Reply(entries[0] with {installer_id=2}));
        await Reject(_=>Reply(entries[0] with {blueprint_id=0}));
        await Reject(_=>Reply(entries[0] with {runs=0}));
        await Reject(_=>new(){Content=new StringContent("[")});
        int calls=0;
        var downloaded=await Fetch(_=>{calls++;return Reply(entries);});
        downloaded.Save(db);
        var saved=PersonalJobs.Read(db,1).Single();
        var otherPrints=PersonalBlueprints.Read(db,2).Single();
        var linked=prints.Rows([],jobs:saved);
        if(calls!=1 || saved.assets.Length!=6 || !linked.Select(h=>h.Job).SequenceEqual(new[]{
            "制造 · 进行中","制造 · 暂停","制造 · 待交付","快照未见占用","快照未见占用","快照未见占用"}) ||
           otherPrints.Rows([],jobs:PersonalJobs.Read(db,2).Single()).Single().Job!="快照未见占用" ||
           !JobRow.Stale(now-300,now) || JobRow.Stale(now-299,now) ||
           prints.Rows([],jobs:saved with {fetched_at=now-301})[0].Job!="任务已过期 · 未知")
            throw new InvalidOperationException("job occupancy");
        try{prints.Rows([],jobs:other);throw new InvalidOperationException("cross character jobs");}
        catch(InvalidDataException){}
        var jobs=JobRow.Display(saved,[]);
        var actor=new Character(1,"A","",0,6,null);
        var view=shell.JobsWindow(shell,actor,jobs,saved.fetched_at);
        var panel=(Controls.DockPanel)view.Content;
        var bar=panel.Children.OfType<Controls.WrapPanel>().Single();
        if(panel.Children.OfType<Controls.DataGrid>().Single().Items.Count!=6 ||
           bar.Children.OfType<Controls.ComboBox>().Single().Visibility!=Visibility.Collapsed ||
           !bar.Children.OfType<Controls.TextBlock>().Single().Text.Contains("未交付 3") ||
           jobs.Single(j=>j.BlueprintId==33).State!="已交付")throw new InvalidOperationException("personal task view");
        view.Close();
        try{shell.JobsWindow(shell,actor,[jobs[0] with {Scope="corp:1"}],saved.fetched_at);
            throw new InvalidOperationException("corporation in personal task view");}
        catch(InvalidDataException){}
        var empty=await Fetch(_=>Reply());
        (empty with {fetched_at=now}).Save(db);
        try{saved.Save(db);throw new InvalidOperationException("stale job overwrite");}
        catch(InvalidDataException){}
        if(PersonalJobs.Read(db,1).Single().assets.Length!=0 || PersonalJobs.Read(db,2).Single().assets.Length!=1 ||
           originalAssets!=System.Text.Json.JsonSerializer.Serialize(PersonalAssets.Read(db)) ||
           originalPrints!=System.Text.Json.JsonSerializer.Serialize(PersonalBlueprints.Read(db)))
            throw new InvalidOperationException("task snapshot isolation");
    }

    static async Task CheckAuthorization<T>(Shell shell,string file,LoginIdentity previous) where T:PersonalRow
    {
        var all=PersonalSnapshot<T>.Read(file).OrderBy(x=>x.character_id).ToList();
        var before=File.ReadAllBytes(file);
        string scope=PersonalSnapshot<T>.Scope;
        var pilot=previous with {Id=1,Name="A",Requested=[scope],Scopes=[scope]};
        var path=PersonalSnapshot<T>.Jobs?"industry/jobs":PersonalSnapshot<T>.Blueprints?"blueprints":"assets";
        async Task Reject(LoginIdentity identity,int code,string expected)
        {
            using var client=new HttpClient(new InventoryPages(_=>code==0
                ?throw new InvalidOperationException("request without permission")
                :new System.Net.Http.HttpResponseMessage((System.Net.HttpStatusCode)code)
                    {Content=new StringContent("ignored-private-response")},path));
            try{await PersonalSnapshot<T>.Download(identity,"simulated",1,client,_=>{},default);}
            catch(InvalidDataException ex) when(ex.Message.Contains(expected) &&
                !ex.Message.Contains("ignored-private-response") && !ex.Message.Contains("simulated")){return;}
            throw new InvalidOperationException("personal permission rejection");
        }
        await Reject(pilot with {Scopes=[PersonalSnapshot<T>.Jobs?PersonalAssets.Scope:PersonalJobs.Scope]},0,"未授予");
        await Reject(pilot with {Expiry=DateTime.UtcNow.AddSeconds(-1)},0,"重新登录");
        await Reject(pilot,401,"重新登录");
        await Reject(pilot,403,"无权读取");

        var started=new TaskCompletionSource<CancellationToken>(TaskCreationOptions.RunContinuationsAsynchronously);
        var reply=new TaskCompletionSource<(PersonalSnapshot<T>,DateTime)>(TaskCreationOptions.RunContinuationsAsynchronously);
        var view=shell.BuildPersonalInventory(file,all,(_,id,_,token)=>{
            if(id!=1)throw new InvalidOperationException("wrong request target");
            started.SetResult(token);
            return reply.Task;
        });
        try
        {
            var panel=(Controls.StackPanel)((Controls.ScrollViewer)view.Content).Content;
            var list=panel.Children.OfType<Controls.ComboBox>().Single();
            var sync=panel.Children.OfType<Controls.Button>().Single(b=>b.Content.ToString()!.StartsWith("登录 EVE"));
            var note=panel.Children.OfType<Controls.TextBlock>().Last();
            sync.RaiseEvent(new RoutedEventArgs(Controls.Button.ClickEvent));
            var token=await started.Task.WaitAsync(TimeSpan.FromSeconds(5));
            list.SelectedIndex=1;
            reply.SetResult((all[0],DateTime.UtcNow.AddMinutes(1)));
            var wait=Stopwatch.StartNew();
            while(Equals(sync.Content,"取消同步") && wait.Elapsed<TimeSpan.FromSeconds(5))await Task.Delay(10);
            if(!token.IsCancellationRequested || !ReferenceEquals(list.SelectedItem,all[1]) || !note.Text.Contains("已取消") ||
                !File.ReadAllBytes(file).SequenceEqual(before))throw new InvalidOperationException("late response after character switch");
        }
        finally{view.Close();}
    }

    public static int Run(string[] args)
    {
        static void Require(bool ok, string test)
        {
            if (!ok) throw new InvalidOperationException(test);
        }
        Console.OutputEncoding = System.Text.Encoding.UTF8;
        static void Stage(string name) => Console.Error.WriteLine($"{DateTime.UtcNow:O} {name}");
        Stage("startup");
        var app = Application.Current;
        app.Dispatcher.InvokeAsync(async () => {
            try
            {
                using var rsa=System.Security.Cryptography.RSA.Create(2048);
                var key=new Microsoft.IdentityModel.Tokens.RsaSecurityKey(rsa){KeyId="local-test"};
                string TestToken(DateTime end)=>new Microsoft.IdentityModel.JsonWebTokens.JsonWebTokenHandler().CreateToken(
                    new Microsoft.IdentityModel.Tokens.SecurityTokenDescriptor{
                        Issuer="https://login.eveonline.com/",Audiences={"test","EVE Online"},
                        IssuedAt=DateTime.UtcNow.AddMinutes(-5),NotBefore=DateTime.UtcNow.AddMinutes(-5),Expires=end,
                        Claims=new Dictionary<string,object>{{"sub","CHARACTER:EVE:42"},{"name","Test"},{"scp",new[]{"scope-a","scope-b"}}},
                        SigningCredentials=new(key,Microsoft.IdentityModel.Tokens.SecurityAlgorithms.RsaSha256)
                    });
                var jwt=TestToken(DateTime.UtcNow.AddMinutes(20));
                try
                {
                    await Login.Verify(TestToken(DateTime.UtcNow.AddMinutes(-1)),"test",[key]);
                    throw new InvalidOperationException("accepted expired token");
                }
                catch(InvalidDataException ex) when(ex.Message.Contains("重新登录")){}
                var identity=await Login.Verify(jwt,"test",[key]);
                Require(identity.Id==42 && identity.Scopes.Length==2,"identity");
                var assetsScope=Character.Permissions[0].Scope;
                var jobsScope=Character.Permissions[2].Scope;
                var partialLogin=identity with {Requested=[assetsScope,jobsScope],Scopes=[assetsScope]};
                var otherLogin=identity with {Id=43,Requested=[jobsScope],Scopes=[jobsScope]};
                Require(partialLogin.Summary().Contains("已返回 · 个人资产") && partialLogin.Summary().Contains("未返回 · 个人工业") &&
                    !otherLogin.Summary().Contains(assetsScope) && otherLogin.Summary().Contains("已返回 · 个人工业") &&
                    identity.Summary().Contains("scope-a"),"per-character scope snapshot");
                bool rejected=false;
                try{await Login.Verify(jwt,"other",[key]);}catch(InvalidOperationException){rejected=true;}
                Require(rejected,"audience");
                Require(Login.AuthorizationCode(new(){{"code","accepted"}})=="accepted","single authorization code");
                foreach(var query in new System.Collections.Specialized.NameValueCollection[]{
                    new(){{"code","sample"},{"error","access_denied"}},new(){{"code","sample"},{"code","duplicate"}},
                    new(){{"error","sample"}},new()})
                {
                    try{Login.AuthorizationCode(query);throw new InvalidOperationException("invalid login callback");}
                    catch(InvalidDataException ex){Require(!ex.Message.Contains("sample"),"callback privacy");}
                }
                List<Holding> holdings=[];
                Finance? finance=null;
                Operations? ops=null;
                Require(Materials.Quantity(32000,1,0,0.9702m,false)==31047 &&
                    Materials.Quantity(1,12,10,0.9m,false)==12 &&
                    Materials.Quantity(100,1,10,1,true)==100,"material rounding");
                var sample=new Batch([new(1,"A",10,10,10,4)],"产品",2);
                Require(sample.Rows.Single().Buy==6 && sample.Estimate(100,10,15,5).Contains("预计净利润 60") &&
                    sample.Estimate(100,10,15,5).Contains("生产前现金 80"),"inventory opportunity cost");
                Require(!new Batch([new(1,"A",10,10,null)],"产品",2).Estimate(100,10,15,5).Contains("净利润"),"profit guard");
                var item = new Item(34,"三钛合金","Tritanium","矿物",1);
                var p = new Limits(100,5,0,0,0);
                var cargoLimits=new Limits(54,5,0,0,0);
                Deal? Quote(Item i,Limits l)=>Trade.Match(i,[new(i.Id==34?10:12,3)],[new(i.Id==34?15:18,3)],l,0);
                List<Deal> candidates=[Quote(item,cargoLimits)!,Quote(item with {Id=35},cargoLimits)!];
                var packed=Trade.Load(candidates,cargoLimits,1,Quote,default);
                Require(packed[0].Item.Id==35 && packed[1].Qty==1 && packed.Sum(d=>d.Cost)==46,"shared cash");
                var full=Trade.Load(candidates,cargoLimits with {Cash=100},2,Quote,default);
                Require(full.Sum(d=>d.Space)==5 && full[1].Qty==2,"shared cargo");
                Deal? Step(Item x,Limits l,long after)=>Trade.Match(x,x.Id==34?[new(1,1),new(9,4)]:[new(5,4)],[new(10,5)],l,0,after);
                var firstSteps=new[]{Step(item,p,0)!,Step(item with {Id=35},p,0)!};
                var marginal=Trade.Marginal(firstSteps,p,Step,default);
                Require(marginal.Count==2 && marginal[0].Qty==1 && marginal[1].Qty==4 && marginal.Sum(x=>x.Net)==29,"marginal volume");
                var tight=Trade.Marginal(firstSteps,p with {Cash=11},Step,default);
                Require(tight.Sum(x=>x.Cost)==11 && tight.Sum(x=>x.Qty)==3,"marginal cash");
                Require(Trade.Match(item,[new(1,1),new(2,3)],[new(10,4,3)],p,0,0)?.Qty==4,"marginal minimum");
                CheckMarginal(item,p);
                var deal = Trade.Match(item,[new(10,2),new(12,6)],[new(18,8,6),new(15,8)],p,0);
                Require(deal is { Qty:5, Cost:56, Net:19 }, "minimum rollback");
                Require(Trade.Match(item,[new(10,5,4)],[new(15,3)],p,0)==null,"ask minimum");
                Require(Trade.Match(item,[new(10,4)],[new(20,4)],new(24,10,10,10,1),0)?.Net==8.4m,"fees");
                Require(item.Matches("TRIT") && item.Matches("34") && item.Matches("三钛"),"search");
                var w = new Shell { Width=850, Height=540, ShowInTaskbar=false, Opacity=0 };
                w.Show();
                var sampleLogins=new Dictionary<long,LoginIdentity>{{42,partialLogin},{43,otherLogin with {Expiry=DateTime.UtcNow.AddMinutes(-1)}}};
                var loginView=w.BuildLoginWindow(sampleLogins);
                var loginPanel=(Controls.StackPanel)((Controls.ScrollViewer)loginView.Content).Content;
                var choices=loginPanel.Children.OfType<Controls.WrapPanel>().SelectMany(x=>x.Children.Cast<UIElement>()).ToArray();
                var boxes=choices.OfType<Controls.CheckBox>().ToArray();
                void Pick(string label)=>choices.OfType<Controls.Button>().Single(x=>Equals(x.Content,label))
                    .RaiseEvent(new RoutedEventArgs(Controls.Button.ClickEvent));
                string[] SelectedScopes()=>boxes.Where(x=>x.IsChecked==true).Select(x=>(string)x.Tag).ToArray();
                Require(SelectedScopes().Length==0,"no default scopes");
                boxes.Last().IsChecked=true;
                Pick("个人库存");
                Require(SelectedScopes().SequenceEqual(new[]{assetsScope}),"asset preset isolation");
                Pick("蓝图与资产");
                Require(SelectedScopes().Length==2 && SelectedScopes().Contains(Character.Permissions[1].Scope),"blueprint preset");
                Pick("个人交易");
                Require(SelectedScopes().ToHashSet().SetEquals([Character.Permissions[4].Scope,Character.Permissions[5].Scope]),"market preset");
                Pick("清空");
                Require(SelectedScopes().Length==0,"scope reset");
                Pick("工业任务");
                Require(SelectedScopes().SequenceEqual(new[]{jobsScope}),"job preset");
                loginPanel.Children.OfType<Controls.ComboBox>().Single().SelectedIndex=1;
                Require(SelectedScopes().Length==0,"switch clears pending scopes");
                Require(loginPanel.Children.OfType<Controls.TextBlock>().Any(x=>x.Text.Contains("已到期，请重新登录")) &&
                    loginPanel.Children.OfType<Controls.Button>().Any(x=>Equals(x.Content,"前往 EVE 官网管理授权")),"expired identity guidance");
                loginPanel.Children.OfType<Controls.Button>().Single(x=>Equals(x.Content,"移除此角色的本次验证记录"))
                    .RaiseEvent(new RoutedEventArgs(Controls.Button.ClickEvent));
                Require(sampleLogins.Count==1 && sampleLogins.ContainsKey(42) &&
                    loginPanel.Children.OfType<Controls.TextBlock>().Any(x=>x.Text.Contains("未撤销 EVE 端授权")) &&
                    !loginPanel.Children.OfType<Controls.TextBlock>().Any(x=>x.Text.Contains("已到期，请重新登录")),"forget only selected identity");
                loginView.Close();
                var assetDb=System.IO.Path.GetTempFileName();
                try
                {
                    var snapshotA=new PersonalAssets(1,"A",100,[new(11,34,1,77,"仓"),new(12,999,3,11,"内")]);
                    var snapshotB=new PersonalAssets(2,"B",101,[new(11,34,4,88,"仓")]);
                    snapshotA.Save(assetDb);
                    snapshotB.Save(assetDb);
                    bool staleRejected=false;
                    try{(snapshotA with {fetched_at=99,assets=[]}).Save(assetDb);}
                    catch(System.IO.InvalidDataException){staleRejected=true;}
                    var savedAssets=PersonalAssets.Read(assetDb);
                    Require(staleRejected && savedAssets.Count==2 && savedAssets[0].Rows([item]).Single() is {Scope:"char:2",Site:88} &&
                        savedAssets[1].Rows([item])[1] is {Scope:"char:1",Site:77,Qty:3},"independent inventory");
                    bool badAssets=false;
                    using var repeated=new System.IO.MemoryStream(System.Text.Json.JsonSerializer.SerializeToUtf8Bytes(
                        snapshotA with {assets=[snapshotA.assets[0],snapshotA.assets[0]]}));
                    try{PersonalAssets.Parse(repeated);}catch(System.IO.InvalidDataException){badAssets=true;}
                    Require(badAssets,"duplicate asset");
                    Stage("personal-asset-pages");
                    await CheckAssetSync(assetDb,partialLogin);
                    Stage("personal-blueprint-pages");
                    await CheckBlueprintSync(assetDb,partialLogin,w);
                    Stage("personal-industry-jobs");
                    await CheckJobSync(assetDb,partialLogin,w);
                    Stage("personal-authorization");
                    await CheckAuthorization<AssetRow>(w,assetDb,partialLogin);
                    await CheckAuthorization<BlueprintRow>(w,assetDb,partialLogin);
                    await CheckAuthorization<JobRow>(w,assetDb,partialLogin);
                    (snapshotA with {fetched_at=201,assets=[]}).Save(assetDb);
                    var replaced=PersonalAssets.Read(assetDb);
                    Require(replaced[0].assets.Length==0 && replaced[1].assets.Length==1,"replace one snapshot");
                }
                finally{System.IO.File.Delete(assetDb); }
                Chain? sampleChain=null;
                if(args.Length>2)
                {
                    using(var db=new Microsoft.Data.Sqlite.SqliteConnection("Data Source=:memory:"))
                    {
                        db.Open();
                        using var query=db.CreateCommand();
                        query.CommandText="CREATE TABLE sample(id INTEGER PRIMARY KEY,value TEXT)";
                        query.ExecuteNonQuery();
                        using var tx=db.BeginTransaction();
                        using var insert=new Sync.StaticInsert(tx,"sample",2);
                        insert.Add(1,"first");
                        insert.Add(2,null);
                        query.Transaction=tx;
                        query.CommandText="SELECT count(*) FROM sample WHERE value IS NULL";
                        Require((long)query.ExecuteScalar()! ==1,"clear previous parameter");
                        bool failed=false;
                        try{insert.Add(2,"duplicate");}
                        catch(System.IO.InvalidDataException ex){failed=ex.Message.Contains("sample 第 3 条") && ex.InnerException is Microsoft.Data.Sqlite.SqliteException;}
                        Require(failed,"identify failed insert");
                        tx.Rollback();
                        query.Transaction=null;
                        query.CommandText="SELECT count(*) FROM sample";
                        Require((long)query.ExecuteScalar()! ==0,"failed transaction rollback");
                    }
                    Stage("SDE validation");
                    var svc=new Sync(Stage,CancellationToken.None);
                    string brokenJson=System.IO.Path.GetTempFileName();
                    try
                    {
                        using(var zip=new System.IO.Compression.ZipArchive(System.IO.File.Create(brokenJson),System.IO.Compression.ZipArchiveMode.Create))
                        using(var writer=new System.IO.StreamWriter(zip.CreateEntry("groups.jsonl").Open()))
                        {
                            writer.WriteLine("""{"_key":1,"categoryID":25}""");
                            writer.WriteLine("{");
                        }
                        bool located=false;
                        try{svc.Parse(brokenJson);}
                        catch(System.IO.InvalidDataException ex)
                        {
                            located=ex.Message.Contains("groups.jsonl 第 2 行") && ex.InnerException is System.Text.Json.JsonException;
                        }
                        Require(located,"malformed SDE line diagnostics");
                    }
                    finally{System.IO.File.Delete(brokenJson);}
                    string target=System.IO.Path.GetTempFileName();
                    Item[] types;
                    try
                    {
                        Stage("SDE import");
                        types=svc.Import(args[2],target);
                        using var original=Data.Open(target);
                        using var version=original.CreateCommand();
                        version.CommandText="SELECT build FROM catalog";
                        long build=(long)version.ExecuteScalar()!;
                        version.CommandText="""
                            SELECT a.blueprint_type_id FROM activity_materials a
                            JOIN activity_products b ON b.product_type_id=a.material_type_id
                            WHERE a.activity='manufacturing' AND b.activity='manufacturing'
                            AND b.product_type_id IN (SELECT product_type_id FROM activity_products
                                WHERE activity IN ('manufacturing','reaction') GROUP BY product_type_id HAVING count(*)=1)
                            ORDER BY a.blueprint_type_id LIMIT 1
                            """;
                        int nestedId=Convert.ToInt32(version.ExecuteScalar());
                        original.Close();
                        var nested=Materials.Expand(target,nestedId,1,0,1,false,null,target+".missing");
                        sampleChain=nested;
                        Require(nested.Steps.Count>0 && nested.Purchases.Count>0,"real multi-level manufacturing");
                        Console.WriteLine($"chain blueprint={nestedId} steps={nested.Steps.Count} purchases={nested.Purchases.Count}");
                        Require(build>0,"archive build");
                        bool damaged=false;
                        try{svc.Import(target,target);}
                        catch(System.IO.InvalidDataException){damaged=true;}
                        Require(damaged,"invalid archive");
                        Require(Sync.ReadStatic(target,build).SequenceEqual(types) && Sync.ReadStatic(target,build+1).Length==0,"static version");
                        var chain=Materials.Expand(target,681,2,10,1,false,null,target+".missing");
                        Require(chain.Purchases.Any(m=>m.Id==38 && m.Needed==155) && chain.Cost==null,"real chain missing prices");
                        var trial=new Invention([new("产物",4,.5m)],[new(1,"材料",2,2,50)],new(){[34201]=10},"测试");
                        var quotes=trial.Compare(trial.Products.Single(),5,20,1);
                        Require(quotes.Count==9 && quotes[0].Whole==480 && quotes[0].Allocated==300 &&
                            quotes[1].Chance==.6m && quotes[1].Runs==5 && quotes[1].Attempt==130 && quotes[2].Whole==null,"decryptor costs");
                        Require(quotes[0] is {Copies:2,Surplus:3,Attempts:4,MeDelta:0,TeDelta:0} &&
                            quotes[1] is {Copies:1,Surplus:0,MeDelta:2,TeDelta:10} &&
                            quotes[2] is {Copies:1,Surplus:3,MeDelta:-1} &&
                            trial.Compare(trial.Products.Single(),int.MaxValue,0,1)[0].Surplus==1,"invention whole copies and modifiers");
                        Require(quotes[0].WithLimit(3) is {Completion: >0.499999999999 and <0.500000000001,Budget:360} &&
                            quotes[0].WithLimit(1).Completion==0 && quotes[2].WithLimit(5).Budget==null &&
                            (quotes[0] with {Copies=5000}).WithLimit(9999).Completion is >0.499999 and <0.500001 &&
                            (quotes[0] with {Chance=1}).WithLimit(2).Completion==1,"attempt budget and binomial tail");
                        Require(quotes[0].WithLimit(1) is {Attempts95:8,Budget95:960} &&
                            (quotes[0] with {Chance=.95m,Copies=1}).WithLimit(10).Attempts95==1 &&
                            (quotes[0] with {Chance=1,Copies=10000}).WithLimit(10).Attempts95==10000 &&
                            (quotes[0] with {Copies=10000}).WithLimit(10) is {Attempts95:null,Budget95:null} &&
                            quotes[2].WithLimit(5) is {Attempts95:>0,Budget95:null},"minimum attempts for 95 percent");
                        Require(trial.Compare(trial.Products.Single(),1,0,2)[1].Chance==1,"invention cap");
                        using(var lookup=Data.Open(target))
                        using(var find=lookup.CreateCommand())
                        {
                            find.CommandText="SELECT min(blueprint_type_id) FROM activity_products WHERE activity='invention' AND probability>0";
                            int sourceId=Convert.ToInt32(find.ExecuteScalar());
                            var sampleInvention=Invention.Read(target,sourceId,target+".missing");
                            Require(sampleInvention.Required.Count>0 && sampleInvention.SkillReport([]).Contains("未记录") &&
                                sampleInvention.SkillReport(sampleInvention.Required.ToDictionary(x=>x.Id,x=>x.Level)).Contains("缓存技能满足要求"),
                                "real invention prerequisites");
                            var standard=Invention.Read(target,683,target+".missing");
                            var trained=new Dictionary<int,int>{{11442,4},{11454,5},{21790,4}};
                            Require(standard.SkillFactor(trained)==1.4m && standard.SkillFactor([])==null,"invention skill factor");
                            trained[21790]=0;
                            Require(standard.SkillFactor(trained)==null,"insufficient encryption");
                            var dialog=w.InventionWindow(w,sampleInvention);
                            dialog.ShowInTaskbar=false;
                            dialog.Opacity=0;
                            dialog.Show();
                            var comparison=(System.Windows.Controls.DataGrid)((System.Windows.Controls.DockPanel)dialog.Content).Children[^1];
                            Require(comparison.Items.Count==9 && comparison.Items.Cast<InventionQuote>().All(x=>x.Whole==null),"invention real SDE");
                            comparison.SelectedIndex=1;
                            var quoteDetail=(System.Windows.Controls.TextBlock)((System.Windows.Controls.DockPanel)dialog.Content).Children[^2];
                            Require(quoteDetail.Text.Contains("加速装置") && quoteDetail.Text.Contains("TE +10"),"decryptor selection");
                            var inventionBar=(System.Windows.Controls.WrapPanel)((System.Windows.Controls.DockPanel)dialog.Content).Children[0];
                            var maxAttempts=inventionBar.Children.OfType<System.Windows.Controls.TextBox>().Last();
                            maxAttempts.Text="10001";
                            Require(comparison.Items.Count==0,"invalid attempt limit");
                            maxAttempts.Text="1";
                            Require(comparison.Items.Count==9 && comparison.Items.Cast<InventionQuote>().All(x=>Math.Abs(x.Completion!.Value-(double)x.Chance)<1e-10),"single attempt");
                            Console.WriteLine($"invention={sourceId} products={sampleInvention.Products.Count}");
                            dialog.Close();
                        }
                        var study=Research.Read(target,681);
                        Require(study.Me>0 && study.Te>0 && Research.Times(105,0,10,1).Sum()==256000 &&
                            Research.Times(105,1,2,0.5m).Single()==72 && Research.Times(105,10,10,1).Length==0,"research increments");
                        var researchPreview=w.ResearchWindow(w,681,study,8,16);
                        researchPreview.ShowInTaskbar=false;
                        researchPreview.Opacity=0;
                        researchPreview.Show();
                        var researchPanel=(System.Windows.Controls.DockPanel)researchPreview.Content;
                        var researchText=(System.Windows.Controls.TextBox)researchPanel.Children[1];
                        Require(researchText.Text.Contains("ME  8") && researchText.Text.Contains("TE  16"),"research preview");
                        var exampleFees=new ResearchFees(1000000,0.8m,4,0.25m,0.25m);
                        Require(exampleFees.Cost(105,5)==1700 && exampleFees.Cost(210,5)==3400,"research index discount and taxes");
                        var fields=((System.Windows.Controls.WrapPanel)researchPanel.Children[0]).Children.OfType<System.Windows.Controls.TextBox>().ToArray();
                        fields[1].Text="1000000";
                        fields[2].Text="5";
                        Require(researchText.Text.Contains("费用 未估算"),"missing TE index");
                        fields[3].Text="3";
                        string FeeLine()=>researchText.Text.Split(Environment.NewLine)[0].Split("费用 ")[1];
                        var quoted=FeeLine();
                        fields[0].Text="0.5";
                        Require(quoted.Contains("ISK") && quoted==FeeLine(),"time factor independent of research cost");
                        fields[0].Text="0";
                        Require(researchText.Text.Contains("倍率须"),"invalid research factor");
                        researchPreview.Close();
                        var batch=Materials.Read(target,681,2,10,1,false,null);
                        Require(batch.Output==2 && batch.Rows.Any(m=>m.Id==38 && m.Needed==155 && m.Reference==null),"offline recipe");
                        if(args.Length>3)
                        {
                            string prices=target+".prices";
                            try
                            {
                                using var doc=System.Text.Json.JsonDocument.Parse(System.IO.File.ReadAllBytes(args[3]));
                                var saved=PublicPrices.Save(prices,doc.RootElement,null,default);
                                var priced=Invention.Read(target,683,prices);
                                var estimates=priced.Compare(priced.Products.First(),1,0,1);
                                Require(estimates[0].Whole>0 && estimates.Any(x=>x.Attempt>estimates[0].Attempt),"priced invention");
                                Console.WriteLine($"priced invention options={estimates.Count(x=>x.Whole>0)}");
                                var valued=Materials.Read(target,681,2,10,1,false,null,false,prices);
                                Require(valued.Rows.Single(m=>m.Id==38).Value==155*saved.Values[38],"public average");
                                Console.WriteLine($"prices={saved.Values.Count} material38={valued.Rows.Single(m=>m.Id==38).Value}");
                                var truncated=System.Text.Json.JsonSerializer.SerializeToElement(saved.Values.Take(1000)
                                    .Select(x=>new {type_id=x.Key,average_price=x.Value}));
                                bool partialRejected=false;
                                try{PublicPrices.Save(prices,truncated,null,default);}
                                catch(System.IO.InvalidDataException ex){partialRejected=ex.Message.Contains("80%");}
                                Require(partialRejected && PublicPrices.Read(prices)?.Fetched==saved.Fetched,"partial price snapshot rejected");
                                Require(PublicPrices.Save(prices,doc.RootElement,null,default).Values.Count==saved.Values.Count,"complete price refresh");
                                using var empty=System.Text.Json.JsonDocument.Parse("[]");
                                bool failed=false;
                                try{PublicPrices.Save(prices,empty.RootElement,null,default);}
                                catch(System.IO.InvalidDataException){failed=true;}
                                Require(failed && PublicPrices.Read(prices)?.Values[38]==saved.Values[38],"preserve valid prices");
                            }
                            finally{System.IO.File.Delete(prices);}
                        }
                        Require(Backup.Inspect(target).Types==types.Length,"static db inspection");
                        var folder=System.IO.Directory.CreateDirectory(target+".backups");
                        try
                        {
                            string manual=System.IO.Path.Combine(folder.FullName,"auto-manual.db");
                            System.IO.File.WriteAllText(manual,"keep");
                            for(int i=0;i<8;i++)
                                System.IO.File.WriteAllText(System.IO.Path.Combine(folder.FullName,$"auto-{i:D21}-{Guid.NewGuid():N}.db"),"old");
                            string saved=Backup.SaveStatic(target,_=>{});
                            Require(Backup.Copy(saved,null,"独立 SDE 库").Types==types.Length,"SDE restore drill");
                            Require(folder.GetFiles().Length==8 && System.IO.File.ReadAllText(manual)=="keep" &&
                                Sync.ReadStatic(saved,build).Length==types.Length,"verified SDE retention and manual isolation");
                        }
                        finally
                        {
                            foreach(var copy in folder.GetFiles())copy.Delete();
                            folder.Delete();
                        }
                        var products=Appraisal.Refine(target,new(){[1230]=250,[18]=200},50,[],default);
                        Require(products.Count==3 && products[1230]==50 && products[34]==574 && products[36]==70,"refining aggregate");
                        var simulation=new Refining(5,5,5,0,1.04m,null);
                        var simulated=Appraisal.Refine(target,new(){[1230]=250},50,[],default,simulation);
                        Require(simulated[34]==578 && simulated[1230]==50,"skill yield per portion");
                        Require(simulation.Rate(50,465,25,out var ice)==72.358m && ice.Contains("冰矿") &&
                            simulation.Rate(50,1,7,out _)==65.78m && simulation.Rate(100,462,25,out _)==100,"skill groups");
                        Require(new Refining(0,0,0,0,1,0).Rate(50,462,25,out _)==47.5m,"standing");
                        var book=target+".quotes";
                        try
                        {
                            long when=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                            svc.Save(book,2,when,1,new(){[1]=new(34,true,3,400,1),[2]=new(1230,true,4,250,1)});
                            var quote=Appraisal.Calculate(types,"1230 250",book,1,2,default,target,50);
                            Require(quote.Refined==1400 && quote.Rows.Single().Sale==1000,"refining comparison");
                            var partial=Appraisal.Calculate(types,"1230 250\n18 200",book,1,2,default,target,50);
                            Require(partial.Refined==null,"missing mineral depth");
                        }
                        finally{System.IO.File.Delete(book);}
                        var routes=Operations.Read(target,true);
                        var direct=routes.Route("Jita","Amarr");
                        var safer=routes.Route("Jita","Amarr",true);
                        Require(safer.Count>=direct.Count && safer.Count(h=>!Hop.High(h.Security))<=direct.Count(h=>!Hop.High(h.Security)),"real high preference");
                        var blockedHop=direct.Skip(1).SkipLast(1).First(h=>!Hop.High(h.Security));
                        var detour=routes.Route("Jita","Amarr",false,[blockedHop.Id]);
                        Require(detour.Count>0 && detour.All(h=>h.Id!=blockedHop.Id),"real detour");
                        Console.WriteLine($"avoid={blockedHop.Id} detour={detour.Count-1}");
                        Console.WriteLine($"high jumps={safer.Count-1} nonhigh={safer.Count(h=>!Hop.High(h.Security))} shortest nonhigh={direct.Count(h=>!Hop.High(h.Security))}");
                        Console.WriteLine($"offline jumps={direct.Count-1}");
                        Require(direct.Count>1,"offline gates");
                        using var cancel=new CancellationTokenSource();
                        try{new Sync(s=>{Stage(s);if(s.Contains("星门"))cancel.Cancel();},cancel.Token).Import(args[2],target);}
                        catch(OperationCanceledException){}
                        Require(cancel.IsCancellationRequested && Sync.ReadStatic(target,build).Length==types.Length,"static rollback");
                    }
                    finally{System.IO.File.Delete(target);}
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
                        string backup=file+".backup",restored=file+".restored";
                        try
                        {
                            using var live=new Microsoft.Data.Sqlite.SqliteConnection(new Microsoft.Data.Sqlite.SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString());
                            live.Open();
                            using var setup=live.CreateCommand();
                            setup.CommandText="PRAGMA journal_mode=WAL; CREATE TABLE types(type_id);CREATE TABLE groups(group_id);INSERT INTO types VALUES(34);";
                            setup.ExecuteNonQuery();
                            var before=Backup.Inspect(file);
                            setup.CommandText="CREATE TABLE scratch(payload); INSERT INTO scratch VALUES(zeroblob(1048576)); DROP TABLE scratch;";
                            setup.ExecuteNonQuery();
                            var info=Backup.Inspect(file);
                            Require(before.Bytes>0 && info.FreeBytes>=1048576 && info.Bytes>info.FreeBytes &&
                                info.ToString().Contains("可复用空闲页"),"WAL snapshot free pages");
                            Require(Backup.Copy(file,null,info.Kind).Characters==2,"live restore drill");
                            Require(Backup.Copy(file,backup,info.Kind).Characters==2,"online backup");
                            setup.CommandText="INSERT INTO types VALUES(35)";
                            setup.ExecuteNonQuery();
                            Require(Backup.Copy(backup,restored,info.Kind).Types==1 && Backup.Inspect(file).Types==2,"restore isolation");
                            Require(Character.Read(restored).Single(c=>c.Id==2).Blueprints==2,"restored ownership");
                            bool refused=false;
                            try{Backup.Copy(file,restored,info.Kind);}catch(System.IO.IOException){refused=true;}
                            Require(refused && Backup.Inspect(restored).Types==1,"no overwrite");
                            System.IO.File.WriteAllText(backup,"invalid test file");
                            bool invalid=false;
                            try{Backup.Inspect(backup);}catch(Microsoft.Data.Sqlite.SqliteException){invalid=true;}
                            Require(invalid,"reject damaged backup");
                            setup.CommandText="DROP TABLE types; DROP TABLE groups; PRAGMA journal_mode=DELETE";
                            setup.ExecuteNonQuery();
                        }
                        finally{System.IO.File.Delete(backup);System.IO.File.Delete(restored);}
                        var chars=Character.Read(file);
                        Require(chars.Count==2 && chars[0].Assets==1 && chars[0].Blueprints==0 &&
                            chars[1].Assets==0 && chars[1].Blueprints==2,"character isolation");
                        Require(chars[0].Describe().Contains("已记录    个人资产") &&
                            chars[0].Describe().Contains("缺少    个人蓝图") && chars[1].Describe().Contains("未知"),"scope labels");
                        using(var db=new Microsoft.Data.Sqlite.SqliteConnection(new Microsoft.Data.Sqlite.SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString()))
                        {
                            db.Open();
                            using var cmd=db.CreateCommand();
                            cmd.CommandText="""
                                ALTER TABLE characters ADD COLUMN corporation_id;
                                UPDATE characters SET corporation_id=1;
                                DROP TABLE assets;
                                DROP TABLE blueprints;
                                CREATE TABLE assets(scope,item_id,type_id,quantity,location_id,location_flag,fetched_at);
                                CREATE TABLE blueprints(scope,item_id,type_id,quantity,material_efficiency,time_efficiency,runs,location_id,location_flag,fetched_at);
                                CREATE TABLE types(type_id,name,name_en);
                                CREATE TABLE my_blueprints(blueprint_type_id,material_efficiency,time_efficiency,runs,source,note);
                                INSERT INTO my_blueprints VALUES(2,8,16,2,'manual','测试'),(10,0,0,-1,'esi',NULL);
                                CREATE TABLE prices(type_id,average_price);
                                INSERT INTO prices VALUES(1,10);
                                CREATE TABLE activity_materials(blueprint_type_id,activity,material_type_id,quantity);
                                INSERT INTO activity_materials VALUES(2,'manufacturing',1,5);
                                CREATE TABLE activity_products(blueprint_type_id,activity,product_type_id,quantity,probability);
                                INSERT INTO activity_products VALUES(2,'manufacturing',3,2,NULL),
                                    (10,'manufacturing',1,2,NULL),(11,'reaction',4,3,NULL),(12,'manufacturing',6,1,NULL);
                                INSERT INTO activity_materials VALUES(10,'manufacturing',4,2),(10,'manufacturing',5,1),
                                    (11,'reaction',5,2),(12,'manufacturing',6,1);
                                INSERT INTO prices VALUES(5,2);
                                INSERT INTO types VALUES(1,'容器','Box'),(2,'蓝图','Blueprint');
                                CREATE TABLE wallet_balances(scope,cash,source,updated_at);
                                INSERT INTO wallet_balances VALUES('char:1',0,'manual',1),('corp:1',900,'manual',1);
                                CREATE TABLE asset_snapshots(scope,snapshot_date,total_value,inventory_value,production_value,orders_value,cash);
                                INSERT INTO asset_snapshots VALUES
                                  ('char:1','2025-01-01',100,0,0,0,0),('char:2','2025-01-01',200,0,0,0,0),
                                  ('char:1','2025-01-02',130,0,0,0,0),('char:2','2025-01-02',190,0,0,0,0),
                                  ('char:2','2025-01-03',990,0,0,0,0);
                                CREATE TABLE character_orders(character_id,order_id,type_id,is_buy_order,price,volume_remain,fetched_at,state,is_corporation);
                                INSERT INTO character_orders VALUES(1,1,1,1,2.5,4,1,'active',0),(1,2,1,0,4,3,1,'active',1),
                                  (2,3,1,0,10,1,1,'cancelled',0),(2,4,2,0,8,5,2,'active',0);
                                CREATE TABLE solar_systems(system_id,name,name_en,security_status);
                                INSERT INTO solar_systems VALUES(9,'吉他','Jita',0.9),(10,'中转','Via',0.1),(11,'艾玛','Amarr',1);
                                CREATE TABLE gates(origin,dest);
                                INSERT INTO solar_systems VALUES(12,'终站','Finish',0.8),(13,'边界','Border',0.45),(14,'未知','Missing',NULL),(15,'零安','Nullsec',0);
                                INSERT INTO gates VALUES(9,10),(10,9),(10,11),(9,11),(10,12),(11,13),(13,12),(9,14),(14,12),(12,15);
                                CREATE TABLE stations(station_id,name,solar_system_id);
                                INSERT INTO stations VALUES(6,'四号站',9);
                                CREATE TABLE structures(structure_id,name,solar_system_id);
                                CREATE TABLE corp_structures(structure_id,name,solar_system_id,corporation_id,state,fuel_expires,fetched_at);
                                INSERT INTO corp_structures VALUES(888,'工业站',11,1,'normal','bad',1);
                                CREATE TABLE character_profiles(character_id,auto_skills,skills);
                                INSERT INTO character_profiles VALUES(1,0,'{"3380":5,"3388":5}'),(2,1,'{"3387":1}');
                                CREATE TABLE kv(k,v);
                                INSERT INTO kv VALUES('skills:2','{"levels":{"3380":3}}');
                                CREATE TABLE blueprint_activities(blueprint_type_id,activity,time);
                                INSERT INTO blueprint_activities VALUES(2,'manufacturing',6000);
                                CREATE TABLE activity_skills(blueprint_type_id,activity,skill_type_id,level);
                                INSERT INTO activity_skills VALUES(2,'manufacturing',3380,3);
                                CREATE TABLE industry_jobs(scope,blueprint_id,activity,status);
                                INSERT INTO industry_jobs VALUES('char:1',30,'制造','active');
                                ALTER TABLE industry_jobs ADD COLUMN installer_id;
                                ALTER TABLE industry_jobs ADD COLUMN job_id;
                                ALTER TABLE industry_jobs ADD COLUMN activity_id;
                                UPDATE industry_jobs SET installer_id=2,job_id=1,activity_id=1;
                                ALTER TABLE industry_jobs ADD COLUMN blueprint_type_id;
                                ALTER TABLE industry_jobs ADD COLUMN runs;
                                ALTER TABLE industry_jobs ADD COLUMN end_date;
                                UPDATE industry_jobs SET blueprint_type_id=2,runs=3;
                                INSERT INTO industry_jobs(scope,job_id,installer_id,status) VALUES
                                  ('corp:1',1,2,'delivered'),('corp:1',2,1,'delivered'),('corp:11',3,2,'delivered');
                                INSERT INTO assets VALUES('char:1',10,1,1,11,'内',0),('char:1',11,1,1,6,'外',0),
                                    ('char:2',10,1,1,77,'仓',0),('corp:1',10,1,1,10,'循环',0);
                                INSERT INTO blueprints VALUES('char:1',30,2,-1,10,20,-1,10,'库',0),
                                    ('char:1',31,2,-2,5,4,0,10,'库',0),('char:2',30,2,-2,8,6,7,10,'库',0);
                                """;
                            cmd.ExecuteNonQuery();
                        }
                        ops=Operations.Read(file);
                        Require(ops.Corps.Single() is {Members:2,Buildings:1,Assets:1} && ops.Sites.Single().Fuel=="未知","corp isolation");
                        var nowUtc=DateTimeOffset.UtcNow;
                        Require(Building.Warning(nowUtc,nowUtc)=="已到期" && Building.Warning(nowUtc.AddDays(1),nowUtc)=="24 小时内" &&
                            Building.Warning(nowUtc.AddDays(3),nowUtc)=="3 天内" && Building.Warning(nowUtc.AddDays(7),nowUtc)=="7 天内","fuel thresholds");
                        Require(ops.Route("9","12").Count==3 && ops.Route("9","12",true).Select(h=>h.Id).SequenceEqual(new[]{9,11,13,12}) &&
                            ops.Route("9","14",true).Last().Zone=="未知" && ops.Route("12","15",true).Last().Zone=="零安" &&
                            ops.Route("9","9",true).Count==1 && !Hop.High(0.4499),"high preference and unavoidable risk");
                        var avoid=ops.Avoided("中转，Via,10；Missing");
                        Require(avoid.Count==2 && ops.Route("9","12",false,avoid).Count==4 &&
                            ops.Route("9","12",true,ops.Avoided("13")).Count==3 &&
                            ops.Route("9","12",true,ops.Avoided("10、13、14")).Count==0,"avoid both modes");
                        bool endpoint=false,unknown=false;
                        try{ops.Route("9","12",false,ops.Avoided("Jita"));}
                        catch(ArgumentException){endpoint=true;}
                        try{ops.Avoided("not-a-system");}
                        catch(ArgumentException){unknown=true;}
                        Require(endpoint && unknown,"invalid avoidance");
                        Require(ops.Route("Jita","11").Count==2 && ops.Route("11","9").Count==0 && ops.Route("吉他","9").Count==1,"directed gates");
                        finance=Finance.Read(file);
                        Require(finance.Wallets.Count==2 && finance.Wallets[0].Cash==0 && finance.Wallets[1].Cash==null,"missing wallet");
                        Require(finance.Orders.Count==2 && finance.Orders.Single(o=>o.Buy).Amount==10 &&
                            finance.Orders.Single(o=>!o.Buy).Amount==40,"personal outstanding orders");
                        Require(Finance.Change(finance.History,2).Contains("资产变化 20"),"complete dates");
                        holdings=Holding.Read(file);
                        var ownAssets=Holding.Read(file,1);
                        var secondAssets=Holding.Read(file,2);
                        Require(ownAssets.Count==2 && ownAssets.All(x=>x.Scope=="char:1" && x.Kind=="资产") &&
                            ownAssets.Single(x=>x.Id==10).Site==6 && secondAssets.Single() is {Scope:"char:2",Id:10,Site:77} &&
                            Holding.Read(file,999).Count==0,"personal asset scope and container isolation");
                        var personalView=w.HoldingsWindow(secondAssets,personal:new Character(2,"B", "",1,0,null));
                        var personalGrid=((Controls.DockPanel)personalView.Content).Children.OfType<Controls.DataGrid>().Single();
                        Require(personalGrid.Items.Count==1 && personalGrid.Items[0] is Holding {Scope:"char:2"},"personal asset view");
                        personalView.Close();
                        var firstPrints=Holding.Read(file,1,blueprints:true);
                        var secondPrints=Holding.Read(file,2,blueprints:true);
                        Require(firstPrints.Count==2 && firstPrints.All(x=>x.Scope=="char:1") &&
                            firstPrints.Single(x=>x.Id==30).Job.Contains("制造") && firstPrints.Single(x=>x.Id==31).Runs==0 &&
                            secondPrints.Single() is {Scope:"char:2",Id:30,Site:77,Runs:7,Job:"无已知占用"} &&
                            Holding.Read(file,999,blueprints:true).Count==0,"personal blueprint jobs");
                        var pilot=new Character(2,"B","",1,1,null);
                        var jobRows=IndustryJob.Read(file,2);
                        Require(jobRows.Single() is {Scope:"corp:1",Id:1,Installer:2} &&
                            IndustryJob.Read(file,1).Single(j=>j.Scope=="char:1") is {Blueprint:"蓝图",Runs:3,Installer:2} &&
                            IndustryJob.Read(file,999).Count==0,"job ownership and installer");
                        var jobsView=w.JobsWindow(w,pilot,jobRows);
                        var jobPanel=(Controls.DockPanel)jobsView.Content;
                        var jobGrid=jobPanel.Children.OfType<Controls.DataGrid>().Single();
                        Require(jobGrid.Items.Count==0,"no personal jobs");
                        jobPanel.Children.OfType<Controls.WrapPanel>().Single().Children.OfType<Controls.ComboBox>().Single().SelectedIndex=1;
                        Require(jobGrid.Items.Count==1 && jobGrid.Items[0] is IndustryJob {Scope:"corp:1"},"corporate jobs");
                        jobsView.Close();
                        var printView=w.HoldingsWindow(secondPrints,personal:pilot,blueprints:true);
                        var printGrid=((Controls.DockPanel)printView.Content).Children.OfType<Controls.DataGrid>().Single();
                        Require(printGrid.Items.Count==1 && printGrid.Items[0] is Holding {Runs:7},"personal blueprint view");
                        printView.Close();
                        bool mixedRejected=false;
                        try{w.HoldingsWindow(firstPrints,personal:pilot,blueprints:true);}
                        catch(System.IO.InvalidDataException){mixedRejected=true;}
                        Require(mixedRejected,"reject another character snapshot");
                        var original=holdings.Single(h=>h.Kind=="原图 BPO");
                        Require(original.Remaining=="无限" && original.Job.Contains("制造") &&
                            original.Place=="吉他 / 四号站 / 容器 #11 · 外 / 容器 #10 · 内 / 库","nested BPO");
                        Require(holdings.Single(h=>h.Id==31).Remaining=="0","zero BPC");
                        Require(holdings.Any(h=>h.Scope=="char:2" && h.Id==30 && h.Runs==7 &&
                            h.Job=="无已知占用" && h.Matches("#77")),"scope location");
                        Require(holdings.Any(h=>h.Owner=="军团 · X" && h.Place.Contains("循环")),"cycle");
                        var available=holdings.Single(h=>h.Scope=="char:2" && h.Id==30);
                        var expanded=Materials.Expand(file,2,1,8,1,false,available);
                        Require(expanded.Steps.Count==2 && expanded.Steps[0].Runs==2 && expanded.Steps[1].Extra==1 &&
                            expanded.Purchases.Single().Needed==7 && expanded.Cost==14 && expanded.Direct==50 &&
                            Math.Abs(expanded.Steps[1].Make!.Value-14m/6)<0.00001m,"make vs buy");
                        var deps=expanded.Dependencies(expanded.Steps[1]).ToList();
                        Require(deps.Single(x=>x.Input.Id==4).Source=="反应 · 蓝图 11" &&
                            deps.Single(x=>x.Input.Id==4).Input.Needed==6 &&
                            deps.Single(x=>x.Input.Id==5).Source=="采购","direct production dependencies");
                        var reduced=Materials.Expand(file,2,1,8,1,false,available,useStock:true);
                        Require(reduced.Steps[1].Runs==2 && reduced.Purchases.Single(m=>m.Id==1).Stock==1 &&
                            reduced.Cash==12 && reduced.Inventory==10 && reduced.Cost==22,"scope and shared inputs");
                        var charged=expanded.Reprice(4,4).Reprice(1,6);
                        Require(charged.Cost==24 && charged.Installation==10 && charged.Steps[0].Make==2 &&
                            charged.Steps[1].Make==4 && charged.Direct==50 && expanded.Cost==14,"chain fees once");
                        Require(charged.Reprice(4,0).Cost==20 && (charged with {Purchases=[new(5,"缺价",1,7,null)]}).Reprice().Cost==null,"fee reset and missing price");
                        bool cycle=false;
                        try{Materials.Expand(file,12,1,0,1,false,null);}
                        catch(InvalidOperationException ex){cycle=ex.Message.Contains("循环");}
                        Require(cycle,"recipe cycle");
                        var scoped=Materials.Read(file,2,1,8,1,false,available,true);
                        Require(scoped.Rows.Single().Stock==1 && scoped.Rows.Single().Buy==4 &&
                            Materials.Read(file,2,1,8,1,false,available).Rows.Single().Buy==5,"owner stock isolation");
                        bool blocked=false;
                        try{Materials.Read(file,2,1,5,1,false,holdings.Single(h=>h.Id==31));}
                        catch(InvalidOperationException ex){blocked=ex.Message.Contains("拷贝");}
                        Require(blocked,"exhausted copy");
                        blocked=false;
                        try{Materials.Read(file,2,1,10,1,false,original);}
                        catch(InvalidOperationException ex){blocked=ex.Message.Contains("未交付");}
                        Require(blocked,"occupied blueprint");
                        using(var db=new Microsoft.Data.Sqlite.SqliteConnection(new Microsoft.Data.Sqlite.SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString()))
                        {
                            db.Open();
                            using var cmd=db.CreateCommand();
                            cmd.CommandText="""
                                INSERT INTO activity_skills VALUES(12,'manufacturing',3380,5),(12,'manufacturing',999,2);
                                INSERT INTO blueprint_activities VALUES(10,'manufacturing',100),(12,'manufacturing',100);
                                INSERT INTO blueprints VALUES('char:2',81,10,-1,0,0,-1,6,'库',0),('char:2',82,12,-1,0,0,-1,6,'库',0);
                                INSERT INTO assets VALUES('char:2',91,4,4,77,'仓',0),('char:2',92,5,2,77,'仓',0);
                                INSERT INTO blueprints VALUES('corp:1',50,2,-1,0,0,-1,6,'库',0),
                                    ('char:2',51,2,-1,0,0,-1,6,'库',0);
                                """;
                            cmd.ExecuteNonQuery();
                        }
                        var covered=Materials.Expand(file,2,1,8,1,false,available,useStock:true);
                        Require(covered.Steps.Count==1 && covered.Purchases.All(m=>m.Buy==0) &&
                            covered.Cash==0 && covered.Cost==null && covered.Inventory==null,"skip covered reaction and preserve missing price");
                        var corp=available with {Scope="corp:1",Id=50,Me=0};
                        var second=available with {Id=51,Me=0};
                        var purchases=new Work[]{new(available,1,1),new(second with {Me=0},1,1),new(corp with {Me=0},1,1)};
                        var need=Materials.Shopping(file,purchases,1,true).Single();
                        Require(need.Needed==15 && need.Stock==2 && need.Buy==13 && need.Purchase==130,"shared stock once");
                        Require(Materials.Shopping(file,purchases,0.5m,false).Single().Buy==9,"round each job");
                        bool repeatedCopy=false;
                        try{Materials.Shopping(file,[purchases[0],purchases[0]],1,false);}
                        catch(ArgumentException){repeatedCopy=true;}
                        Require(repeatedCopy,"duplicate purchase blueprint");
                        var skillTrial=new Invention([new("目标",1,.5m)],[new(1,"材料",1,1,1)],[],"测试") {Required=[(3380,"工业",4),(3387,"量产",1)]};
                        var skillDialog=w.InventionWindow(w,skillTrial,file);
                        skillDialog.ShowInTaskbar=false;
                        skillDialog.Opacity=0;
                        skillDialog.Show();
                        var skillPanel=(System.Windows.Controls.DockPanel)skillDialog.Content;
                        var choosePilot=(System.Windows.Controls.ComboBox)((System.Windows.Controls.WrapPanel)skillPanel.Children[0]).Children[^1];
                        var requirements=(System.Windows.Controls.TextBox)skillPanel.Children[1];
                        for(int tick=0;choosePilot.Items.Count<3 && tick<200;tick++)await Task.Delay(20);
                        choosePilot.SelectedIndex=1;
                        Require(requirements.Text.Contains("未记录 1 项"),"invention unknown skill");
                        choosePilot.SelectedIndex=2;
                        Require(requirements.Text.Contains("差 1 级") && requirements.Text.Contains("未记录 0 项"),"invention pilot switch");
                        var skillResults=(System.Windows.Controls.DataGrid)skillPanel.Children[^1];
                        Require(skillResults.Items.Count==0,"no stale invention results");
                        choosePilot.SelectedIndex=0;
                        Require(skillResults.Items.Count==9,"manual invention fallback");
                        skillDialog.Close();
                        var levels=Refining.Pilots(file);
                        Require(levels["A · 1"][3380]==5 && levels["B · 2"][3380]==3,"pilot refining profiles");
                        var compared=SkillDifference.Compare(levels["A · 1"],levels["B · 2"],[]);
                        Require(compared.Single(x=>x.Id==3380).Gap==-2 && compared.Single(x=>x.Id==3387).Gap==null,"skill differences");
                        Require(SkillDifference.Compare(new(){[1]=0},new(){[1]=3},[new(1,"示例","Example","",0)]).Single()
                            is {Gap:3,Name:"示例"},"known zero level");
                        List<PilotOption> pilotChoices=[];
                        var bestPilot=Schedule.Build(file,[new(corp,1,1)],options:pilotChoices);
                        Require(pilotChoices.Count==2 && bestPilot.Single().Pilot=="A #1" &&
                            pilotChoices.Single(c=>c.Pilot=="A #1").Duration?.TotalSeconds==4080,"fastest eligible pilot");
                        pilotChoices.Clear();
                        Schedule.Build(file,[new(available,1,1)],options:pilotChoices);
                        Require(pilotChoices.Single().Pilot=="B #2","personal recommendation isolation");
                        var plan=Schedule.Build(file,[new(available,1,1),new(corp,1,1),new(second,1,1)]);
                        Require(plan[0].Finish.TotalSeconds==4963 && plan[1].Finish.TotalSeconds==4080 &&
                            plan[1].Start==TimeSpan.Zero && plan[1].Pilot=="A #1" &&
                            plan[2].Start==plan[0].Finish,"parallel skills and busy slots");
                        bool excess=false;
                        try{Schedule.Build(file,[new(available,5,1),new(available,3,1)]);}
                        catch(InvalidOperationException ex){excess=ex.Message.Contains("流程不足");}
                        Require(excess,"cumulative runs");
                        pilotChoices.Clear();
                        Require(Schedule.Build(file,[new(available with {Id=82,Type=12},1,1)],options:pilotChoices).Count==0 &&
                            pilotChoices.Single().Reason.Contains("3 → 5") && pilotChoices.Single().Reason.Contains("未记录 → 2"),"insufficient and unknown levels");
                        var entries=LibraryEntry.Read(file);
                        var manual=entries.Single(x=>x.Id==2);
                        Require(manual.Source=="手工" && manual.Me==8 && manual.Te==16 && manual.Note=="测试","legacy library");
                        manual.Check(2);
                        entries.Single(x=>x.Id==10).Check(999);
                        bool exceeded=false;
                        try{manual.Check(3);}catch(ArgumentException){exceeded=true;}
                        Require(exceeded,"manual runs guard");
                        string localPath=file+".manual.json";
                        try
                        {
                            var seed=manual with {Source="本地"};
                            var savedEntry=ManualLibrary.Change(localPath,file,null,seed).Single();
                            Require(savedEntry.Name=="蓝图" && ManualLibrary.Read(localPath).Single()==savedEntry,"save manual blueprint");
                            bool duplicate=false;
                            try{ManualLibrary.Change(localPath,file,null,seed);}catch(InvalidOperationException){duplicate=true;}
                            Require(duplicate,"manual duplicate guard");
                            var revised=ManualLibrary.Change(localPath,file,savedEntry,savedEntry with {Me=4}).Single();
                            Require(revised.Me==4 && LibraryEntry.Read(file).Single(x=>x.Id==2).Me==8,"manual edit isolated");
                            Require(ManualLibrary.Change(localPath,file,revised,null).Count==0,"manual delete");
                            System.IO.File.WriteAllText(localPath,"bad");
                            try{ManualLibrary.Change(localPath,file,null,seed);}catch(System.Text.Json.JsonException){}
                            Require(System.IO.File.ReadAllText(localPath)=="bad","manual corruption guard");
                        }
                        finally{System.IO.File.Delete(localPath);}
                        var simulation=w.MaterialWindow(w,file,null,localPath);
                        simulation.Opacity=0;
                        simulation.ShowInTaskbar=false;
                        simulation.Show();
                        var controlsLibrary=(System.Windows.Controls.WrapPanel)((System.Windows.Controls.DockPanel)simulation.Content).Children[0];
                        var picker=(System.Windows.Controls.ComboBox)controlsLibrary.Children[^1];
                        for(int wait=0;picker.Items.Count<3 && wait<200;wait++)await Task.Delay(20);
                        picker.SelectedItem=manual;
                        var typeField=(System.Windows.Controls.TextBox)controlsLibrary.Children[1];
                        Require(typeField.IsReadOnly && typeField.Text=="2" && ((System.Windows.Controls.TextBox)controlsLibrary.Children[5]).Text=="8","load manual blueprint");
                        picker.SelectedIndex=0;
                        Require(!typeField.IsReadOnly,"return to free simulation");
                        try
                        {
                            bool refreshed=false;
                            var editor=w.LibraryEditor(simulation,localPath,file,manual,(rows,selected)=>refreshed=rows.Single().Id==selected);
                            editor.ShowInTaskbar=false;
                            editor.Opacity=0;
                            editor.Show();
                            var form=(System.Windows.Controls.StackPanel)((System.Windows.Controls.ScrollViewer)editor.Content).Content;
                            var buttons=(System.Windows.Controls.WrapPanel)form.Children[^2];
                            ((System.Windows.Controls.Button)buttons.Children[0]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                            for(int wait=0;editor.IsVisible && wait<200;wait++)await Task.Delay(20);
                            Require(refreshed && !editor.IsVisible && ManualLibrary.Read(localPath).Single().Source=="本地","manual editor save");
                        }
                        finally{System.IO.File.Delete(localPath);}
                        simulation.Close();
                        var testWindow=w.ScheduleWindow(w,file,[corp,available with {Id=82,Type=12,Me=0}]);
                        testWindow.ShowInTaskbar=false;
                        testWindow.Opacity=0;
                        testWindow.Width=680;
                        testWindow.Height=460;
                        testWindow.Show();
                        var layout=(System.Windows.Controls.DockPanel)testWindow.Content;
                        var actions=(System.Windows.Controls.WrapPanel)layout.Children[1];
                        var details=(System.Windows.Controls.TextBox)layout.Children[2];
                        var jobsGridPreview=(System.Windows.Controls.DataGrid)layout.Children[3];
                        var candidatesGrid=(System.Windows.Controls.DataGrid)((System.Windows.Controls.Grid)layout.Children[4]).Children[0];
                        for(int index=0;index<2;index++)
                        {
                            jobsGridPreview.SelectedIndex=index;
                            ((System.Windows.Controls.Button)actions.Children[1]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                            for(int attempt=0;!actions.IsEnabled && attempt<200;attempt++)await Task.Delay(20);
                            testWindow.UpdateLayout();
                            Require(actions.IsEnabled && candidatesGrid.ActualHeight>=60 && details.ActualHeight>0 &&
                                candidatesGrid.Items.Count==2-index,"small recommendation layout "+candidatesGrid.ActualHeight+" "+details.Text);
                            if(index==0)
                            {
                                Require(details.Text.Contains("推荐 A #1"),"recommend button");
                                candidatesGrid.SelectedIndex=1;
                                Require(details.Text.Contains("B #2"),"select pilot detail");
                            }
                            else Require(details.Text.Contains("未记录 → 2") && !details.Text.Contains("A #1"),"refresh restricted pilot");
                        }
                        testWindow.Close();
                        var supplier=available with {Id=81,Type=10,Me=0};
                        var linked=Schedule.Build(file,[new(available,1,1),new(corp,1,1),new(supplier,3,1)],true);
                        Require(linked.Single(x=>x.Id==30).Parents=="81" && linked.Single(x=>x.Id==50).Parents=="" &&
                            linked.Single(x=>x.Id==30).Start>=linked.Single(x=>x.Id==81).Finish,"dependency order and isolation");
                        var shared=new Work[]{new(available,1,1),new(second,1,1),new(supplier,4,1)};
                        Require(original.Site==6 && available.Site==77,"resolved sites");
                        using(var siteDb=Data.Open(file))
                        using(var siteTx=siteDb.BeginTransaction(deferred:true))
                            Require(Materials.StockAt(siteTx,"char:1",6)[1]==2,"nested site stock");
                        Require(Materials.Shopping(file,shared,1,true,true,6).Single(m=>m.Id==1).Buy==2 &&
                            Materials.Shopping(file,shared,1,true,true,77).Single(m=>m.Id==1).Buy==1,"site shopping");
                        List<Transfer> moves=[];
                        var moved=Materials.Shopping(file,shared,1,true,true,6,moves).Single(m=>m.Id==1);
                        Require(moved.Planned==8 && moved.Incoming==1 && moved.Buy==1 && moved.Purchase==10 &&
                            moves.Single(m=>m.Type==1).Destination==6 && moves.All(m=>m.Owner.Contains("char:2") && m.From.EndsWith("#77")),
                            "transfer after planned supply and scope isolation");
                        var checklist=Transfer.Checklist(moves);
                        Require(checklist.Split("→ #6").Length==2 && checklist.Contains("[类型 1]") &&
                            checklist.Contains("[类型 4]") && checklist.Contains("[类型 5]"),"group same transfer route");
                        var oneMove=moves.First();
                        Require(Transfer.Trips([(6m,3)],10)==3 && Transfer.Trips([(4m,1),(6m,1)],10)==1 &&
                            Transfer.Trips([(.01m,1000000000L)],10000)==1000,"whole items and bulk freight");
                        var load=oneMove with {Quantity=1};
                        var shipping=Transfer.Checklist([load,load with {Owner="other"}],new(){[load.Type]=4},10,3);
                        var repeatedLoad=load with {Quantity=3};
                        var sizesByType=new Dictionary<int,decimal>{{load.Type,6}};
                        var partialReturn=Transfer.Checklist([repeatedLoad],sizesByType,10,2,5,3);
                        var fullReturn=Transfer.Checklist([repeatedLoad],sizesByType,10,2,5,3,true);
                        Require(partialReturn.StartsWith($"合计 {18m:N3} m³ · 3 趟 · 运费 {57m:N2} ISK") &&
                            fullReturn.StartsWith($"合计 {18m:N3} m³ · 3 趟 · 运费 {60m:N2} ISK") &&
                            Transfer.Checklist([load,load with {Owner="other"}],sizesByType,10,0,5,3)
                                .StartsWith($"合计 {12m:N3} m³ · 2 趟 · 运费 {10m:N2} ISK"),"return legs per route");
                        Require(shipping.StartsWith($"合计 {8m:N3} m³ · 2 趟 · 运费 {24m:N2} ISK") &&
                            Transfer.Checklist([load],new(),10,0).Contains("缺少体积") &&
                            Transfer.Checklist([load],new(){[load.Type]=11},10,0).Contains("单件超出"),"transfer estimate");
                        Require(Transfer.Checklist([oneMove,oneMove with {Owner="其他角色"}]).Split("→ #6").Length==3 &&
                            Transfer.Checklist([oneMove]).Split("[类型").Length==2,"split owners and selected transfers");
                        moves.Clear();
                        var local=Materials.Shopping(file,shared,1,true,true,77,moves);
                        Require(moves.Count==0 && local.All(m=>m.Incoming==0),"exclude local and foreign stock");
                        var gap=Materials.Shopping(file,shared,1,true,true).Single(m=>m.Id==1);
                        Require(gap.Needed==10 && gap.Stock==1 && gap.Planned==8 && gap.Buy==1 && gap.Purchase==10,"net shopping");
                        var isolated=Materials.Shopping(file,[new(available,1,1),new(corp,1,1),new(supplier,4,1)],1,true,true).Single(m=>m.Id==1);
                        Require(isolated.Stock==2 && isolated.Planned==4 && isolated.Buy==4,"cap planned supply by owner");
                        Require(Materials.Shopping(file,shared,1,true).Single(m=>m.Id==1).Buy==9,"gross shopping retained");
                        bool shoppingCycle=false;
                        try{Materials.Shopping(file,[new(available with {Id=82,Type=12,Me=0},1,1)],1,false,true);}
                        catch(InvalidOperationException ex){shoppingCycle=ex.Message.Contains("循环");}
                        Require(shoppingCycle,"shopping dependency cycle");
                        bool shortage=false;
                        try{Schedule.Build(file,shared,true,1,true);}
                        catch(InvalidOperationException ex){shortage=ex.Message.Contains("需求 10，产出 8，库存抵扣 1，缺少 1");}
                        Require(shortage,"shared output and stock counted once");
                        Require(Schedule.Build(file,shared,true,0.8m).Count==3,"material factor per job");
                        Require(Schedule.Build(file,[new(available,1,1),new(supplier,2,1)],true,1,true).Count==2,"stock covers shortage");
                        bool remote=false;
                        try{Schedule.Build(file,[new(available,1,1),new(supplier,2,1)],true,1,true,6);}
                        catch(InvalidOperationException ex){remote=ex.Message.Contains("缺少 1");}
                        Require(remote,"remote stock excluded");
                        bool circular=false;
                        try{Schedule.Build(file,[new(available with {Id=82,Type=12},1,1)],true);}
                        catch(InvalidOperationException ex){circular=ex.Message.Contains("循环");}
                        Require(circular,"schedule cycle");
                        var repeated=Schedule.Build(file,[new(corp,1,1),new(corp,1,1)]);
                        Require(repeated[1].Start>=repeated[0].Finish,"blueprint overlap");
                        long now=DateTimeOffset.UtcNow.ToUnixTimeSeconds();
                        svc.Save(file,1,now,1,new(){[1]=new(34,false,1,5,1)});
                        svc.Save(file,2,now,1,new(){[2]=new(34,true,5,5,1)});
                        try{new Sync(_=>{},new CancellationToken(true)).Save(file,2,now,1,new(){[2]=new(34,true,9,5,1)});}
                        catch(OperationCanceledException){}
                        Require(Data.Scan(file,[item],1,2,p,false,default).Deals.Single().Net==20,"snapshot rollback");
                        const int hub=10000002;
                        Dictionary<long,Sync.Row> snapshot=new(){[11]=new(34,true,3,5,1),[12]=new(34,false,4,5,1)};
                        svc.Save(file,hub,now,1,snapshot);
                        bool staleRejected=false,sideRejected=false;
                        try{svc.Save(file,hub,now-5,1,snapshot);}
                        catch(System.IO.InvalidDataException){staleRejected=true;}
                        snapshot[12]=snapshot[12] with {Qty=0};
                        try{svc.Save(file,hub,now,1,snapshot);}
                        catch(System.IO.InvalidDataException){sideRejected=true;}
                        using(var check=Data.Open(file))
                        using(var verify=check.CreateCommand())
                        {
                            verify.CommandText=$"SELECT count(*) FROM hub_orders JOIN hub_sync USING(region) WHERE region={hub} AND stamp={now} AND qty>0";
                            Require(staleRejected && sideRejected && (long)verify.ExecuteScalar()! == 2,"reject stale or one-sided hub refresh");
                        }
                        if(args.Length>4)
                        {
                            using var history=System.Text.Json.JsonDocument.Parse(System.IO.File.ReadAllBytes(args[4]));
                            svc.SaveHistory(file,10000043,34,history.RootElement,null);
                            var cached=Sync.CachedHistory(file,10000043,34)!;
                            Require(cached.Days.Count==history.RootElement.GetArrayLength() && Sync.CachedHistory(file,10000002,34)==null,"history isolation");
                            Console.WriteLine($"history={cached.Days.Count}");
                            using var emptyHistory=System.Text.Json.JsonDocument.Parse("[]");
                            try{svc.SaveHistory(file,10000043,34,emptyHistory.RootElement,null);}catch(System.IO.InvalidDataException){}
                            Require(Sync.CachedHistory(file,10000043,34)!.Days.Count==cached.Days.Count,"history rollback");
                        }
                        svc.Save(file,3,now,1,new(){[3]=new(34,false,5,1,1)});
                        svc.Save(file,4,now-1200,1,new(){
                            [4]=new(34,false,2,3,2),[5]=new(34,false,2,4,1),[6]=new(34,false,3,10,1),
                            [7]=new(34,true,1,8,1),[8]=new(35,false,1,100,1)});
                        var estimateList=Appraisal.Calculate([item],"Tritanium 2\n三钛合金*\t3\t其他\n34×4",file,4,2,default);
                        var material=estimateList.Rows.Single();
                        Require(material.Qty==9 && material.Purchase==20 && material.Sale==null &&
                            estimateList.Source.Contains("过期"),"depth appraisal");
                        var invalidList=Appraisal.Calculate([item],"Unknown 4\n34 1,00\n34 0\n34 1,000",file,4,2,default);
                        Require(invalidList.Rows.Count==4 && invalidList.Rows.Last().Qty==1000 &&
                            Appraisal.Total(invalidList.Rows.Select(x=>x.Purchase))==null,"unresolved appraisal");
                        var minQty=Appraisal.Calculate([item],"34 1",file,4,2,default).Rows.Single();
                        Require(minQty.Purchase==2 && minQty.Sale==5,"quote sides");
                        var depth=Depth.Read(file,34,"A",4,"B",2);
                        Require(depth.Origin.Asks.Count==2 && depth.Origin.Asks[0]==new Level(2,7,7,2,1,14) &&
                            depth.Origin.Asks[1].Amount==44 && depth.Origin.Asks[1].Average==44m/17 &&
                            depth.Destination.Bids[0].Average==5 &&
                            depth.Origin.Asks[1].Cumulative==17 && depth.Outbound==3 && depth.Return==null &&
                            depth.Origin.Timestamp.Contains("过期") && depth.Risk.Contains("5 分钟"),"depth and timing");
                        Require(Depth.Read(file,34,"A",1,"B",55).Outbound==null,"no fabricated spread");
                        foreach(long badStamp in new[]{0L,now+3600,long.MaxValue,long.MinValue})
                        {
                            svc.Save(file,55,badStamp,1,new(){[81]=new(34,true,5,5,1)});
                            var scan=Data.Scan(file,[item],1,55,p,true,default);
                            var quote=Appraisal.Calculate([item],"34 1",file,1,55,default);
                            Require(scan.Deals.Count==0 && scan.Status.Contains("时间异常") &&
                                quote.Rows.Single() is {Purchase:1,Sale:null} && quote.Source.Contains("时间异常") &&
                                Depth.Read(file,34,"A",1,"B",55).Outbound==null,"invalid market timestamps isolated");
                        }
                        var forecast=new ListingPlan(10,7,10);
                        Require(Data.Scan(file,[item],1,3,p,false,default,0,forecast).Deals.Count==0,"listing requires history");
                        var stamp=DateTime.UtcNow.ToString("yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture);
                        using var sampleHistory=System.Text.Json.JsonDocument.Parse($"[{{\"date\":\"{stamp}\",\"average\":5,\"volume\":150}}]");
                        svc.SaveHistory(file,3,34,sampleHistory.RootElement,null);
                        svc.SaveHistory(file,10000002,34,sampleHistory.RootElement,null);
                        string older=DateTime.UtcNow.AddDays(-20).ToString("yyyy-MM-dd",System.Globalization.CultureInfo.InvariantCulture);
                        using var priorDay=System.Text.Json.JsonDocument.Parse($"[{{\"date\":\"{older}\",\"average\":10,\"volume\":50}}]");
                        svc.SaveHistory(file,10000032,34,priorDay.RootElement,null);
                        var regions=Shell.CompareHistory(file,34,30);
                        Require(regions.Single(r=>r.Hub=="多迪谢").Volume==50 &&
                            Shell.CompareHistory(file,34,7).Single(r=>r.Hub=="多迪谢") is {Volume:0,Price:null},"regional sales period");
                        Require(regions.Length==5 && regions.Single(r=>r.Hub=="吉他") is {Volume:150,Price:5} &&
                            regions.Single(r=>r.Hub=="赫克") is {Volume:null,Price:null,State:"未缓存"},"regional sales cache isolation");
                        var requestedRegions=new List<int>();
                        Task<HistorySeries> SampleDownload(int region,int type)
                        {
                            requestedRegions.Add(region);
                            return Task.FromResult(Sync.CachedHistory(file,10000002,type)!);
                        }
                        int filled=await Shell.FillHistory(file,Shell.HistoryRegions(34),SampleDownload,_=>{},default);
                        Require(filled==requestedRegions.Distinct().Count() && filled>=2 &&
                            !requestedRegions.Contains(10000002) && !requestedRegions.Contains(10000032),"skip current history");
                        using(var interrupted=new CancellationTokenSource())
                        {
                            requestedRegions.Clear();
                            try{await Shell.FillHistory(file,Shell.HistoryRegions(34),SampleDownload,_=>interrupted.Cancel(),interrupted.Token);}
                            catch(OperationCanceledException){}
                            Require(requestedRegions.Count==0,"cancel batch history");
                        }
                        var requestedTypes=new List<int>();
                        (int,int) totals=default;
                        int countFilled=await Shell.FillHistory(file,[("cached",10000002,34),("new",10000002,9876543)],
                            (region,type)=>{Require(region==10000002,"batch region");requestedTypes.Add(type);return SampleDownload(region,34);},_=>{},default,(n,k)=>totals=(n,k));
                        Require(totals==(1,1) && countFilled==1 && requestedTypes.SequenceEqual(new[]{9876543}),"batch cache per product");
                        var historyWin=w.HistoryWindow(item,file);
                        historyWin.Opacity=0;
                        historyWin.ShowInTaskbar=false;
                        historyWin.Height=460;
                        historyWin.Show();
                        var historyPanel=(System.Windows.Controls.DockPanel)historyWin.Content;
                        var hubPicker=(System.Windows.Controls.ComboBox)historyPanel.Children[0];
                        var historyTable=(System.Windows.Controls.DataGrid)historyPanel.Children[2];
                        hubPicker.SelectedItem="赫克";
                        hubPicker.SelectedItem="吉他";
                        for(int wait=0;wait<100 && historyTable.Items.Count==0;wait++)await Task.Delay(20);
                        historyWin.UpdateLayout();
                        Require(hubPicker.Items.Count==5 && historyWin.Title.Contains("吉他") && historyTable.ActualHeight>80 &&
                            historyTable.Items.Count==1 && historyTable.Items[0] is MarketDay {Volume:150},"region history switch");
                        var infoPanel=(System.Windows.Controls.StackPanel)((System.Windows.Controls.ScrollViewer)historyPanel.Children[1]).Content;
                        var interval=(System.Windows.Controls.ComboBox)((System.Windows.Controls.StackPanel)infoPanel.Children[1]).Children[1];
                        var expander=infoPanel.Children.OfType<System.Windows.Controls.Expander>().Single(x=>x.Content is System.Windows.Controls.DataGrid);
                        var salesGrid=(System.Windows.Controls.DataGrid)expander.Content;
                        expander.IsExpanded=true;
                        interval.SelectedItem=90;
                        interval.SelectedItem=7;
                        for(int wait=0;wait<100 && salesGrid.Items.Count==0;wait++)await Task.Delay(20);
                        Require(salesGrid.Items.Count==5 && salesGrid.Items.Cast<RegionalSales>().Single(x=>x.Hub=="多迪谢").Volume==0,"latest comparison period");
                        salesGrid.Items.SortDescriptions.Add(new("Volume",System.ComponentModel.ListSortDirection.Descending));
                        Require(salesGrid.Items[0] is RegionalSales {Volume:>0} && salesGrid.Items[4] is RegionalSales {Volume:null},"sort regional volume");
                        historyWin.Close();
                        var estimate=Data.Scan(file,[item],1,3,p,false,default,0,forecast).Deals.Single();
                        var edge=p with {MinNet=estimate.Net,MinDensity=estimate.Density};
                        int Filtered(Limits limits)=>Data.Scan(file,[item],1,3,limits,false,default,0,forecast).Deals.Count;
                        Require(Filtered(edge)==1 && Filtered(edge with {MinNet=estimate.Net+0.01m})==0 &&
                            Filtered(edge with {MinDensity=estimate.Density+0.01m})==0 &&
                            Filtered(edge with {MinRoi=estimate.Roi*100+1})==0,"listing thresholds");
                        Require(estimate.Qty==3 && estimate.Net==10.5m && estimate.SellDays==6,"listing volume and fee");
                        Require(Data.Scan(file,[item],1,3,p,false,default).Deals.Count==0,"no instant bid");
                        using(var writer=new Microsoft.Data.Sqlite.SqliteConnection(new Microsoft.Data.Sqlite.SqliteConnectionStringBuilder{DataSource=file,Pooling=false}.ToString()))
                        {
                            writer.Open();
                            using var change=writer.CreateCommand();
                            change.CommandText=$"UPDATE history_sync SET fetched={now-3600},expires={now-1} WHERE region=3";
                            change.ExecuteNonQuery();
                            var expired=Data.Scan(file,[item],1,3,p,false,default,0,forecast);
                            Require(expired.Deals.Count==0 && expired.Status.Contains("已排除") &&
                                Data.Scan(file,[item],1,3,p,true,default,0,forecast).Deals.Count==1,"expired listing history replay only");
                            change.CommandText=$"UPDATE history_sync SET fetched={now+3600},expires={now+7200} WHERE region=3";
                            change.ExecuteNonQuery();
                            Require(Data.Scan(file,[item],1,3,p,true,default,0,forecast).Deals.Count==0,"future history excluded even in replay");
                        }
                        var today=DateOnly.FromDateTime(DateTime.UtcNow);
                        var stats=new HistorySeries([new(today,5,10),new(today.AddDays(-6),15,2),new(today.AddDays(-7),8,60)],default,default);
                        Require(stats.Summary(7,today)==(20L,4m),"weighted history");
                        var plot=new System.Windows.Controls.Canvas();
                        plot.Arrange(new System.Windows.Rect(0,0,630,114));
                        Require(stats.Plot(plot,7,today).Contains("2/7") && plot.Children.Count==4 &&
                            stats.Plot(plot,30,today).Contains("3/30") && plot.Children.Count==7 &&
                            stats.Plot(plot,7,today.AddDays(7)).Contains("无成交") && plot.Children.Count==0,"history chart gaps and reset");
                        var trend=stats.Comparison(7,today);
                        Require(trend.Contains("+150") && trend.Contains("-93") &&
                            stats.Comparison(30,today).Contains("上期无有效成交") &&
                            stats.Comparison(7,today.AddDays(7)).Contains("无有效成交"),"adjacent history periods");
                        foreach(int strategy in new[]{1,2,3,4})
                        {
                            Require(Data.Scan(file,[item],1,2,p with {MinNet=21},false,default,strategy).Deals.Count==0,"manifest filter");
                            var shipment=Data.Scan(file,[item],1,2,p,false,default,strategy);
                            Require(shipment.Deals.Single().Net==20 && shipment.Status.Contains("整单投入"),"fresh manifest");
                        }
                    }
                    finally{System.IO.File.Delete(file);}
                }
                var skillPreview=w.SkillWindow(w,new(){["A · 1"]=new(){[3380]=5,[3387]=1},["B · 2"]=new(){[3380]=3}},"A · 1");
                skillPreview.Opacity=0;
                skillPreview.ShowInTaskbar=false;
                skillPreview.Width=680;
                skillPreview.Height=460;
                skillPreview.Show();
                var skillBody=(System.Windows.Controls.DockPanel)skillPreview.Content;
                var skillBar=(System.Windows.Controls.WrapPanel)skillBody.Children[0];
                var skillGrid=(System.Windows.Controls.DataGrid)skillBody.Children[^1];
                Require(skillGrid.Items.Count==2 && skillGrid.Items[0] is SkillDifference {Gap:-2},"skill window");
                ((System.Windows.Controls.TextBox)skillBar.Children[5]).Text="3387";
                Require(skillGrid.Items.Count==1 && skillGrid.Items[0] is SkillDifference {Left:1,Right:null},"skill filter");
                ((System.Windows.Controls.ComboBox)skillBar.Children[1]).SelectedIndex=1;
                Require(skillGrid.Items.Count==0,"skill switch");
                skillPreview.Close();
                if(ops!=null)
                {
                    var routeFile=System.IO.Path.Combine(System.IO.Path.GetTempPath(),System.IO.Path.GetRandomFileName());
                    var report=w.OperationsWindow(ops,routeFile);
                    report.ShowInTaskbar=false;
                    report.Opacity=0;
                    report.Show();
                    var body=(System.Windows.Controls.DockPanel)report.Content;
                    var bar=(System.Windows.Controls.WrapPanel)body.Children[0];
                    var grid=(System.Windows.Controls.DataGrid)body.Children[^1];
                    ((System.Windows.Controls.ComboBox)bar.Children[0]).SelectedIndex=1;
                    grid.SelectedIndex=0;
                    ((System.Windows.Controls.Button)bar.Children[3]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(grid.Items.Count==2 && grid.Items[1] is Hop {Id:11},"supply route");
                    var routeBar=(System.Windows.Controls.WrapPanel)bar.Children[2];
                    ((System.Windows.Controls.ComboBox)routeBar.Children[^2]).SelectedIndex=1;
                    Require(grid.Items.Count==0,"clear stale route");
                    ((System.Windows.Controls.Button)routeBar.Children[^1]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(grid.Items.Count==2,"high preference window");
                    ((System.Windows.Controls.TextBox)routeBar.Children[3]).Text="12";
                    ((System.Windows.Controls.Button)routeBar.Children[^1]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    grid.SelectedIndex=1;
                    ((System.Windows.Controls.Button)routeBar.Children[^4]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(grid.Items.Count==3 && grid.Items.Cast<Hop>().All(h=>h.Id!=11),"avoid selected");
                    var favorites=(System.Windows.Controls.WrapPanel)bar.Children[4];
                    try
                    {
                        ((System.Windows.Controls.TextBox)routeBar.Children[5]).Text="7.25";
                        for(int i=0;i<2;i++)((System.Windows.Controls.Button)favorites.Children[1]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        var preset=SavedRoute.Read(routeFile).Single();
                        Require(preset.High && preset.Fee==7.25m && preset.Avoid=="11","persist route once");
                        ((System.Windows.Controls.ComboBox)routeBar.Children[^2]).SelectedIndex=0;
                        ((System.Windows.Controls.TextBox)routeBar.Children[3]).Text="11";
                        ((System.Windows.Controls.Button)favorites.Children[2]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        Require(grid.Items.Count==3 && grid.Items[2] is Hop {Id:12} && ((System.Windows.Controls.ComboBox)routeBar.Children[^2]).SelectedIndex==1,"restore route");
                        preset.Update(routeFile,true);
                        Require(SavedRoute.Read(routeFile).Count==0,"delete preset");
                        System.IO.File.WriteAllText(routeFile,"bad");
                        bool protectedFile=false;
                        try{preset.Update(routeFile,false);}
                        catch(System.Text.Json.JsonException){protectedFile=true;}
                        Require(protectedFile && System.IO.File.ReadAllText(routeFile)=="bad","protect malformed route file");
                    }
                    finally{System.IO.File.Delete(routeFile);}
                    ((System.Windows.Controls.Button)routeBar.Children[^3]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(grid.Items.Count==4,"reset avoidance");
                    report.Close();
                }
                if(finance!=null)
                {
                    var report=w.FinanceWindow(finance);
                    report.ShowInTaskbar=false;
                    report.Opacity=0;
                    report.Show();
                    var body=(System.Windows.Controls.DockPanel)report.Content;
                    var bar=(System.Windows.Controls.WrapPanel)body.Children[0];
                    var grid=(System.Windows.Controls.DataGrid)body.Children[^1];
                    var tab=(System.Windows.Controls.ComboBox)bar.Children[0];
                    tab.SelectedIndex=1;
                    Require(grid.Items.Count==5,"history page");
                    tab.SelectedIndex=2;
                    ((System.Windows.Controls.ComboBox)bar.Children[1]).SelectedIndex=2;
                    Require(grid.Items.Count==1 && ((Listing)grid.Items[0]).Amount==40,"filter orders");
                    report.Close();
                }
                if(holdings.Count>0)
                {
                    var inventory=w.HoldingsWindow(holdings);
                    inventory.ShowInTaskbar=false;
                    inventory.Opacity=0;
                    inventory.Show();
                    var panel=(System.Windows.Controls.DockPanel)inventory.Content;
                    var table=(System.Windows.Controls.DataGrid)panel.Children[^1];
                    Require(table.Items.Count==3,"all blueprints");
                    var filter=(System.Windows.Controls.WrapPanel)panel.Children[0];
                    ((System.Windows.Controls.ComboBox)filter.Children[0]).SelectedIndex=4;
                    Require(table.Items.Count==4,"inventory");
                    var scheduling=w.ScheduleWindow(inventory,"",[holdings.First()]);
                    scheduling.ShowInTaskbar=false;
                    scheduling.Opacity=0;
                    scheduling.Show();
                    scheduling.Close();
                    inventory.Close();
                }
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
                Stage("trade baseline");
                if (args.Length>1)
                {
                    await w.LoadData(args[1]);
                    w.UsePublicCache();
                    Require(w.ChooseLegacy()==args[1],"preserve legacy on public sync");
                    await w.LoadData(args[1]);
                    var bulk=Appraisal.Calculate([item],"34 100",args[1],10000002,10000043,default).Rows.Single();
                    Console.WriteLine($"bulk={bulk.Purchase}/{bulk.Sale}");
                    Require(bulk.Purchase>0 && bulk.Sale>0,"snapshot appraisal");
                    var books=Depth.Read(args[1],34,"吉他",10000002,"艾玛",10000043);
                    Require(books.Origin.Ask>0 && books.Destination.Bid>0 &&
                        books.Origin.Asks.Last().Cumulative==books.Origin.Asks.Sum(l=>l.Quantity),"station depth");
                    var product=w.DepthWindow(item,books,"历史快照");
                    product.ShowInTaskbar=false;
                    product.Opacity=0;
                    product.Show();
                    var bookPanel=(System.Windows.Controls.DockPanel)product.Content;
                    ((System.Windows.Controls.ComboBox)bookPanel.Children[1]).SelectedIndex=3;
                    Require(((System.Windows.Controls.DataGrid)bookPanel.Children[2]).Items.Count==books.Destination.Bids.Count,"book selector");
                    product.Close();
                    Console.WriteLine($"depth={books.Origin.Asks.Last().Cumulative} outbound={books.Outbound} return={books.Return}");
                    var route=Operations.Read(args[1]).Route("Jita","Amarr");
                    Require(route.Count>1 && route.First().Id==30000142 && route.Last().Id==30002187,"live route");
                    Console.WriteLine($"jumps={route.Count-1}");
                    Require(Materials.Summary([new(1,"A",1,2,5m),new(2,"B",1,1,null)]).Contains("无法估算总额"),"missing price");
                    var inputs=Materials.Read(args[1],681,2,10,1,false,null);
                    Require(inputs.Output==2 && inputs.Rows.Any(m=>m.Id==38 && m.Needed==155),"real recipe");
                    var calc=w.MaterialWindow(w,args[1],null);
                    calc.ShowInTaskbar=false;
                    calc.Opacity=0;
                    calc.Show();
                    calc.Close();
                    var preview=w.ChainWindow(w,sampleChain??Materials.Expand(args[1],681,2,10,1,false,null),20,3);
                    preview.ShowInTaskbar=false;
                    preview.Opacity=0;
                    preview.Width=680;
                    preview.Height=460;
                    preview.Show();
                    preview.UpdateLayout();
                    var sections=(System.Windows.Controls.Grid)((System.Windows.Controls.DockPanel)preview.Content).Children[^1];
                    foreach(System.Windows.Controls.GroupBox section in sections.Children)
                        Require(((System.Windows.Controls.DataGrid)section.Content).ActualHeight>50,"chain tables visible");
                    if(sampleChain!=null)
                    {
                        var controls=(System.Windows.Controls.WrapPanel)((System.Windows.Controls.DockPanel)preview.Content).Children[2];
                        var jobsGrid=(System.Windows.Controls.DataGrid)((System.Windows.Controls.GroupBox)sections.Children[0]).Content;
                        jobsGrid.SelectedIndex=0;
                        var toggle=(System.Windows.Controls.CheckBox)controls.Children[3];
                        var lower=(System.Windows.Controls.DataGrid)((System.Windows.Controls.GroupBox)sections.Children[1]).Content;
                        toggle.IsChecked=true;
                        toggle.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        Require(lower.Items.Count==sampleChain.Steps[0].Inputs.Count,"show inputs");
                        toggle.IsChecked=false;
                        toggle.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        Require(lower.Items.Count==sampleChain.Purchases.Count,"restore shopping");
                        ((System.Windows.Controls.TextBox)controls.Children[1]).Text="12.75";
                        ((System.Windows.Controls.Button)controls.Children[2]).RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        Require(jobsGrid.SelectedItem is ComponentCost { Fee:12.75m } && controls.ActualHeight>0,"edit fee in small window");
                    }
                    preview.Close();
                    w.Market.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    w.Width=680;w.Height=460;
                    w.SyncLabel.Text=new string('长',300);
                    await Task.Delay(180);
                    w.UpdateLayout();
                    Console.WriteLine($"layout={w.ActualWidth}x{w.ActualHeight} table={w.Table.ActualHeight} options={w.OptionsScroll.ScrollableHeight} nav={w.NavScroll.ScrollableHeight}");
                    Require(w.Table.ActualHeight>=80 && w.OptionsScroll.ScrollableHeight>0 && w.NavScroll.ScrollableHeight>0,"small market layout");
                    w.Width=1240;w.Height=780;
                    w.SyncLabel.Text="";
                    await Task.Delay(180);
                    w.UpdateLayout();
                    Console.WriteLine($"layout={w.ActualWidth}x{w.ActualHeight} table={w.Table.ActualHeight} options={w.OptionsScroll.ScrollableHeight} nav={w.NavScroll.ScrollableHeight}");
                    Require(w.Table.ActualHeight>200,"large market layout");
                    await w.Compute();
                    if (w.Status.Text.Contains("已过期")) Require(w.Table.Items.Count==0,"old quotes");
                    w.History.IsChecked=true;
                    if(w.Status.Text.Contains("已过期"))
                    {
                        w.Strategy.SelectedIndex=1;
                        await w.Compute();
                        Require(w.Table.Items.Count==0 && w.Status.Text.Contains("装货"),"no stale manifest");
                        w.Strategy.SelectedIndex=0;
                    }
                    var watch = Stopwatch.StartNew();
                    await w.Compute();
                    Console.WriteLine($"scan-ms={watch.ElapsedMilliseconds} {w.Status.Text} rows={w.Table.Items.Count}");
                    Require(w.Table.Items.Count>0,"no results");
                    var originalDeals=w.Table.Items.Cast<Deal>().ToArray();
                    void CheckRank(System.Windows.Controls.Button button,Func<Deal,decimal> key)
                    {
                        button.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                        Require(w.Table.Items.Cast<Deal>().SequenceEqual(originalDeals.OrderByDescending(key).ThenBy(x=>x.Item.Id)),"rank "+button.Content);
                    }
                    CheckRank(w.RankRoi,d=>d.Roi);
                    CheckRank(w.RankDensity,d=>d.Density);
                    CheckRank(w.RankNet,d=>d.Net);
                    w.RankReset.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(w.Table.Items.Cast<Deal>().SequenceEqual(originalDeals),"restore scan order");
                    foreach (Deal d in w.Table.Items)
                        Console.WriteLine(FormattableString.Invariant($"{d.Item.Id},{d.Qty},{d.Cost},{d.Net}"));
                    w.ListingPage.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(w.Table.Items.Count==0 && w.ListingOptions.IsVisible && !w.Strategy.IsVisible,"listing isolation");
                    await w.Compute();
                    Require(w.Status.Text.Contains("挂单估算"),"estimate view");
                    Console.WriteLine($"listing={w.Table.Items.Count}");
                    w.Market.RaiseEvent(new RoutedEventArgs(System.Windows.Controls.Button.ClickEvent));
                    Require(w.Table.Items.Count==0 && !w.ListingOptions.IsVisible,"instant isolation");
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


