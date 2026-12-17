using System.Globalization;
using System.Windows;
using System.Windows.Controls;

namespace Dealer;

internal record ResearchFees(decimal Eiv,decimal Factor,decimal Scc,decimal Tax,decimal Alpha)
{
    internal decimal Cost(long baseSeconds,decimal index)
    {
        if(Eiv<=0 || baseSeconds<0 || Factor is <0 or >1 || index is <0 or >100 ||
            Scc is <0 or >100 || Tax is <0 or >100 || Alpha is <0 or >100)
            throw new ArgumentException("EIV 须为正数，费用倍率为 0–1，百分比为 0–100。");
        decimal basis=Eiv*.02m*baseSeconds/105;
        return basis*(index*Factor+Scc+Tax+Alpha)/100;
    }
}

internal record Research(long Me,long Te)
{
    static readonly int[] Cumulative=[0,105,250,595,1414,3360,8000,19000,45255,107700,256000];

    internal static Research Read(string file,int id)
    {
        using var db=Data.Open(file);
        using var cmd=db.CreateCommand();
        cmd.CommandText="SELECT activity,time FROM blueprint_activities WHERE blueprint_type_id=$id";
        cmd.Parameters.AddWithValue("$id",id);
        using var r=cmd.ExecuteReader();
        long me=0,te=0;
        while(r.Read())
        {
            if(r.IsDBNull(1))continue;
            switch(r.GetString(0))
            {
                case "research_material":case "researchMaterial":me=r.GetInt64(1);break;
                case "research_time":case "researchTime":te=r.GetInt64(1);break;
            }
        }
        if(me<=0 && te<=0)throw new ArgumentException("该蓝图没有研究工时，请核对类型 ID 和 SDE。");
        return new(me,te);
    }

    internal static long[] Times(long basis,int start,int end,decimal factor)
    {
        if(start<0 || end>10 || end<start || factor is <=0 or >10)
            throw new ArgumentException("目标不得低于当前等级，时间倍率须大于 0 且不超过 10。");
        if(basis<=0 && start!=end)throw new ArgumentException("缺少该项研究工时。");
        decimal At(int level)=>decimal.Round((decimal)basis*Cumulative[level]/105);
        return Enumerable.Range(start+1,end-start).Select(i=>Math.Max(1,checked((long)decimal.Round((At(i)-At(i-1))*factor)))).ToArray();
    }
}

public partial class Shell
{
    internal Window ResearchWindow(Window owner,int id,Research data,int me,int te)
    {
        var panel=new DockPanel{Margin=new Thickness(14)};
        var win=new Window{Owner=owner,Title=$"蓝图研究模拟 · #{id}",Content=panel,Background=Background,Foreground=Foreground,
            FontFamily=FontFamily,FontSize=14,WindowStartupLocation=WindowStartupLocation.CenterOwner,
            Width=Math.Min(710,SystemParameters.WorkArea.Width),Height=Math.Min(550,SystemParameters.WorkArea.Height)};
        var bar=new WrapPanel();
        DockPanel.SetDock(bar,Dock.Top);
        panel.Children.Add(bar);
        ComboBox Level(string label,int step,int value)
        {
            bar.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var box=new ComboBox{ItemsSource=Enumerable.Range(0,11).Select(x=>x*step).ToArray(),Width=65,Margin=new Thickness(5)};
            box.SelectedItem=value;
            bar.Children.Add(box);
            return box;
        }
        var a=Level("当前 ME",1,me);
        var b=Level("目标 ME",1,10);
        var c=Level("当前 TE",2,te);
        var d=Level("目标 TE",2,20);
        bar.Children.Add(new TextBlock{Text="综合时间倍率",VerticalAlignment=VerticalAlignment.Center});
        var factor=new TextBox{Text="1",Width=80,Padding=new Thickness(4),Margin=new Thickness(5)};
        bar.Children.Add(factor);
        TextBox Parameter(string label,string value="")
        {
            bar.Children.Add(new TextBlock{Text=label,VerticalAlignment=VerticalAlignment.Center});
            var field=new TextBox{Width=value=="" && label.StartsWith("EIV")?125:68,Text=value,Padding=new Thickness(4),Margin=new Thickness(5)};
            bar.Children.Add(field);
            return field;
        }
        var eiv=Parameter("EIV（ISK）");
        var meIndex=Parameter("ME 指数 %");
        var teIndex=Parameter("TE 指数 %");
        var discount=Parameter("费用倍率","1");
        var scc=Parameter("SCC %","4");
        var tax=Parameter("设施税 %","0");
        var alpha=Parameter("Alpha %","0");
        var report=new TextBox{IsReadOnly=true,TextWrapping=TextWrapping.Wrap,VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
            Background=Table.Background,Foreground=Table.Foreground,Padding=new Thickness(10)};
        panel.Children.Add(report);
        void Refresh()
        {
            try
            {
                if(!decimal.TryParse(factor.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var f))
                    throw new ArgumentException("请输入时间倍率，例如 0.85。");
                var lines=new List<string>();
                static decimal Parse(TextBox box)
                {
                    if(!decimal.TryParse(box.Text.Trim(),NumberStyles.AllowDecimalPoint,CultureInfo.InvariantCulture,out var n))
                        throw new ArgumentException("请核对费用参数，小数请使用英文句点。");
                    return n;
                }
                ResearchFees? fees=string.IsNullOrWhiteSpace(eiv.Text)?null:
                    new(Parse(eiv),Parse(discount),Parse(scc),Parse(tax),Parse(alpha));
                decimal? total=0;
                string Price(decimal? amount)=>amount is decimal value?$"{value:N2} ISK":"未估算";
                long Sum(string label,long basis,int step,int start,int end,TextBox index)
                {
                    var times=Research.Times(basis,start,end,f);
                    decimal?[] costs=new decimal?[times.Length];
                    if(times.Length>0 && fees!=null && !string.IsNullOrWhiteSpace(index.Text))
                    {
                        decimal rate=Parse(index);
                        var baseTimes=Research.Times(basis,start,end,1);
                        for(int i=0;i<times.Length;i++)costs[i]=fees.Cost(baseTimes[i],rate);
                    }
                    decimal? subtotal=times.Length==0?0:Appraisal.Total(costs);
                    total+=subtotal;
                    lines.Add($"{label}  {start*step} → {end*step}  ·  {TimeSpan.FromSeconds(times.Sum())}  ·  {Price(subtotal)}");
                    for(int i=0;i<times.Length;i++)
                        lines.Add($"    {(start+i)*step} → {(start+i+1)*step}    {TimeSpan.FromSeconds(times[i])}  ·  {Price(costs[i])}");
                    return times.Sum();
                }
                long seconds=checked(Sum("ME",data.Me,1,a.SelectedIndex,b.SelectedIndex,meIndex)+Sum("TE",data.Te,2,c.SelectedIndex,d.SelectedIndex,teIndex));
                lines.Insert(0,$"顺序研究合计 {TimeSpan.FromSeconds(seconds)}（天.时:分:秒） · 费用 {Price(total)}");
                lines.Insert(1,"原图模拟，不计排队。填入 EIV 与对应指数才能估费。时间倍率不影响费用，费用倍率仅作用于星系指数。税率为示例。");
                report.Text=string.Join(Environment.NewLine,lines);
            }
            catch(Exception ex){report.Text=ex.Message;}
        }
        foreach(var box in new[]{a,b,c,d})box.SelectionChanged+=(_,_)=>Refresh();
        foreach(var box in bar.Children.OfType<TextBox>())box.TextChanged+=(_,_)=>Refresh();
        Refresh();
        return win;
    }
}
