using System.Globalization;
using System.Windows;
using System.Windows.Controls;

namespace Dealer;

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
                long Sum(string label,long basis,int step,int start,int end)
                {
                    var times=Research.Times(basis,start,end,f);
                    lines.Add($"{label}  {start*step} → {end*step}  ·  {TimeSpan.FromSeconds(times.Sum())}");
                    for(int i=0;i<times.Length;i++)
                        lines.Add($"    {(start+i)*step} → {(start+i+1)*step}    {TimeSpan.FromSeconds(times[i])}");
                    return times.Sum();
                }
                long seconds=checked(Sum("ME",data.Me,1,a.SelectedIndex,b.SelectedIndex)+Sum("TE",data.Te,2,c.SelectedIndex,d.SelectedIndex));
                lines.Insert(0,$"顺序研究合计 {TimeSpan.FromSeconds(seconds)}（天.时:分:秒）");
                lines.Insert(1,"仅模拟原图。倍率含设施、技能和植入体，默认无加成。未计费用与排队。");
                report.Text=string.Join(Environment.NewLine,lines);
            }
            catch(Exception ex){report.Text=ex.Message;}
        }
        foreach(var box in new[]{a,b,c,d})box.SelectionChanged+=(_,_)=>Refresh();
        factor.TextChanged+=(_,_)=>Refresh();
        Refresh();
        return win;
    }
}
