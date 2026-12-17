using System.Globalization;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;

namespace Dealer;

internal record Invented(string Name,int Runs,decimal Probability)
{
    public override string ToString()=>Name;
}
internal record InventionQuote(string Decoder,decimal Chance,int Runs,decimal? Attempt,decimal? PerRun,decimal? Allocated,decimal? Whole,
    int Copies,long Surplus,decimal Attempts,int MeDelta,int TeDelta)
{
    public double? Completion {get;init;}
    public decimal? Budget {get;init;}

    public int? Attempts95 {get;init;}
    public decimal? Budget95 => Attempts95*Attempt;

    internal InventionQuote WithLimit(int limit)
    {
        if(limit is <1 or >10000)throw new ArgumentException("尝试上限须为 1 至 10000 的整数。");
        // Find the first qualifying count independently of the user's trial limit.
        int low=Copies,high=10001;
        while(low<high)
        {
            int mid=low+(high-low)/2;
            if(Probability(mid)>=.95-1e-13)high=mid;
            else low=mid+1;
        }
        return this with {Completion=Probability(limit),Budget=Attempt*limit,Attempts95=low<=10000?low:null};
    }

    double Probability(int n)
    {
        if(Copies>n)return 0;
        if(Chance==1)return 1;
        // Relative binomial weights from the mode avoid underflow at large n.
        int mode=(int)decimal.Floor((n+1)*Chance);
        double odds=(double)(Chance/(1-Chance));
        double sum=1,tail=mode>=Copies?1:0,weight=1;
        for(int i=mode;i>0;i--)
        {
            weight*=i/((n-i+1)*odds);
            sum+=weight;
            if(i-1>=Copies)tail+=weight;
        }
        weight=1;
        for(int i=mode;i<n;i++)
        {
            weight*=(n-i)*odds/(i+1);
            sum+=weight;
            if(i+1>=Copies)tail+=weight;
        }
        return tail/sum;
    }
}
internal record Invention(List<Invented> Products,List<Material> Inputs,Dictionary<int,decimal?> Prices,string Source)
{
    // Same type IDs and modifiers as app/dealer/invention.py.
    static readonly (int Id,string Name,decimal Chance,int Runs,int Me,int Te)[] Options=[
        (0,"不使用",1,0,0,0),(34201,"加速装置",1.2m,1,2,10),(34202,"获取装置",1.8m,4,-1,4),
        (34203,"放大装置",.6m,9,-2,2),(34204,"等价装置",1.5m,3,1,-2),(34205,"处理装置",1.1m,0,3,6),
        (34206,"对称装置",1,2,1,8),(34207,"优化的获取装置",1.9m,2,1,-2),(34208,"优化的放大装置",.9m,7,2,0)];

    internal List<(int Id,string Name,int Level)> Required {get;init;}=[];

    internal decimal? SkillFactor(Dictionary<int,int> levels)
    {
        // Standard T2 formula: https://wiki.eveuniversity.org/Invention
        var encryption=Required.Where(x=>x.Id is 21790 or 21791 or 23087 or 23121 or 52308 or 55025).ToArray();
        if(Required.Count!=3 || encryption.Length!=1 || Required.Any(x=>x.Id==3408 ||
            !levels.TryGetValue(x.Id,out int n) || n<x.Level || n is <0 or >5))return null;
        int method=encryption[0].Id;
        return 1m+Required.Where(x=>x.Id!=method).Sum(x=>levels[x.Id])/30m+levels[method]/40m;
    }

    internal string SkillReport(Dictionary<int,int>? levels)
    {
        if(Required.Count==0)return "配方未提供技能要求，无法判断。";
        int unknown=0,shortfall=0;
        List<string> lines=[];
        foreach(var (id,name,level) in Required)
        {
            string detail=$"{name} #{id} · 需 {level} 级";
            if(levels!=null)
            {
                if(!levels.TryGetValue(id,out int actual)){unknown++;detail+=" · 未记录";}
                else if(actual<level){shortfall++;detail+=$" · 当前 {actual}，差 {level-actual} 级";}
                else detail+=$" · 当前 {actual}，满足";
            }
            lines.Add(detail);
        }
        string summary=levels==null?"配方技能要求":shortfall+unknown==0?"缓存技能满足要求":$"等级不足 {shortfall} 项 · 未记录 {unknown} 项";
        return summary+Environment.NewLine+string.Join(Environment.NewLine,lines);
    }

    internal List<InventionQuote> Compare(Invented product,int target,decimal extra,decimal skill)
    {
        if(target<1 || extra<0 || skill<=0 || product.Probability is <=0 or >1 || product.Runs<1)
            throw new ArgumentException("请检查目标流程、倍率、费用及配方概率。");
        decimal? baseCost=Appraisal.Total(Inputs.Select(x=>x.Value))+extra;
        List<InventionQuote> rows=[];
        foreach(var option in Options)
        {
            decimal chance=Math.Min(1m,product.Probability*skill*option.Chance);
            if(chance==0)throw new ArgumentException("成功率过低。");
            int runs=checked(product.Runs+option.Runs);
            decimal? attempt=baseCost+(option.Id==0?0m:Prices.GetValueOrDefault(option.Id));
            decimal? success=attempt/chance;
            int copies=1+(target-1)/runs;
            rows.Add(new(option.Name,chance,runs,attempt,success/runs,success*target/runs,success*copies,
                copies,(long)copies*runs-target,copies/chance,option.Me,option.Te));
        }
        return rows;
    }

    internal static Invention Read(string file,int id,string? priceFile=null)
    {
        using var db=Data.Open(file);
        using var tx=db.BeginTransaction(deferred:true);
        using var cmd=db.CreateCommand();
        cmd.Transaction=tx;
        cmd.Parameters.AddWithValue("$id",id);
        cmd.CommandText="""
            SELECT p.product_type_id,coalesce(t.name,t.name_en,'蓝图'),p.quantity,p.probability
            FROM activity_products p LEFT JOIN types t ON t.type_id=p.product_type_id
            WHERE p.blueprint_type_id=$id AND p.activity='invention' ORDER BY p.product_type_id
            """;
        List<Invented> products=[];
        using(var r=cmd.ExecuteReader())
            while(r.Read())products.Add(new($"{r[1]} #{r[0]}",r.GetInt32(2),r.IsDBNull(3)?0:(decimal)r.GetDouble(3)));
        if(products.Count==0)throw new ArgumentException("未找到发明产物，请输入发明来源蓝图 ID。");
        bool independent=file==Sync.StaticFile || priceFile!=null;
        var cache=independent?PublicPrices.Read(priceFile??Sync.PriceFile):null;
        cmd.CommandText="""
            SELECT m.material_type_id,coalesce(t.name,t.name_en,cast(m.material_type_id as text)),m.quantity
            FROM activity_materials m LEFT JOIN types t ON t.type_id=m.material_type_id
            WHERE m.blueprint_type_id=$id AND m.activity='invention'
            """;
        List<Material> inputs=[];
        using(var r=cmd.ExecuteReader())
            while(r.Read())inputs.Add(new(r.GetInt32(0),r.GetString(1),r.GetInt64(2),r.GetInt64(2),null));
        if(inputs.Count==0 || inputs.Any(x=>x.Needed<=0))throw new ArgumentException("发明材料记录不完整。");
        cmd.CommandText="""
            SELECT s.skill_type_id,coalesce(t.name,t.name_en,'技能'),s.level
            FROM activity_skills s LEFT JOIN types t ON t.type_id=s.skill_type_id
            WHERE s.blueprint_type_id=$id AND s.activity='invention' ORDER BY s.skill_type_id
            """;
        List<(int,string,int)> required=[];
        using(var r=cmd.ExecuteReader())
            while(r.Read())required.Add((r.GetInt32(0),r.GetString(1),r.GetInt32(2)));
        cmd.Parameters.Clear();
        cmd.CommandText="SELECT coalesce(average_price,0) FROM prices WHERE type_id=$type";
        var key=cmd.Parameters.AddWithValue("$type",0);
        Dictionary<int,decimal?> prices=[];
        foreach(int type in inputs.Select(x=>x.Id).Concat(Options.Select(x=>x.Id)).Where(x=>x>0).Distinct())
        {
            key.Value=type;
            decimal? value=independent?cache?.Values.GetValueOrDefault(type):Convert.ToDecimal(cmd.ExecuteScalar());
            prices[type]=value>0?value:null;
        }
        return new(products,inputs.Select(x=>x with {Reference=prices[x.Id]}).ToList(),prices,
            independent?cache?.Note??"全服均价未同步":"旧库缓存均价"){Required=required};
    }
}

public partial class Shell
{
    internal Window InventionWindow(Window owner,Invention data,string? legacy=null)
    {
        var panel=new DockPanel{Margin=new Thickness(12)};
        var win=new Window{Owner=owner,Title="发明模拟 · 解码器对比",Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(1050,SystemParameters.WorkArea.Width),Height=Math.Min(580,SystemParameters.WorkArea.Height)};
        var bar=new WrapPanel();
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        var product=new ComboBox{ItemsSource=data.Products,SelectedIndex=0,Width=250,Margin=new Thickness(4)};
        bar.Children.Add(product);
        TextBox Field(string label,string value)
        {
            bar.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var box=new TextBox{Text=value,Width=95,Margin=new Thickness(4),Padding=new Thickness(4)};
            bar.Children.Add(box);
            return box;
        }
        var runs=Field("目标流程","1");
        var skill=Field("手填倍率","1");
        var extra=Field("每次拷贝及安装费 ISK","0");
        var limit=Field("尝试上限","10");
        limit.ToolTip="1 至 10000 次，假设每次独立且成功率不变";
        var pilot=new ComboBox{Width=220,Margin=new Thickness(4)};
        pilot.Items.Add("查看技能要求");
        pilot.SelectedIndex=0;
        var automatic=new CheckBox{Content="角色倍率",IsEnabled=false,Foreground=Foreground,VerticalAlignment=VerticalAlignment.Center};
        bar.Children.Add(automatic);
        bar.Children.Add(pilot);
        var requirements=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,MaxHeight=95,
            VerticalScrollBarVisibility=ScrollBarVisibility.Auto,Background=Table.Background,Foreground=Table.Foreground,
            Padding=new Thickness(5),Text=data.SkillReport(null)};
        DockPanel.SetDock(requirements,Dock.Top);
        panel.Children.Add(requirements);
        Dictionary<string,Dictionary<int,int>> profiles=[];
        if(legacy!=null)win.Loaded+=async (_,_)=>{
            try
            {
                profiles=await Task.Run(()=>Refining.Pilots(legacy));
                if(!win.IsVisible)return;
                foreach(var name in profiles.Keys)pilot.Items.Add(name);
                if(profiles.Count==0)requirements.Text="旧库暂无角色。"+Environment.NewLine+data.SkillReport(null);
            }
            catch(Exception ex){requirements.Text="角色技能读取失败 · "+ex.Message+Environment.NewLine+data.SkillReport(null);}
        };
        var note=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,8,0,8)};
        DockPanel.SetDock(note,Dock.Top);
        panel.Children.Add(note);
        var grid=new DataGrid{IsReadOnly=true,AutoGenerateColumns=false,Background=Table.Background,Foreground=Table.Foreground,
            RowBackground=Table.RowBackground,AlternatingRowBackground=Table.AlternatingRowBackground,RowHeight=Table.RowHeight,
            HeadersVisibility=DataGridHeadersVisibility.Column,ColumnHeaderStyle=(Style)FindResource(typeof(System.Windows.Controls.Primitives.DataGridColumnHeader))};
        foreach(var (label,key,width,format) in new[]{("解码器","Decoder",158,""),("成功率","Chance",100,"P2"),("每张流程","Runs",95,"N0"),
            ("达标概率","Completion",110,"P2"),("预算上限 ISK","Budget",150,"N2"),
            ("95% 所需次数","Attempts95",130,"N0"),("95% 预算 ISK","Budget95",155,"N2"),
            ("单次成本","Attempt",135,"N2"),("每流程期望","PerRun",145,"N2"),("目标分摊","Allocated",145,"N2"),("整张期望总额","Whole",165,"N2")})
            grid.Columns.Add(new DataGridTextColumn{Header=label,Width=width,Binding=new Binding(key){TargetNullValue=key=="Attempts95"?">10,000":key=="Budget95"?"—":"缺价",StringFormat=format}});
        var details=new TextBlock{TextWrapping=TextWrapping.Wrap,Margin=new Thickness(0,6,0,0)};
        DockPanel.SetDock(details,Dock.Bottom);
        panel.Children.Add(details);
        grid.SelectionMode=DataGridSelectionMode.Single;
        grid.SelectionChanged+=(_,_)=>{
            details.Text=grid.SelectedItem is InventionQuote row
                ?$"{row.Decoder} · 需成功 {row.Copies:N0} 张 · 剩余 {row.Surplus:N0} 流程 · 期望尝试 {row.Attempts:N2} 次 · 解码器修正 ME {row.MeDelta:+0;-0;0} / TE {row.TeDelta:+0;-0;0}"
                :"";
        };
        panel.Children.Add(grid);
        void Refresh()
        {
            grid.ItemsSource=null;
            try
            {
                bool usePilot=automatic.IsChecked==true;
                skill.IsEnabled=!usePilot;
                decimal multiplier=1;
                if(usePilot)
                {
                    var levels=profiles[(string)pilot.SelectedItem];
                    if(data.SkillFactor(levels) is not decimal computed)
                        throw new ArgumentException("技能不足、记录不全或配方不受支持。取消角色倍率可手动模拟。");
                    multiplier=computed;
                }
                if(product.SelectedItem is not Invented selected || !int.TryParse(runs.Text,out var n) ||
                    (!usePilot && !decimal.TryParse(skill.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out multiplier)) ||
                    !decimal.TryParse(extra.Text,NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var cost))
                    throw new ArgumentException("请检查流程、倍率和费用，小数使用英文句点。");
                if(!int.TryParse(limit.Text,out int attempts))throw new ArgumentException("请填写整数尝试上限。");
                var rows=data.Compare(selected,n,cost,multiplier).Select(row=>row.WithLimit(attempts));
                grid.ItemsSource=rows.OrderBy(x=>x.Whole??decimal.MaxValue).ToList();
                grid.SelectedIndex=0;
                note.Text=$"{data.Source} · {(usePilot?"角色":"手填")}倍率 {multiplier:0.######} · 单次材料："+string.Join("、",data.Inputs.Select(x=>$"{x.Name} × {x.Needed}"+(x.Reference==null?"（缺价）":"")))+
                    "\n达标概率按独立尝试计算，预算按用满上限估算。95% 列独立反推所需最少次数，超万次或缺价时不报预算。费用默认 0，请补填。未计后续制造。";
            }
            catch(Exception ex){note.Text=ex.Message;}
        }
        pilot.SelectionChanged+=(_,_)=>{
            var levels=pilot.SelectedItem is string key?profiles.GetValueOrDefault(key):null;
            requirements.Text=data.SkillReport(levels);
            requirements.ScrollToHome();
            automatic.IsEnabled=levels!=null;
            automatic.IsChecked=automatic.IsEnabled;
            Refresh();
        };
        automatic.Click+=(_,_)=>Refresh();
        product.SelectionChanged+=(_,_)=>Refresh();
        foreach(var box in new[]{runs,skill,extra,limit})box.TextChanged+=(_,_)=>Refresh();
        Refresh();
        return win;
    }
}
