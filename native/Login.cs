using Microsoft.IdentityModel.JsonWebTokens;
using Microsoft.IdentityModel.Tokens;
using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;

namespace Dealer;

internal record LoginIdentity(long Id,string Name,DateTime Expiry,string[] Scopes)
{
    internal string[] Requested {get;init;}=[];
    internal string Summary()
    {
        var lines=Character.Permissions.Where(p=>Requested.Contains(p.Scope) || Scopes.Contains(p.Scope))
            .Select(p=>$"{(Scopes.Contains(p.Scope)?"已返回":"未返回")} · {p.Label} · {p.Scope}");
        var extra=Scopes.Except(Character.Permissions.Select(p=>p.Scope)).Select(s=>"已返回 · "+s);
        var hint=Expiry<=DateTime.UtcNow?"已到期，请重新登录核对权限。":"记录仅反映验证当时的权限。";
        return $"{hint}\n到期时间 {Expiry.ToLocalTime():yyyy-MM-dd HH:mm:ss}\n"+string.Join("\n",lines.Concat(extra));
    }
    public override string ToString() => $"{Name}  ·  {Id}";
}

internal static class Login
{
    public const string Callback="http://localhost:8420/callback/";
    internal const string AuthorizedApps="https://developers.eveonline.com/authorized-apps";

    internal static void CheckActive(DateTime? expiry,CancellationToken cancel)
    {
        cancel.ThrowIfCancellationRequested();
        if(expiry<=DateTime.UtcNow)throw new System.IO.InvalidDataException("授权已到期，请重新登录。");
    }

    internal static string AuthorizationCode(System.Collections.Specialized.NameValueCollection query)
    {
        if(query["error"]=="access_denied")throw new System.IO.InvalidDataException("已拒绝授权，未更新本地记录。");
        if(query.GetValues("error")!=null || query.GetValues("code") is not [var code] || string.IsNullOrWhiteSpace(code))
            throw new System.IO.InvalidDataException("授权未完成，请重新登录。");
        return code;
    }

    static readonly HttpClient Http=new(new HttpClientHandler{AllowAutoRedirect=false}){Timeout=TimeSpan.FromSeconds(25)};
    internal static Uri Endpoint(string url)
    {
        var uri=new Uri(url);
        if(uri.Scheme!="https" || uri.Host!="login.eveonline.com" || !uri.IsDefaultPort || uri.UserInfo!="")
            throw new InvalidOperationException("登录服务地址无效");
        return uri;
    }

    internal static async Task<LoginIdentity> Verify(string token,string client,IEnumerable<SecurityKey> keys)
    {
        var validation=await new JsonWebTokenHandler().ValidateTokenAsync(token,new TokenValidationParameters{
            IssuerSigningKeys=keys,ValidAlgorithms=[SecurityAlgorithms.RsaSha256],
            ValidIssuers=["https://login.eveonline.com/","login.eveonline.com"],
            AudienceValidator=(aud,_,_)=>aud.Contains(client)&&aud.Contains("EVE Online"),
            ValidateIssuerSigningKey=true,ValidateLifetime=true,RequireExpirationTime=true,ClockSkew=TimeSpan.Zero
        });
        if(validation.Exception is SecurityTokenExpiredException)
            throw new System.IO.InvalidDataException("授权已到期，请重新登录。");
        if(!validation.IsValid || validation.SecurityToken is not JsonWebToken jwt ||
           jwt.Subject?.Split(':') is not ["CHARACTER","EVE",var raw] ||
           !long.TryParse(raw,out var id)||id<=0)
            throw new InvalidOperationException("身份校验失败");
        return new(id,jwt.GetPayloadValue<string>("name"),jwt.ValidTo,
            jwt.Claims.Where(c=>c.Type=="scp").Select(c=>c.Value).Distinct().ToArray());
    }

    internal static Task<LoginIdentity> Authorize(string client,string[] scopes,CancellationToken cancel) =>
        Authorize(client,scopes,cancel,(identity,_)=>Task.FromResult(identity));

    internal static Task<(PersonalSnapshot<T> Data,DateTime Expiry)> FetchInventory<T>(string client,long? expected,
        Action<string> report,CancellationToken cancel) where T:PersonalRow =>
        Authorize(client,[PersonalSnapshot<T>.Scope],cancel,async (identity,token)=>
            (await PersonalSnapshot<T>.Download(identity,token,expected,Http,report,cancel),identity.Expiry));

    static async Task<T> Authorize<T>(string client,string[] scopes,CancellationToken cancel,
        Func<LoginIdentity,string,Task<T>> use)
    {
        if(client.Length!=32 || !client.All(char.IsAsciiHexDigit)) throw new ArgumentException("请填写 32 位 Client ID");
        using var discovery=JsonDocument.Parse(await Http.GetStringAsync(
            "https://login.eveonline.com/.well-known/oauth-authorization-server",cancel));
        Uri Url(string field)=>Endpoint(discovery.RootElement.GetProperty(field).GetString()!);
        string verifier=Base64UrlEncoder.Encode(RandomNumberGenerator.GetBytes(48));
        string challenge=Base64UrlEncoder.Encode(SHA256.HashData(Encoding.ASCII.GetBytes(verifier)));
        string state=Base64UrlEncoder.Encode(RandomNumberGenerator.GetBytes(32));
        using var query=new FormUrlEncodedContent(new Dictionary<string,string>{
            ["response_type"]="code",["redirect_uri"]=Callback,["client_id"]=client,["scope"]=string.Join(' ',scopes),
            ["state"]=state,["code_challenge"]=challenge,["code_challenge_method"]="S256"
        });
        using var server=new HttpListener();
        server.Prefixes.Add(Callback);
        server.Start();
        Process.Start(new ProcessStartInfo(Url("authorization_endpoint")+"?"+await query.ReadAsStringAsync(cancel)){UseShellExecute=true});
        string code;
        while(true)
        {
            var ctx=await server.GetContextAsync().WaitAsync(cancel);
            var req=ctx.Request;
            using var reply=ctx.Response;
            reply.Headers["Cache-Control"]="no-store";
            if(!req.IsLocal || !IPAddress.IsLoopback(req.RemoteEndPoint.Address) || req.HttpMethod!="GET" ||
                req.Url?.AbsolutePath!="/callback/" || req.QueryString["state"]!=state)
            {reply.StatusCode=400;continue;}
            var response=req.QueryString;
            reply.ContentType="text/plain; charset=utf-8";
            reply.Close(Encoding.UTF8.GetBytes("已收到响应，请返回 EVE 工具集查看结果。"),false);
            code=AuthorizationCode(response);
            break;
        }
        server.Stop();
        cancel.ThrowIfCancellationRequested();
        using var body=new FormUrlEncodedContent(new Dictionary<string,string>{
            ["client_id"]=client,["code"]=code,["code_verifier"]=verifier,["grant_type"]="authorization_code"
        });
        using var res=await Http.PostAsync(Url("token_endpoint"),body,cancel);
        if(res.StatusCode is HttpStatusCode.Unauthorized or HttpStatusCode.Forbidden or HttpStatusCode.BadRequest)
            throw new System.IO.InvalidDataException("授权码无效或已过期，请核对应用登记并重新登录。");
        res.EnsureSuccessStatusCode();
        using var result=JsonDocument.Parse(await res.Content.ReadAsStringAsync(cancel));
        var keys=new JsonWebKeySet(await Http.GetStringAsync(Url("jwks_uri"),cancel));
        var token=result.RootElement.GetProperty("access_token").GetString()!;
        var identity=await Verify(token,client,keys.GetSigningKeys());
        CheckActive(identity.Expiry,cancel);
        return await use(identity with {Requested=scopes.ToArray()},token);
    }
}

public partial class Shell
{
    readonly Dictionary<long,LoginIdentity> identities=[];
    void LoginWindow(object sender,RoutedEventArgs e)=>BuildLoginWindow(identities).ShowDialog();

    internal Window BuildLoginWindow(Dictionary<long,LoginIdentity> identities)
    {
        var panel=new StackPanel{Margin=new Thickness(22)};
        var win=new Window{Owner=this,Title="EVE 身份验证 · PKCE",Width=600,Height=620,
            WindowStartupLocation=WindowStartupLocation.CenterOwner,Background=Background,Foreground=Foreground,
            Content=new ScrollViewer{Content=panel,VerticalScrollBarVisibility=ScrollBarVisibility.Auto}};
        TextBlock Label(string text)
        {
            var t=new TextBlock{Text=text,TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,8,0,6)};
            panel.Children.Add(t);
            return t;
        }
        Label("自定义应用 Client ID   ·   无需填写 Client Secret");
        var client=new TextBox{Padding=new Thickness(6),MaxLength=32};
        panel.Children.Add(client);
        Label("请在自定义应用登记以下回调地址。旧版 HTTPS 配置保持原样。");
        panel.Children.Add(new TextBox{Text=Login.Callback,IsReadOnly=true,Padding=new Thickness(6)});
        Label("选择需要核对的权限。当前只验证身份，不下载私人数据。");
        var options=new WrapPanel();
        void SelectScopes(params string[] scopes)
        {
            foreach(CheckBox box in options.Children)box.IsChecked=scopes.Contains((string)box.Tag);
        }
        Label("按模块选择会替换当前勾选。可继续手动调整，切换角色记录时清空。");
        var presets=new WrapPanel();
        panel.Children.Add(presets);
        void Preset(string label,params string[] scopes)
        {
            var button=new Button{Content=label,Margin=new Thickness(3)};
            button.Click+=(_,_)=>SelectScopes(scopes);
            presets.Children.Add(button);
        }
        Preset("个人库存",PersonalAssets.Scope);
        Preset("蓝图与资产",PersonalAssets.Scope,PersonalBlueprints.Scope);
        Preset("工业任务",PersonalJobs.Scope);
        Preset("个人交易","esi-markets.read_character_orders.v1","esi-wallet.read_character_wallet.v1");
        Preset("清空");
        panel.Children.Add(options);
        foreach(var (name,scope) in Character.Permissions)
            options.Children.Add(new CheckBox{Content=name,Tag=scope,Foreground=Foreground,Margin=new Thickness(5),IsChecked=false});
        var start=new Button{Content="打开 EVE 登录",Padding=new Thickness(12,7,12,7),Margin=new Thickness(0,12,0,0)};
        panel.Children.Add(start);
        var status=Label("本次运行已验证的角色 · 关闭程序后清空");
        var list=new ComboBox{ItemsSource=identities.Values.ToList()};
        panel.Children.Add(list);
        var forget=new Button{Content="移除此角色的本次验证记录",IsEnabled=false};
        panel.Children.Add(forget);
        var info=Label("");
        var manage=new Button{Content="前往 EVE 官网管理授权"};
        panel.Children.Add(manage);
        Label("移除本机记录不会删除快照或撤销授权。需要撤销时，请在官网核对账号和应用后操作。");
        manage.Click+=(_,_)=>{
            try{Process.Start(new ProcessStartInfo(Login.AuthorizedApps){UseShellExecute=true});}
            catch(Exception){status.Text="请用浏览器访问 "+Login.AuthorizedApps;}
        };
        var expiry=new System.Windows.Threading.DispatcherTimer();
        void UpdateInfo()
        {
            expiry.Stop();
            var who=list.SelectedItem as LoginIdentity;
            info.Text=who?.Summary()??"";
            if(who==null)return;
            var remaining=who.Expiry-DateTime.UtcNow;
            if(remaining>TimeSpan.Zero)
            {
                expiry.Interval=TimeSpan.FromSeconds(Math.Clamp(Math.Ceiling(remaining.TotalSeconds),1,3600));
                expiry.Start();
            }
        }
        expiry.Tick+=(_,_)=>UpdateInfo();
        list.SelectionChanged+=(_,_)=>{
            SelectScopes();
            UpdateInfo();
            forget.IsEnabled=list.SelectedItem!=null;
        };
        forget.Click+=(_,_)=>{
            if(list.SelectedItem is not LoginIdentity who)return;
            identities.Remove(who.Id);
            list.ItemsSource=identities.Values.ToList();
            list.SelectedIndex=identities.Count>0?0:-1;
            status.Text="已移除本次验证记录，未撤销 EVE 端授权。";
        };
        list.SelectedIndex=0;
        CancellationTokenSource? pending=null;
        win.Closed+=(_,_)=>{expiry.Stop();pending?.Cancel();};
        start.Click+=async (_,_)=>{
            if(pending!=null){pending.Cancel();return;}
            using var timeout=pending=new(TimeSpan.FromMinutes(3));
            client.IsEnabled=presets.IsEnabled=options.IsEnabled=list.IsEnabled=forget.IsEnabled=false;
            start.Content="取消登录";
            status.Text="等待浏览器授权，3 分钟后超时";
            try
            {
                var scopes=options.Children.Cast<CheckBox>().Where(c=>c.IsChecked==true).Select(c=>(string)c.Tag).ToArray();
                if(scopes.Length==0){status.Text="请至少选择一项权限";return;}
                var identity=await Login.Authorize(client.Text.Trim(),scopes,timeout.Token);
                Login.CheckActive(identity.Expiry,timeout.Token);
                identities[identity.Id]=identity;
                list.ItemsSource=identities.Values.ToList();
                list.SelectedItem=identity;
                SelectScopes();
                status.Text=identity.Requested.Except(identity.Scopes).Any()
                    ?"身份已验证 · 部分申请权限未返回，请查看角色记录"
                    :"身份已验证 · 仅保留本次运行的角色资料";
            }
            catch(OperationCanceledException){status.Text="登录取消或超时";}
            catch(System.IO.InvalidDataException ex){status.Text=ex.Message;}
            catch(HttpListenerException){status.Text="无法启动本地回调，请检查 8420 端口及系统监听权限。";}
            catch(ArgumentException){status.Text="请检查 Client ID，应为 32 位十六进制。";}
            catch(HttpRequestException){status.Text="登录服务请求失败，请检查网络和应用登记。";}
            catch(Exception){status.Text="授权未完成或身份验证失败，未添加角色。";}
            finally
            {
                pending=null;
                client.IsEnabled=presets.IsEnabled=options.IsEnabled=list.IsEnabled=true;
                forget.IsEnabled=list.SelectedItem!=null;
                start.Content="打开 EVE 登录";
            }
        };
        return win;
    }
}
